"""Secure attachment storage.

- Extension allow-list AND magic-byte verification (content must match the extension)
- Size limit enforced while streaming
- Stored outside the web root under a random name; original name kept only as metadata
- Downloads go through an authorised endpoint with Content-Disposition: attachment
"""
import hashlib
import io
import os
import re
import uuid
from pathlib import Path

from fastapi import UploadFile

from app.core.config import get_settings
from app.core.errors import BusinessRuleError

# Images, PDF and everyday office files. SVG (can carry scripts) and macro-enabled Office files (.xlsm, .docm…)
# are deliberately excluded. Office and CSV files can't be previewed in the browser — they are downloaded.
_ZIP, _OLE = (b"PK\x03\x04",), (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)
ALLOWED: dict[str, tuple[str, tuple[bytes, ...]]] = {
    ".png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".gif": ("image/gif", (b"GIF87a", b"GIF89a")),
    ".webp": ("image/webp", (b"RIFF",)),
    ".bmp": ("image/bmp", (b"BM",)),
    ".tif": ("image/tiff", (b"II*\x00", b"MM\x00*")),
    ".tiff": ("image/tiff", (b"II*\x00", b"MM\x00*")),
    ".heic": ("image/heic", ()),
    ".heif": ("image/heif", ()),
    ".pdf": ("application/pdf", (b"%PDF-",)),
    ".csv": ("text/csv", ()),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", _ZIP),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", _ZIP),
    ".pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", _ZIP),
    ".xls": ("application/vnd.ms-excel", _OLE),
    ".doc": ("application/msword", _OLE),
    ".ppt": ("application/vnd.ms-powerpoint", _OLE),
}
MAX_FILES_PER_TICKET = 20
TASK_ALLOWED = ALLOWED   # tickets and tasks take the same files
MAX_FILES_PER_TASK = 30
ALLOWED_TEXT = "images (JPG, PNG, GIF, WEBP, BMP, TIFF, HEIC), PDF, Excel (XLSX, XLS, CSV), Word (DOCX, DOC) and " \
               "PowerPoint (PPTX, PPT)"
CHUNK_BYTES = 3 * 1024 * 1024   # bigger files travel in pieces: the host refuses requests/responses over 4.5 MB


def safe_display_name(name: str) -> str:
    base = os.path.basename(name or "file").strip().replace("\x00", "")
    base = re.sub(r"[^\w.\- ()]+", "_", base)[:200]
    return base or "file"


def _verify_magic(ext: str, head: bytes, table=ALLOWED) -> None:
    ok = False
    if ext in (".heic", ".heif"):  # ISO-BMFF: bytes 4..12 = 'ftyp' + brand
        ok = head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1")
    elif ext == ".csv":   # plain text: a renamed program or archive has zero bytes in its first 512 bytes
        ok = b"\x00" not in head
    elif ext == ".webp":
        ok = head.startswith(b"RIFF") and head[8:12] == b"WEBP"
    else:
        ok = any(head.startswith(sig) for sig in table[ext][1])
    if not ok:
        raise BusinessRuleError("File content does not match its extension.")


async def store_upload(file: UploadFile, allowed: dict | None = None) -> dict:
    """Validate and store an upload. Returns metadata; with ATTACHMENT_STORAGE=database the
    bytes are returned under "data" for the caller to save in ticket_attachment_blobs."""
    s = get_settings()
    name = safe_display_name(file.filename or "")
    ext = Path(name).suffix.lower()
    table = allowed or ALLOWED
    if ext not in table:
        raise BusinessRuleError(f"This file type can't be attached. Allowed: {ALLOWED_TEXT}.")
    limit = s.max_upload_mb * 1024 * 1024
    stored = f"{uuid.uuid4().hex}{ext}"
    in_db = s.attachment_storage == "database"
    buf = io.BytesIO()
    dest = None
    if not in_db:
        root = Path(s.upload_dir).resolve()
        (root / stored[:2]).mkdir(parents=True, exist_ok=True)
        dest = root / stored[:2] / stored
    sha, size, head = hashlib.sha256(), 0, b""
    try:
        out = buf if in_db else open(dest, "wb")
        try:
            while chunk := await file.read(64 * 1024):
                if not head:
                    head = chunk[:512]
                    _verify_magic(ext, head, table)
                size += len(chunk)
                if size > limit:
                    raise BusinessRuleError(f"File exceeds the {s.max_upload_mb} MB limit.")
                sha.update(chunk)
                out.write(chunk)
        finally:
            if not in_db:
                out.close()
        if size == 0:
            raise BusinessRuleError("Empty files are not allowed.")
    except Exception:
        if dest is not None:
            dest.unlink(missing_ok=True)
        raise
    meta = {"original_name": name, "stored_name": stored, "content_type": table[ext][0],
            "size_bytes": size, "sha256": sha.hexdigest()}
    if in_db:
        meta["data"] = buf.getvalue()
    return meta


def path_for(stored_name: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}\.[a-z]{3,4}", stored_name):
        raise BusinessRuleError("Invalid attachment reference.")
    root = Path(get_settings().upload_dir).resolve()
    p = (root / stored_name[:2] / stored_name).resolve()
    if root not in p.parents:
        raise BusinessRuleError("Invalid attachment reference.")
    return p


# ------------------------------------------------------------------ big files in pieces
def assemble_chunks(db, user_id: int, upload_id: str, filename: str) -> UploadFile:
    """Join the pieces a browser sent with POST /uploads/chunk into one upload, then forget them."""
    from sqlalchemy import delete, select

    from app.models import UploadChunk
    if not re.fullmatch(r"[0-9a-f]{32}", upload_id or ""):
        raise BusinessRuleError("Invalid upload reference.")
    parts = db.scalars(select(UploadChunk).where(UploadChunk.upload_id == upload_id, UploadChunk.user_id == user_id)
                       .order_by(UploadChunk.idx)).all()
    if not parts or [c.idx for c in parts] != list(range(len(parts))):
        raise BusinessRuleError("The file did not finish uploading. Please try again.")
    data = b"".join(c.data for c in parts)
    db.execute(delete(UploadChunk).where(UploadChunk.upload_id == upload_id))
    return UploadFile(file=io.BytesIO(data), filename=filename or "file", size=len(data))


def ranged(data: bytes, range_header: str | None):
    """(status, body, extra headers) for an optional 'Range: bytes=a-b' request."""
    total = len(data)
    m = re.fullmatch(r"bytes=(\d+)-(\d*)", (range_header or "").strip())
    if not m:
        return 200, data, {"Accept-Ranges": "bytes"}
    start = int(m.group(1))
    end = min(int(m.group(2)) if m.group(2) else total - 1, total - 1, start + CHUNK_BYTES - 1)
    if start >= total or end < start:
        return 416, b"", {"Content-Range": f"bytes */{total}"}
    return 206, data[start:end + 1], {"Accept-Ranges": "bytes", "Content-Range": f"bytes {start}-{end}/{total}"}
