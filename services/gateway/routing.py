"""Dynamic policy routing, X-Tomato-Chaos parsing, and retry backoff helpers (M2)."""

from dataclasses import dataclass
import random
from typing import Dict, List, Optional, Sequence, Set, Tuple

from packages.shared.config import Settings
from services.gateway.providers.base import BaseProviderAdapter


@dataclass(frozen=True)
class Candidate:
    """Single upstream provider + model attempt target."""

    provider: str
    model: str


def parse_chaos_header(header_value: Optional[str]) -> Set[str]:
    """Parse X-Tomato-Chaos header values case-insensitively.

    Supports:
      - `fail-provider=groq`
      - `fail-provider=groq,gemini`
      - `fail-provider=groq; fail-provider=gemini`
    """
    if not header_value:
        return set()

    failed: Set[str] = set()
    for directive in header_value.split(";"):
        part = directive.strip()
        if not part or "=" not in part:
            continue
        key, value = part.split("=", 1)
        if key.strip().lower() == "fail-provider":
            for name in value.split(","):
                cleaned = name.strip().lower()
                if cleaned:
                    failed.add(cleaned)
    return failed


def _default_model_for(provider: str, routing_policy: str, settings: Settings) -> str:
    policy = (routing_policy or "cheapest").strip().lower()
    if provider == "groq":
        return settings.groq_quality_model if policy == "best_quality" else settings.groq_fast_model
    if provider == "gemini":
        return settings.gemini_default_model
    return settings.gemini_default_model


def resolve_candidates(
    model_requested: str,
    routing_policy: str,
    active_providers: Sequence[str],
    providers: Dict[str, BaseProviderAdapter],
    settings: Settings,
) -> List[Candidate]:
    """Build ordered (provider, model) candidate chain for routing & failover.

    - Known model name: puts its owning (provider, model) first, then appends
      fallback candidates from the remaining active provider(s).
    - Unknown model (including "auto"): orders candidates by team policy:
        * cheapest:     gemini default -> groq fast
        * fastest:      groq fast      -> gemini default
        * best_quality: groq quality   -> gemini default
    Only providers present in `active_providers` (and instantiated) are returned.
    """
    available = [p.lower() for p in active_providers if p.lower() in providers]
    if not available:
        return []

    model = (model_requested or "auto").strip()
    policy = (routing_policy or "cheapest").strip().lower()

    chain: List[Candidate] = []
    seen_providers: Set[str] = set()

    # 1. Explicit known model routing
    if model.lower() != "auto":
        for name in available:
            adapter = providers[name]
            if adapter.supports_model(model):
                chain.append(Candidate(provider=name, model=model))
                seen_providers.add(name)
                break
        if chain:
            for name in available:
                if name not in seen_providers:
                    chain.append(
                        Candidate(
                            provider=name,
                            model=_default_model_for(name, policy, settings),
                        )
                    )
                    seen_providers.add(name)
            return chain

    # 2. Policy-based chain for "auto" or unknown model names
    policy_map: Dict[str, List[Tuple[str, str]]] = {
        "cheapest": [
            ("gemini", settings.gemini_default_model),
            ("groq", settings.groq_fast_model),
        ],
        "fastest": [
            ("groq", settings.groq_fast_model),
            ("gemini", settings.gemini_default_model),
        ],
        "best_quality": [
            ("groq", settings.groq_quality_model),
            ("gemini", settings.gemini_default_model),
        ],
    }
    ordered = policy_map.get(policy, policy_map["cheapest"])
    for provider_name, target_model in ordered:
        if provider_name in available and provider_name not in seen_providers:
            chain.append(Candidate(provider=provider_name, model=target_model))
            seen_providers.add(provider_name)

    # Include any additional active provider not covered above
    for name in available:
        if name not in seen_providers:
            chain.append(Candidate(provider=name, model=_default_model_for(name, policy, settings)))
            seen_providers.add(name)

    return chain


def compute_backoff_seconds(attempt: int) -> float:
    """Bounded jittered exponential backoff (capped at 1.5s)."""
    base = 0.15 * (2 ** max(0, attempt))
    jitter = random.uniform(0.0, 0.1)
    return min(1.5, base + jitter)
