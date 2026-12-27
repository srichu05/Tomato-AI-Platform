"""Base provider adapter interface and shared OpenAI-compatible HTTP logic."""

from abc import ABC, abstractmethod
from typing import Any, AsyncIterator, Dict, Tuple

import httpx


class ProviderError(Exception):
    """Normalized upstream provider error."""

    def __init__(
        self,
        provider: str,
        status_code: int,
        message: str,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.message = message
        self.retryable = retryable


class BaseProviderAdapter(ABC):
    """Shared async adapter contract for OpenAI-compatible LLM providers."""

    name: str
    endpoint_url: str

    def __init__(self, api_key: str, base_url: str) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.endpoint_url = f"{self.base_url}/chat/completions"

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def prepare_payload(self, payload: Dict[str, Any], stream: bool) -> Dict[str, Any]:
        """Clone payload and ensure include_usage is enabled for SSE streams."""
        body = dict(payload)
        body["stream"] = stream
        if stream:
            stream_opts = dict(body.get("stream_options") or {})
            stream_opts.setdefault("include_usage", True)
            body["stream_options"] = stream_opts
        return body

    async def chat_completion(
        self,
        client: httpx.AsyncClient,
        payload: Dict[str, Any],
        timeout: float,
    ) -> Tuple[Dict[str, Any], int]:
        """Execute a non-streaming chat completion request."""
        body = self.prepare_payload(payload, stream=False)
        try:
            resp = await client.post(
                self.endpoint_url,
                headers=self._headers(),
                json=body,
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            raise ProviderError(self.name, 504, f"{self.name} timed out", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                self.name, 502, f"{self.name} network error: {type(exc).__name__}", retryable=True
            ) from exc

        if resp.status_code >= 400:
            detail = _extract_error_message(resp)
            is_tool_use_failed = (
                self.name == "groq"
                and resp.status_code == 400
                and ("tool_use_failed" in resp.text.lower() or "failed to call a function" in detail.lower())
            )
            retryable = resp.status_code == 429 or resp.status_code >= 500 or is_tool_use_failed
            raise ProviderError(self.name, resp.status_code, detail, retryable=retryable)

        return resp.json(), resp.status_code

    async def open_stream(
        self,
        client: httpx.AsyncClient,
        payload: Dict[str, Any],
        timeout: float,
    ) -> Tuple[httpx.Response, AsyncIterator[bytes]]:
        """Open upstream SSE stream and verify HTTP status before streaming starts."""
        body = self.prepare_payload(payload, stream=True)
        request = client.build_request(
            "POST",
            self.endpoint_url,
            headers=self._headers(),
            json=body,
            timeout=timeout,
        )
        try:
            resp = await client.send(request, stream=True)
        except httpx.TimeoutException as exc:
            raise ProviderError(self.name, 504, f"{self.name} timed out", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                self.name, 502, f"{self.name} network error: {type(exc).__name__}", retryable=True
            ) from exc

        if resp.status_code >= 400:
            try:
                raw = await resp.aread()
                detail = _extract_error_message_from_bytes(raw, resp.status_code)
            finally:
                await resp.aclose()
            retryable = resp.status_code == 429 or resp.status_code >= 500
            raise ProviderError(self.name, resp.status_code, detail, retryable=retryable)

        async def _iter_bytes() -> AsyncIterator[bytes]:
            try:
                async for chunk in resp.aiter_bytes():
                    if chunk:
                        yield chunk
            finally:
                await resp.aclose()

        return resp, _iter_bytes()

    @abstractmethod
    def supports_model(self, model: str) -> bool:
        """Return True if this adapter owns the given explicit model name."""


def _extract_error_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, list) and data:
            data = data[0]
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if err:
                return str(err)
    except Exception:
        pass
    return f"Upstream HTTP {resp.status_code}"


def _extract_error_message_from_bytes(raw: bytes, status_code: int) -> str:
    try:
        import json

        data = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(data, list) and data:
            data = data[0]
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if err:
                return str(err)
    except Exception:
        pass
    return f"Upstream HTTP {status_code}"
