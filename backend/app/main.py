import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.v1 import auth, chats, dashboard, live, meta, platform, push, tasks, tickets
from app.core.config import get_settings
from app.core.database import engine
from app.core.errors import register_error_handlers
from app.core.rate_limit import api_limiter

settings = get_settings()
logging.basicConfig(level=logging.DEBUG if settings.debug else logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("servicedesk")


@asynccontextmanager
async def lifespan(app: FastAPI):
    stop = asyncio.Event()
    task = None
    if settings.enable_scheduler and settings.app_env != "testing":
        from app.services.scheduler import scheduler_loop
        task = asyncio.create_task(scheduler_loop(stop))
    yield
    stop.set()
    if task:
        await task


class StripFunctionPrefix:
    """On Vercel, requests can arrive with the serverless function path (/api/index...)
    instead of the URL the visitor opened. Normalise it so normal routing works."""

    PREFIXES = ("/api/index.py", "/api/index")

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            # vercel.json forwards the visitor's original path as ?__path=...
          # vercel.json forwards the visitor's original path as ?__path=...
          # vercel.json forwards the visitor's original path as ?__path=...
          # vercel.json forwards the visitor's original path as ?__path=...
          # vercel.json forwards the visitor's original path as ?__path=...
            qs = scope.get("query_string", b"").decode("latin-1")
            if "__path=" in qs:
                from urllib.parse import parse_qsl, quote, urlencode
                pairs = parse_qsl(qs, keep_blank_values=True)
                orig = next((v for k, v in pairs if k == "__path"), "/") or "/"
                if not orig.startswith("/"):
                    orig = "/" + orig
                rest = urlencode([(k, v) for k, v in pairs if k != "__path"])
                scope = dict(scope, path=orig, raw_path=quote(orig).encode(),
                             query_string=rest.encode("latin-1"))
                await self.app(scope, receive, send)
                return
            path = scope.get("path", "")
            for pre in self.PREFIXES:
                if path == pre or path.startswith(pre + "/"):
                    path = path[len(pre):] or "/"
                    scope = dict(scope, path=path, raw_path=path.encode())
                    break
        await self.app(scope, receive, send)


app = FastAPI(
    title="Vision Infra IT Service Desk API", version="1.0.0", lifespan=lifespan,
    docs_url=None if settings.is_production else "/api/docs",
    redoc_url=None if settings.is_production else "/api/redoc",
    openapi_url=None if settings.is_production else "/api/openapi.json",
)
register_error_handlers(app)
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)
app.add_middleware(StripFunctionPrefix)

app.add_middleware(
    CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Requested-With"],
)

INDEX_CACHE = "public, max-age=0, s-maxage=31536000, must-revalidate"
STATIC_CACHE = "public, max-age=300, s-maxage=31536000, stale-while-revalidate=86400"
# blob: lets the in-app file viewer show images/PDFs that were fetched with the user's sign-in (never external URLs)
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "frame-src 'self' blob:; object-src 'none'; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
       "base-uri 'self'; form-action 'self'")


async def _send_queued_emails() -> None:
    """After a change request: send the emails it created right away, and on serverless hosts
    (RUN_JOBS_ON_REQUEST=true) also run the SLA / auto-close / retry jobs if they are due."""
    from app.services.notifications import deliver_pending_emails, email_configured
    run_jobs = settings.run_jobs_on_request
    from app.core.database import SessionLocal

    def _run():
        with SessionLocal() as db:
            try:
                from app.services.push import deliver_pending
                deliver_pending(db)          # phone / desktop notifications first: they are the quickest
                if email_configured():
                    deliver_pending_emails(db, batch=20, first_attempt_only=True)
                if run_jobs:
                    from app.services.scheduler import maybe_run_jobs
                    maybe_run_jobs(db)
            except Exception:  # noqa: BLE001
                db.rollback()
                log.exception("post-request background work failed")
    await asyncio.to_thread(_run)


@app.middleware("http")
async def request_context(request: Request, call_next):
    rid = request.headers.get("X-Request-ID")
    request.state.request_id = rid if rid and len(rid) <= 36 else str(uuid.uuid4())
    from app.api.deps import client_ip
    from app.core.request_ctx import describe_user_agent, user_agent_var
    user_agent_var.set((describe_user_agent(request.headers.get("User-Agent")) or "")[:160] or None)
    if request.url.path.startswith("/api/"):
        key = f"api:{client_ip(request) or 'x'}"
        if not api_limiter.allow(key, 600, 60):
            return JSONResponse(status_code=429, content={"error": {
                "code": "rate_limited", "message": "Too many requests.", "details": [],
                "request_id": request.state.request_id}})
    response = await call_next(request)
    if (request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/")
            and response.status_code < 400):
        # emails + due background jobs run AFTER the response has been sent, so saving feels instant
        from starlette.background import BackgroundTask
        response.background = BackgroundTask(_send_queued_emails)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = CSP
    if settings.cookie_secure:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    path = request.url.path
    if path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    elif path.startswith("/static/") and response.status_code in (200, 304):
        # Browser re-checks after 5 min; Vercel's CDN keeps a copy (s-maxage) so files load from the edge
        # instead of waking the Python function. Vercel clears the CDN copy on every new deployment.
        response.headers["Cache-Control"] = STATIC_CACHE
    return response


api = APIRouter(prefix="/api/v1")
for r in (auth.router, tickets.router, meta.router, dashboard.router, platform.router, tasks.router, live.router, push.router,
          chats.router):
    api.include_router(r)


@api.get("/internal/jobs", tags=["Health"], include_in_schema=False)
def cron_jobs(request: Request):
    """Called once a day by Vercel Cron (Authorization: Bearer <CRON_SECRET>)."""
    import hmac

    from app.core.database import SessionLocal
    from app.services.scheduler import maybe_run_jobs
    expected = f"Bearer {settings.cron_secret}"
    if not settings.cron_secret or not hmac.compare_digest(request.headers.get("Authorization", ""), expected):
        return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Unauthorized.",
                                                                 "details": [], "request_id": None}})
    with SessionLocal() as db:
        return {"ran": maybe_run_jobs(db, force=True)}


@api.get("/brand", tags=["Health"])
def brand():
    """Public: company name shown on the sign-in page, header, emails and Excel (COMPANY_NAME / COMPANY_SHORT)."""
    return {"name": settings.company_name, "short": settings.company_short,
            "idle_timeout_minutes": settings.idle_timeout_minutes,
            "help_contacts": _help_contacts(settings.password_help_contacts)}


def _help_contacts(raw: str) -> list[dict]:
    """'Mr. A B | a@x.com | +91 …; Mr. C | c@x.com' → [{name, email, phone}], kept in the given order."""
    out = []
    for part in (raw or "").replace("\n", ";").split(";"):
        bits = [b.strip() for b in part.split("|")] + ["", "", ""]
        if bits[0]:
            out.append({"name": bits[0][:80], "email": bits[1][:254] or None, "phone": bits[2][:30] or None,
                        "team": bits[3][:40] or None})
    return out


@api.get("/health", tags=["Health"])
def health():
    """Also a speed check: open /api/v1/health in a browser. db_round_trip_ms should be under ~20 ms;
    a much higher number means the Vercel function and the Neon database are in different regions."""
    import os
    import time as _t
    timings = []
    with engine.connect() as c:
        for _ in range(3):
            t0 = _t.perf_counter()
            c.execute(text("SELECT 1"))
            timings.append((_t.perf_counter() - t0) * 1000)
    ms = round(sorted(timings)[1], 1)
    advice = ("fast" if ms < 20 else "ok" if ms < 60 else
              "slow — set Vercel → Settings → Functions → Function Region to the same region as your Neon database")
    return {"status": "ok", "env": settings.app_env, "server_region": os.environ.get("VERCEL_REGION", "local"),
            "db_round_trip_ms": ms, "speed": advice}


app.include_router(api)

# Serve the static frontend (same origin => no CORS needed, strict CSP works)
frontend = (Path(__file__).resolve().parent.parent / settings.frontend_dir).resolve()
if settings.serve_frontend and frontend.exists():
    app.mount("/static", StaticFiles(directory=frontend), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(frontend / "index.html", headers={"Cache-Control": INDEX_CACHE})

    @app.get("/index.html", include_in_schema=False)
    def index_html():
        return FileResponse(frontend / "index.html", headers={"Cache-Control": INDEX_CACHE})

    # Phone app: the service worker must be served from the site root so it covers the whole app
    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(frontend / "sw.js", media_type="application/javascript",
                            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(frontend / "manifest.webmanifest", media_type="application/manifest+json",
                            headers={"Cache-Control": "no-cache"})
elif settings.serve_frontend:
    log.warning("Frontend folder not found at %s — only the API is served", frontend)

    @app.get("/", include_in_schema=False)
    def frontend_missing():
        return JSONResponse(status_code=404, content={"error": {
            "code": "frontend_missing", "details": [], "request_id": None,
            "message": f"Frontend files not found at {frontend}. Deploy the whole project folder "
                       "(backend + frontend) or set FRONTEND_DIR."}})

