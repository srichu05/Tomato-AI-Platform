"""Groq OpenAI-compatible provider adapter."""

from services.gateway.providers.base import BaseProviderAdapter

_GROQ_MODEL_PREFIXES = ("llama-", "mixtral-", "gemma", "qwen", "openai/gpt-oss")


class GroqProvider(BaseProviderAdapter):
    name = "groq"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.groq.com/openai/v1",
    ) -> None:
        super().__init__(api_key=api_key, base_url=base_url)

    def supports_model(self, model: str) -> bool:
        m = (model or "").strip().lower()
        return m.startswith(_GROQ_MODEL_PREFIXES)
