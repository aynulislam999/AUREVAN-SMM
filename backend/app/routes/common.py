"""Request wrapper: handlers are plain sync functions run in a worker thread."""
import json
import logging
from datetime import datetime
from decimal import Decimal

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ..core import ApiError, integer

log = logging.getLogger("aurevan.api")
MAX_BODY = 32 * 1024


def _default(o):
    if isinstance(o, Decimal):
        return f"{o:f}"
    if isinstance(o, datetime):
        return o.isoformat()
    raise TypeError(type(o).__name__)


def reply(data, status=200):
    return Response(json.dumps(data, default=_default), status_code=status, media_type="application/json")


class Req:
    def __init__(self, request, body):
        self.cfg = request.app.state.cfg
        self.body = body
        self.query = request.query_params
        self.path = request.path_params
        self.headers = request.headers
        # Railway's edge appends the client address; the last hop is the trustworthy one.
        forwarded = request.headers.get("x-forwarded-for", "")
        self.ip = forwarded.split(",")[-1].strip() or (request.client.host if request.client else "?")

    def page(self):
        limit = integer(self.query.get("limit", 20), "limit", 1, 100)
        page = integer(self.query.get("page", 1), "page", 1, 100000)
        return limit, (page - 1) * limit


async def read_form(request, limit, files=False):
    """urlencoded or multipart form, size-capped before parsing. Files become (name, bytes)."""
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > limit:
            raise ApiError(413, "too_large", "Request is too large")
    body = bytes(raw)

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    try:
        form = await Request(request.scope, receive).form(max_files=1, max_fields=30)
        out = {}
        for key, value in form.multi_items():
            if isinstance(value, str):
                out[key] = value
            elif files:
                out[key] = (value.filename or "attachment", await value.read())
        await form.close()
        return out
    except ApiError:
        raise
    except Exception:
        raise ApiError(400, "invalid_form", "Invalid form data")


def route(path, method, handler):
    async def endpoint(request):
        try:
            body = {}
            if method in ("POST", "PUT", "PATCH"):
                raw = bytearray()
                async for chunk in request.stream():
                    raw += chunk
                    if len(raw) > MAX_BODY:
                        raise ApiError(413, "too_large", "Request is too large")
                if raw:
                    try:
                        body = json.loads(bytes(raw))
                    except (ValueError, RecursionError):
                        raise ApiError(400, "invalid_json", "Invalid request")
                    if not isinstance(body, dict):
                        raise ApiError(400, "invalid_json", "Invalid request")
            return reply(await run_in_threadpool(handler, Req(request, body)))
        except ApiError as e:
            return reply({"error": {"code": e.code, "message": e.message}}, e.status)
        except Exception:
            log.exception("unhandled error on %s %s", method, path)
            return reply({"error": {"code": "server_error", "message": "Something went wrong. Please try again."}}, 500)

    return Route(path, endpoint, methods=[method])
