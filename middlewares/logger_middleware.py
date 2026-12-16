import time
import json
from typing import Any

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from digitalarzengine.utils.loggers import DALogger


SENSITIVE_KEYS = {
    "password",
    "old_password",
    "new_password",
    "confirm_password",
    "token",
    "access",
    "refresh",
    "access_token",
    "refresh_token",
    "authorization",
    "secret",
    "client_secret",
    "api_key",
    "otp",
    "otp_code",
    "otp_application_code",
    "otp_team_code",
}


class LoggingMiddleware(BaseHTTPMiddleware):

    def __init__(
        self,
        app: ASGIApp,
        log_response: bool = False,
        max_body_length: int = 2000,
    ):
        super().__init__(app)

        self.log_response = log_response
        self.max_body_length = max_body_length

        self.logger = DALogger(
            name="LoggingMiddleware"
        )

    @classmethod
    def _mask_sensitive_data(cls, data: Any) -> Any:
        """
        Recursively mask sensitive fields in JSON data.
        """
        if isinstance(data, dict):
            return {
                key: (
                    "*****"
                    if key.lower() in SENSITIVE_KEYS
                    else cls._mask_sensitive_data(value)
                )
                for key, value in data.items()
            }

        if isinstance(data, list):
            return [
                cls._mask_sensitive_data(item)
                for item in data
            ]

        return data

    def _format_body(self, body: bytes) -> str:
        """
        Safely format and truncate a JSON body for logging.
        """
        if not body:
            return ""

        try:
            parsed_body = json.loads(body)

            filtered_body = self._mask_sensitive_data(
                parsed_body
            )

            body_text = json.dumps(
                filtered_body,
                ensure_ascii=False,
                default=str,
            )

        except (ValueError, UnicodeError):
            return f"[Non-JSON body: {len(body)} bytes]"

        if len(body_text) > self.max_body_length:
            return (
                body_text[:self.max_body_length]
                + "... [truncated]"
            )

        return body_text

    async def dispatch(self, request: Request, call_next):

        start_time = time.perf_counter()

        method = request.method
        path = request.url.path

        # ====================================================
        # Request logging
        # ====================================================

        content_type = request.headers.get(
            "content-type", ""
        ).lower()

        body_text = ""

        if (
            method in {"POST", "PUT", "PATCH", "DELETE"}
            and "application/json" in content_type
        ):
            request_body = await request.body()
            body_text = self._format_body(request_body)

        elif "multipart/form-data" in content_type:
            body_text = "[Multipart form data omitted]"

        elif "application/x-www-form-urlencoded" in content_type:
            body_text = "[Form data omitted]"

        request_message = f"➡️  {method} {path}"

        if body_text:
            request_message += f" | Body: {body_text}"

        self.logger.info(request_message)

        # ====================================================
        # Execute request
        # ====================================================

        try:
            response = await call_next(request)

        except Exception as exc:

            process_time = (
                time.perf_counter() - start_time
            ) * 1000

            self.logger.error(
                f"❌ {method} {path} | "
                f"Time: {process_time:.2f}ms | "
                f"Error: {type(exc).__name__}"
            )

            raise

        # ====================================================
        # Response status logging
        # ====================================================

        process_time = (
            time.perf_counter() - start_time
        ) * 1000

        status_code = response.status_code

        message = (
            f"{method} {path} | "
            f"Status: {status_code} | "
            f"Time: {process_time:.2f}ms"
        )

        if 200 <= status_code < 300:
            self.logger.success(f"✅ {message}")

        elif 300 <= status_code < 400:
            self.logger.info(f"↪️  {message}")

        elif 400 <= status_code < 500:
            self.logger.warning(f"⚠️  {message}")

        elif status_code >= 500:
            self.logger.error(f"❌ {message}")

        else:
            self.logger.info(f"ℹ️  {message}")

        # ====================================================
        # Optional response body logging
        # ====================================================

        if self.log_response:

            response_content_type = response.headers.get(
                "content-type", ""
            ).lower()

            if "application/json" in response_content_type:

                original_iterator = response.body_iterator

                async def logging_iterator():
                    captured = bytearray()
                    truncated = False

                    async for chunk in original_iterator:

                        chunk_bytes = (
                            chunk.encode("utf-8")
                            if isinstance(chunk, str)
                            else bytes(chunk)
                        )

                        remaining = (
                            self.max_body_length
                            - len(captured)
                        )

                        if remaining > 0:
                            captured.extend(
                                chunk_bytes[:remaining]
                            )

                        if len(chunk_bytes) > remaining:
                            truncated = True

                        yield chunk

                    if truncated:
                        self.logger.debug(
                            "Response Body: "
                            "[Large JSON response omitted]"
                        )
                    else:
                        self.logger.debug(
                            f"Response Body: "
                            f"{self._format_body(bytes(captured))}"
                        )

                response.body_iterator = logging_iterator()

        return response