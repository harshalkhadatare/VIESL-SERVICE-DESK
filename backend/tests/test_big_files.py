"""Files over 3 MB travel in pieces: the host (Vercel) refuses requests and responses over 4.5 MB."""
import io
import os
import uuid

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models import UploadChunk
from tests.conftest import auth
from tests.test_attachments_exports import make_ticket
from tests.test_tasks_v3 import _hdr, _setup

CHUNK = 3 * 1024 * 1024


def _send(client, headers, data, name, path, extra=None):
    uid = uuid.uuid4().hex
    for i in range(0, len(data), CHUNK):
        r = client.post("/api/v1/uploads/chunk", headers=headers, data={"upload_id": uid, "index": str(i // CHUNK)},
                        files={"part": ("blob", io.BytesIO(data[i:i + CHUNK]), "application/octet-stream")})
        assert r.status_code == 204, r.text
    return client.post(path, headers=headers, data={"upload_id": uid, "filename": name, **(extra or {})}), uid


def _fetch(client, headers, url):
    """Like the browser: ask for 3 MB at a time until the whole file is in."""
    out, start, total = b"", 0, None
    while total is None or start < total:
        r = client.get(url, headers={**headers, "Range": f"bytes={start}-{start + CHUNK - 1}"})
        assert r.status_code == 206 and len(r.content) <= CHUNK
        total = int(r.headers["content-range"].split("/")[1])
        out += r.content
        start += len(r.content)
    return out


def test_ticket_file_of_9_mb_in_pieces(client):
    n = make_ticket(client)["number"]
    data = b"%PDF-1.7\n" + os.urandom(9 * 1024 * 1024)
    r, uid = _send(client, auth("employee"), data, "site-survey.pdf", f"/api/v1/tickets/{n}/attachments")
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["original_name"] == "site-survey.pdf" and a["size_bytes"] == len(data)
    with SessionLocal() as db:   # pieces are removed once joined
        assert not db.scalars(select(UploadChunk).where(UploadChunk.upload_id == uid)).all()
    url = f"/api/v1/tickets/{n}/attachments/{a['id']}"
    assert _fetch(client, auth("employee"), url) == data
    small = client.get(url, headers={**auth("employee"), "Range": "bytes=0-99"})
    assert small.status_code == 206 and small.headers["content-range"] == f"bytes 0-99/{len(data)}"
    assert client.get(url, headers={**auth("employee"), "Range": f"bytes={len(data)}-"}).status_code == 416


def test_task_file_in_pieces_and_rules(client):
    mgr, emp, n = _setup(client, "bigfile")
    data = b"PK\x03\x04" + os.urandom(4 * 1024 * 1024)
    r, _ = _send(client, _hdr(emp), data, "plan.pptx", f"/api/v1/tasks/{n}/attachments")
    assert r.status_code == 201, r.text
    assert _fetch(client, _hdr(mgr), f"/api/v1/tasks/{n}/attachments/{r.json()['id']}") == data
    # over 10 MB is refused
    big = b"%PDF-" + b"0" * (10 * 1024 * 1024 + 10)
    uid = uuid.uuid4().hex
    codes = [client.post("/api/v1/uploads/chunk", headers=_hdr(emp), data={"upload_id": uid, "index": str(i)},
                         files={"part": ("b", io.BytesIO(big[i * CHUNK:(i + 1) * CHUNK]), "x")}).status_code
             for i in range(4)]
    r = client.post(f"/api/v1/tasks/{n}/attachments", headers=_hdr(emp), data={"upload_id": uid, "filename": "x.pdf"})
    assert r.status_code == 422 and "10 MB" in r.json()["error"]["message"] and codes[:3] == [204, 204, 204]
    # someone else can't use (or add to) your pieces; missing pieces are reported
    uid = uuid.uuid4().hex
    client.post("/api/v1/uploads/chunk", headers=_hdr(emp), data={"upload_id": uid, "index": "0"},
                files={"part": ("b", io.BytesIO(b"PK\x03\x04abc"), "x")})
    r = client.post("/api/v1/uploads/chunk", headers=_hdr(mgr), data={"upload_id": uid, "index": "1"},
                    files={"part": ("b", io.BytesIO(b"abc"), "x")})
    assert r.status_code == 403
    r = client.post(f"/api/v1/tasks/{n}/attachments", headers=_hdr(mgr), data={"upload_id": uid, "filename": "a.docx"})
    assert r.status_code == 422 and "did not finish" in r.json()["error"]["message"]
    client.post("/api/v1/uploads/chunk", headers=_hdr(emp), data={"upload_id": uid, "index": "2"},
                files={"part": ("b", io.BytesIO(b"abc"), "x")})
    r = client.post(f"/api/v1/tasks/{n}/attachments", headers=_hdr(emp), data={"upload_id": uid, "filename": "a.docx"})
    assert r.status_code == 422 and "did not finish" in r.json()["error"]["message"]   # piece 1 missing
    assert client.post(f"/api/v1/tasks/{n}/attachments", headers=_hdr(emp), data={}).status_code == 422
