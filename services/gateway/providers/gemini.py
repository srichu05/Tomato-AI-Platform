"""Google Gemini OpenAI-compatible provider adapter."""

from typing import Any, Dict

from services.gateway.providers.base import BaseProviderAdapter


class GeminiProvider(BaseProviderAdapter):
    name = "gemini"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai",
    ) -> None:
        super().__init__(api_key=api_key, base_url=base_url)

    def supports_model(self, model: str) -> bool:
        m = (model or "").strip().lower()
        return m.startswith("gemini-")

    def prepare_payload(self, payload: Dict[str, Any], stream: bool) -> Dict[str, Any]:
        body = super().prepare_payload(payload, stream=stream)
        # Drop null optional fields that Gemini's OpenAI-compat layer can reject
        for key in ("tool_choice", "tools", "response_format"):
            if key in body and body[key] is None:
                body.pop(key)
        return body
