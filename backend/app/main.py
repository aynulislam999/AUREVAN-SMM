"""Application entry point: uvicorn app.main:create_app --factory"""
import asyncio
import contextlib
import logging
import re
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import HTMLResponse, RedirectResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .core import Config, audit, hash_password
from .database import db
from .routes import admin, auth, customer, extras, reseller
from .routes import control, portal
from .routes import telegram as telegram_routes
from .routes.common import reply
from .services import campaigns, catalog, deposits, orders, push, telegram

log = logging.getLogger("aurevan")


def bootstrap_admin(cfg):
    """Create the first Super Admin from the environment. Never overwrites an existing one."""
    if not (cfg.admin_email and cfg.admin_password):
        return
    with db.transaction() as tx:
        tx.all("SELECT pg_advisory_xact_lock(727003)")
        if tx.val("SELECT count(*) FROM admins") == 0:
            if len(cfg.admin_password) < 12:
                raise RuntimeError("ADMIN_PASSWORD must be at least 12 characters")
            tx.all("INSERT INTO admins(email,password_hash,role) VALUES (%s,%s,'super_admin')",
                   cfg.admin_email, hash_password(cfg.admin_password))
            audit(tx, "system", None, "admin.bootstrap", cfg.admin_email)


def run_jobs(cfg):
    def stale():
        with db.transaction() as tx:
            orders.sweep_stale(tx)
            tx.all("DELETE FROM reseller_requests WHERE created_at < now() - interval '30 days'")
            tx.all("DELETE FROM login_events WHERE created_at < now() - interval '90 days'")
            tx.all("DELETE FROM rate_limits WHERE window_start < now() - interval '1 day'")

    for job in (stale, lambda: orders.sync_refills(cfg),
                lambda: catalog.sync_if_due(cfg),
                lambda: campaigns.run(cfg), lambda: push.deliver_notifications(cfg)):
        try:
            job()
        except Exception:
            log.exception("background job failed")


BASE_CSP = "default-src 'self'; img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; form-action 'self'"
STRICT_CSP = BASE_CSP + "; frame-ancestors 'none'"
# The customer app loads Telegram's SDK and may be framed by Telegram's web client.
APP_CSP = BASE_CSP + "; script-src 'self' https://telegram.org; frame-ancestors 'self' https://web.telegram.org"


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        strict = path.startswith(("/admin", "/api/", "/reseller"))

        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers += [
                    (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer"),
                    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
                    (b"content-security-policy", (STRICT_CSP if strict else APP_CSP).encode()),
                ]
                if strict:
                    headers.append((b"x-frame-options", b"DENY"))
                if path.startswith("/api/"):
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, wrapped if scope["type"] == "http" else send)


def health(request):
    try:
        with db.transaction() as tx:
            tx.val("SELECT 1")
        return reply({"status": "ok"})
    except Exception:
        log.exception("health check failed")
        return reply({"status": "unavailable"}, 503)


def referral_page(request):
    code = re.sub(r"[^A-Z0-9]", "", request.path_params["code"].upper())[:20]
    return HTMLResponse(f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                        f"<title>AUREVAN SMM invitation</title><link rel=icon href=/favicon.png><link rel=stylesheet href=/app.css>"
                        f"<body><main class=center><img class='logo big' src=/aurevan-logo.png alt='AUREVAN SMM'>"
                        f"<p>Your referral code:</p><h2>{code}</h2><p><a class=button href='/?ref={code}'>Create your account</a></p></main>")


def create_app(cfg=None, connector=None, run_background=True):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # Request URLs of outgoing calls may carry provider tokens (e.g. RPC URLs).
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    cfg = cfg or Config()
    db.configure(cfg.database_url, connector)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        db.migrate()
        bootstrap_admin(cfg)
        tasks = []
        if run_background:
            await run_in_threadpool(telegram.setup, cfg)
            async def every(seconds, job):
                while True:
                    await asyncio.sleep(seconds)
                    try:
                        await run_in_threadpool(job, cfg)
                    except Exception:
                        log.exception("background job failed")
            # Order status has its own short loop so customers see progress quickly.
            # Deposits have their own loop so slow provider calls cannot delay wallet credits.
            tasks = [asyncio.create_task(every(max(cfg.sync_seconds, 15), run_jobs)),
                     asyncio.create_task(every(20, deposits.verify_pending)),
                     asyncio.create_task(every(cfg.order_sync_seconds, orders.sync_orders))]
        yield
        for task in tasks:
            task.cancel()

    routes = [Route("/health", health), Route("/r/{code}", referral_page),
              *auth.ROUTES, *customer.ROUTES, *admin.ROUTES,
              *extras.ROUTES, *reseller.ROUTES, *portal.ROUTES, *control.ROUTES, *telegram_routes.ROUTES,
              Route("/api/{rest:path}", lambda r: reply({"error": {"code": "not_found", "message": "Not found"}}, 404)),
              Route("/admin", lambda r: RedirectResponse("/admin/"))]
    root = Path(__file__).resolve().parent.parent
    # Docker copies admin/ to admin_static/ and web/ next to app/; locally both sit in the repository root.
    admin_dir = next((p for p in (root / "admin_static", root.parent / "admin") if p.is_dir()), None)
    web_dir = next((p for p in (root / "web", root.parent / "web") if p.is_dir()), None)
    if not admin_dir or not web_dir:
        raise RuntimeError("web/ or admin/ files are missing from this deployment")
    routes += [Mount("/admin", StaticFiles(directory=admin_dir, html=True)),
               Mount("/", StaticFiles(directory=web_dir, html=True))]
    middleware = [Middleware(SecurityHeaders)]
    if cfg.cors_origins:
        middleware.append(Middleware(CORSMiddleware, allow_origins=cfg.cors_origins, allow_methods=["GET", "POST"],
                                     allow_headers=["authorization", "content-type", "idempotency-key"]))
    app = Starlette(routes=routes, lifespan=lifespan, middleware=middleware)
    app.state.cfg = cfg
    return app
