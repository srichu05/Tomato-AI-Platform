"""Shared Pydantic schemas and API-key crypto helpers."""

import hashlib
import secrets
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field


def hash_api_key(raw_key: str) -> str:
    """Return deterministic SHA-256 hex digest for API key storage/lookup."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key(prefix: str = "tm_") -> Tuple[str, str, str]:
    """Generate a new API key and return (raw_key, key_prefix, key_hash)."""
    raw_key = f"{prefix}{secrets.token_urlsafe(32)}"
    key_prefix = raw_key[:11]
    return raw_key, key_prefix, hash_api_key(raw_key)


class AuthenticatedKey(BaseModel):
    """Cached auth context attached to authenticated gateway requests."""

    api_key_id: str
    team_id: str
    team_name: str
    routing_policy: str = "cheapest"
    rpm_limit: int = 60
    budget_inr: Decimal = Decimal("100.0")
    token_budget: int = 1_000_000
    blocked_topics: List[str] = Field(default_factory=list)


class ChatCompletionRequest(BaseModel):
    """OpenAI-compatible /v1/chat/completions payload allowing passthrough extras."""

    model_config = ConfigDict(extra="allow")

    model: str = "auto"
    messages: List[Dict[str, Any]]
    stream: bool = False
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    tools: Optional[List[Dict[str, Any]]] = None
    tool_choice: Optional[Any] = None
    response_format: Optional[Dict[str, Any]] = None
    stream_options: Optional[Dict[str, Any]] = None


class CreateEvalTeamRequest(BaseModel):
    """Body accepted by POST /api/eval/team (all fields optional)."""

    name: Optional[str] = None
    rpm: Optional[int] = Field(default=60, ge=1)
    budget_inr: Optional[float] = Field(default=100.0, ge=0.0)
    blocked_topics: Optional[List[str]] = Field(default_factory=list)
    routing_policy: Optional[str] = "cheapest"


class CreateEvalTeamResponse(BaseModel):
    api_key: str


class ProvidersResponse(BaseModel):
    providers: List[str]


class HealthResponse(BaseModel):
    status: str
    redis: str
    postgres: str
    providers: List[str]
    in_process_worker: bool
