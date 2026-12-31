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
from .routes.common import reply
from .services import campaigns, deposits, orders, push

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
            tx.all("DELETE FROM rate_limits WHERE window_start < now() - interval '1 day'")

    for job in (stale, lambda: orders.sync_orders(cfg), lambda: orders.sync_refills(cfg), lambda: deposits.verify_pending(cfg),
                lambda: campaigns.run(cfg), lambda: push.deliver_notifications(cfg)):
        try:
            job()
        except Exception:
            log.exception("background job failed")


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers += [
                    (b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
                    (b"content-security-policy", b"default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"),
                ]
                if scope.get("path", "").startswith("/api/"):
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
                        f"<title>AUREVAN SMM invitation</title><body><h1>AUREVAN SMM</h1>"
                        f"<p>Your referral code:</p><h2>{code}</h2><p>Enter it when you create your account in the app.</p>")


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
        task = None
        if run_background:
            async def loop():
                while True:
                    await asyncio.sleep(max(cfg.sync_seconds, 15))
                    await run_in_threadpool(run_jobs, cfg)
            task = asyncio.create_task(loop())
        yield
        if task:
            task.cancel()

    routes = [Route("/health", health), Route("/r/{code}", referral_page),
              *auth.ROUTES, *customer.ROUTES, *admin.ROUTES,
              *extras.ROUTES, *reseller.ROUTES]
    static = Path(__file__).resolve().parent.parent / "admin_static"
    if not static.exists():
        static = Path(__file__).resolve().parents[2] / "admin"
    if static.exists():
        routes += [Route("/", lambda r: RedirectResponse("/admin/")),
                   Mount("/admin", StaticFiles(directory=static, html=True))]
    middleware = [Middleware(SecurityHeaders)]
    if cfg.cors_origins:
        middleware.append(Middleware(CORSMiddleware, allow_origins=cfg.cors_origins, allow_methods=["GET", "POST"],
                                     allow_headers=["authorization", "content-type", "idempotency-key"]))
    app = Starlette(routes=routes, lifespan=lifespan, middleware=middleware)
    app.state.cfg = cfg
    return app
