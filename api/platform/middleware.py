from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api.platform.database import PlatformDatabaseUnavailable
from api.platform.security import authenticate_request, is_hosted


PUBLIC_PATHS = {
    "/api/health",
    "/api/healthz",
    "/api/ready",
    "/api/research/summary",
    "/api/platform/auth/csrf",
    "/api/platform/auth/register",
    "/api/platform/auth/login",
    "/api/platform/auth/recover",
}
PUBLIC_PREFIXES = ("/api/model-performance/assets/",)
AUTH_PREFIX = "/api/platform/auth/"
PLATFORM_PREFIX = "/api/platform/"


class HostedAccessMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        if not is_hosted() or not path.startswith("/api/"):
            return await call_next(request)
        if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
            return await call_next(request)
        if path.startswith("/api/upload/"):
            return JSONResponse(
                status_code=410,
                content={
                    "detail": "Legacy analysis uploads are disabled in hosted mode; use private staging instead."
                },
            )
        if path.startswith(AUTH_PREFIX):
            return await call_next(request)

        try:
            actor = await run_in_threadpool(authenticate_request, request)
        except PlatformDatabaseUnavailable:
            return JSONResponse(
                status_code=503,
                content={"detail": "Platform services are unavailable."},
            )
        if actor is None:
            return JSONResponse(status_code=401, content={"detail": "Authentication is required."})
        if actor.workspace_id is None:
            workspace_bootstrap = (
                path == "/api/platform/workspaces"
                and request.method in {"GET", "POST"}
            ) or path.endswith("/select")
            if not workspace_bootstrap:
                return JSONResponse(status_code=403, content={"detail": "An authorized workspace is required."})
        request.state.platform_actor = actor
        if not path.startswith(PLATFORM_PREFIX) and not actor.research_access:
            return JSONResponse(
                status_code=403,
                content={"detail": "This historical research view requires approved access."},
            )
        return await call_next(request)


class PrivateResponseHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/platform/"):
            await self.app(scope, receive, send)
            return

        async def private_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                managed_headers = {
                    b"cache-control": b"private, no-store",
                    b"pragma": b"no-cache",
                    b"vary": b"Cookie",
                }
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() not in managed_headers
                ]
                headers.extend(
                    managed_headers.items()
                )
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, private_send)
