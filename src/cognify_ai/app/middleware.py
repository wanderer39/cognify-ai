import logging
from time import perf_counter
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

request_logger = logging.getLogger("request.incoming")
response_logger = logging.getLogger("request.outgoing")


class RequestLoggingMiddleware:
    """Log incoming requests and outgoing responses."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:

        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start_time = perf_counter()

        client = scope.get("client")
        ip_address = client[0] if client else "-"

        request_data: dict[str, Any] = {
            "method": scope["method"],
            "ip_address": ip_address,
            "path": scope["path"],
        }

        request_logger.info("Incoming request", extra=request_data)

        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code

            if message["type"] == "http.response.start":
                status_code = message["status"]

            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)

        except Exception:
            duration = perf_counter() - start_time

            response_logger.error(
                "Request failed",
                extra={
                    **request_data,
                    "status_code": 500,
                    "duration": self._format_duration(duration),
                },
                exc_info=True,
            )
            raise

        else:
            duration = perf_counter() - start_time

            response_logger.info(
                "Outgoing response",
                extra={
                    **request_data,
                    "status_code": status_code,
                    "duration": self._format_duration(duration),
                },
            )

    @staticmethod
    def _format_duration(duration: float) -> str:
        if duration < 1:
            return f"{duration * 1000:.2f} ms"

        return f"{duration:.2f} s"
