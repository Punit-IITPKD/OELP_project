from __future__ import annotations

import json
import threading

import anyio
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api.platform.upload_service import MAX_CONCURRENT_UPLOADS, MAX_REQUEST_BYTES, MAX_UPLOAD_BYTES

STANDARDIZED_UPLOAD_PATH = "/api/platform/phase10/standardized-upload"
MAX_STANDARD_REQUEST_BYTES = 1024 * 1024
MULTIPART_OVERHEAD_BYTES = 256 * 1024


class _RequestTooLarge(Exception):
    pass


class RequestBodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._upload_slots = threading.BoundedSemaphore(MAX_CONCURRENT_UPLOADS)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        is_upload = path in {"/api/platform/uploads", STANDARDIZED_UPLOAD_PATH}
        standardized = path == STANDARDIZED_UPLOAD_PATH
        upload_limit = min(MAX_UPLOAD_BYTES, MAX_REQUEST_BYTES) if standardized else MAX_REQUEST_BYTES
        upload_error = (
            {"code": "FILE_TOO_LARGE", "message": f"The request exceeds the {upload_limit:,}-byte file limit plus multipart overhead.",
             "missing_requirements": []}
            if standardized else "Request body exceeds the size limit."
        )
        limit = (
            upload_limit + MULTIPART_OVERHEAD_BYTES
            if is_upload
            else MAX_STANDARD_REQUEST_BYTES
        )
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        content_length = headers.get("content-length")
        if content_length:
            try:
                declared_size = int(content_length)
            except ValueError:
                await self._send_error(send, 400, "Invalid request length.")
                return
            if declared_size < 0:
                await self._send_error(send, 400, "Invalid request length.")
                return
            if declared_size > limit:
                await self._send_error(send, 413, upload_error)
                return

        received = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _RequestTooLarge
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        acquired_upload_slot = False
        if is_upload:
            await anyio.to_thread.run_sync(self._upload_slots.acquire)
            acquired_upload_slot = True
        try:
            await self.app(scope, limited_receive, tracked_send)
        except Exception as error:
            if not self._contains_request_too_large(error):
                raise
            if not response_started:
                await self._send_error(send, 413, upload_error)
        finally:
            if acquired_upload_slot:
                self._upload_slots.release()

    @classmethod
    def _contains_request_too_large(cls, error: BaseException) -> bool:
        if isinstance(error, _RequestTooLarge):
            return True
        if isinstance(error, BaseExceptionGroup):
            return any(cls._contains_request_too_large(child) for child in error.exceptions)
        return False

    @staticmethod
    async def _send_error(send: Send, status: int, detail: str | dict) -> None:
        body = json.dumps({"detail": detail}, separators=(",", ":")).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
