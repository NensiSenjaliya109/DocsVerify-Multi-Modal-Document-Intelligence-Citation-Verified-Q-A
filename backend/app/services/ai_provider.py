"""Configurable AI provider layer (Gemini + deterministic local fallback/mock).

Strictly guards against silently switching embedding providers when dimensions differ.
Tracks API usage, tokens, latency, failures, and retries with exponential backoff.
"""

import hashlib
import json
import math
import random
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.config import get_settings
from app.logging_config import get_logger
from app.models import ApiUsageMetric
from app.services.rate_limiter import api_rate_limiter

logger = get_logger(__name__)


@dataclass
class LLMResponse:
    text: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: int
    provider: str
    model: str
    retries: int = 0
    raw_json: Optional[Dict[str, Any]] = None


@dataclass
class EmbeddingResponse:
    vectors: List[List[float]]
    dimension: int
    model: str
    provider: str
    total_tokens: int
    latency_ms: int
    retries: int = 0


class EmbeddingProviderMismatchError(RuntimeError):
    """Raised when attempting to mix embeddings from incompatible models/dimensions."""


class BaseAIProvider(ABC):
    provider_name: str
    llm_model: str
    embedding_model: str
    embedding_dimension: int

    @abstractmethod
    def generate(self, prompt: str, system_instruction: str = "", json_mode: bool = False) -> LLMResponse:
        ...

    @abstractmethod
    def embed(self, texts: List[str]) -> EmbeddingResponse:
        ...


def _deterministic_embedding(text: str, dim: int = 768) -> List[float]:
    """Deterministic hashed n-gram embedding for offline/test environments.

    Preserves cosine similarity for overlapping words & bigrams so retrieval tests
    and local demos without an API key behave realistically.
    """
    vec = [0.0] * dim
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    if not tokens:
        return vec
    features = list(tokens)
    for i in range(len(tokens) - 1):
        features.append(f"{tokens[i]}_{tokens[i + 1]}")
    for feat in features:
        h = hashlib.sha256(feat.encode("utf-8")).digest()
        idx = int.from_bytes(h[:4], "big") % dim
        sign = 1.0 if (h[4] & 1) == 0 else -1.0
        weight = 1.0 + (h[5] / 255.0) * 0.25
        vec[idx] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


def cosine_similarity(a: Optional[List[float]], b: Optional[List[float]]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class MockAIProvider(BaseAIProvider):
    """Deterministic local provider used when GEMINI_API_KEY is absent or LLM_PROVIDER=mock."""

    def __init__(self, dimension: int | None = None):
        settings = get_settings()
        self.provider_name = "mock"
        self.llm_model = "local-deterministic-v1"
        self.embedding_model = "local-hash-ngram-v1"
        self.embedding_dimension = dimension or settings.embedding_dimension

    def generate(self, prompt: str, system_instruction: str = "", json_mode: bool = False) -> LLMResponse:
        start = time.monotonic()
        prompt_tokens = max(1, len(prompt.split()) + len(system_instruction.split()))
        text = "Based on the provided evidence, please review the cited sources."
        completion_tokens = max(1, len(text.split()))
        latency_ms = max(1, int((time.monotonic() - start) * 1000))
        return LLMResponse(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency_ms=latency_ms,
            provider=self.provider_name,
            model=self.llm_model,
        )

    def embed(self, texts: List[str]) -> EmbeddingResponse:
        start = time.monotonic()
        vectors = [_deterministic_embedding(t, self.embedding_dimension) for t in texts]
        total_tokens = sum(max(1, len((t or "").split())) for t in texts)
        latency_ms = max(1, int((time.monotonic() - start) * 1000))
        return EmbeddingResponse(
            vectors=vectors,
            dimension=self.embedding_dimension,
            model=self.embedding_model,
            provider=self.provider_name,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
        )


class GeminiAIProvider(BaseAIProvider):
    """Gemini provider using google-genai SDK with retry/backoff and rate-limit awareness."""

    def __init__(self):
        settings = get_settings()
        if not settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY must be set when using GeminiAIProvider.")
        self.provider_name = "gemini"
        self.api_key = settings.gemini_api_key
        self.llm_model = settings.gemini_llm_model
        self.embedding_model = settings.gemini_embedding_model
        self.embedding_dimension = settings.embedding_dimension
        self.max_retries = settings.llm_max_retries
        self.base_delay = settings.llm_retry_base_delay_seconds

        from google import genai
        self._client = genai.Client(api_key=self.api_key)

    def _sleep_backoff(self, attempt: int, is_rate_limit: bool = False) -> None:
        base = self.base_delay * (2.5 if is_rate_limit else 1.0)
        delay = base * (2 ** attempt)
        jitter = random.uniform(0.0, 0.4 * self.base_delay)
        time.sleep(min(delay + jitter, 30.0))

    @staticmethod
    def _is_rate_limit_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(tok in msg for tok in ("429", "resource_exhausted", "rate limit", "quota", "too many requests"))

    def generate(self, prompt: str, system_instruction: str = "", json_mode: bool = False) -> LLMResponse:
        last_err: Optional[Exception] = None
        est_tokens = max(10, int(len(prompt.split()) * 1.4))
        start = time.monotonic()

        for attempt in range(self.max_retries + 1):
            if not api_rate_limiter.can_proceed(est_tokens):
                if attempt < self.max_retries:
                    self._sleep_backoff(attempt)
                    continue
                raise RuntimeError("Local API rate limit exceeded (RPM/TPM). Retry later.")
            try:
                from google.genai import types
                cfg_kwargs: Dict[str, Any] = {}
                if system_instruction:
                    cfg_kwargs["system_instruction"] = system_instruction
                if json_mode:
                    cfg_kwargs["response_mime_type"] = "application/json"
                config = types.GenerateContentConfig(**cfg_kwargs) if cfg_kwargs else None

                resp = self._client.models.generate_content(
                    model=self.llm_model,
                    contents=prompt,
                    config=config,
                )
                latency_ms = max(1, int((time.monotonic() - start) * 1000))
                usage = getattr(resp, "usage_metadata", None)
                p_tok = int(getattr(usage, "prompt_token_count", est_tokens) or est_tokens)
                c_tok = int(getattr(usage, "candidates_token_count", 0) or len((resp.text or "").split()))
                tot = int(getattr(usage, "total_token_count", p_tok + c_tok) or (p_tok + c_tok))
                api_rate_limiter.record(tot)
                parsed = None
                if json_mode and resp.text:
                    try:
                        parsed = json.loads(resp.text)
                    except json.JSONDecodeError:
                        parsed = None
                return LLMResponse(
                    text=resp.text or "",
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    total_tokens=tot,
                    latency_ms=latency_ms,
                    provider=self.provider_name,
                    model=self.llm_model,
                    retries=attempt,
                    raw_json=parsed,
                )
            except Exception as exc:
                last_err = exc
                is_rl = self._is_rate_limit_error(exc)
                logger.warning("gemini_generate_retry", attempt=attempt, rate_limited=is_rl, error=str(exc))
                if attempt < self.max_retries:
                    self._sleep_backoff(attempt, is_rate_limit=is_rl)
        raise RuntimeError(f"Gemini generate failed after {self.max_retries + 1} attempts: {last_err}")

    def embed(self, texts: List[str]) -> EmbeddingResponse:
        if not texts:
            return EmbeddingResponse([], self.embedding_dimension, self.embedding_model, self.provider_name, 0, 0)
        last_err: Optional[Exception] = None
        est_tokens = sum(max(1, int(len((t or "").split()) * 1.3)) for t in texts)
        start = time.monotonic()

        for attempt in range(self.max_retries + 1):
            if not api_rate_limiter.can_proceed(est_tokens):
                if attempt < self.max_retries:
                    self._sleep_backoff(attempt)
                    continue
                raise RuntimeError("Local API rate limit exceeded for embeddings.")
            try:
                from google.genai import types
                resp = self._client.models.embed_content(
                    model=self.embedding_model,
                    contents=[types.Content(parts=[types.Part(text=t)]) for t in texts],
                    config=types.EmbedContentConfig(
                        output_dimensionality=self.embedding_dimension,
                    ),
                )
                vectors: List[List[float]] = []
                for emb in getattr(resp, "embeddings", []) or []:
                    vals = list(emb.values)
                    if len(vals) != self.embedding_dimension:
                        raise EmbeddingProviderMismatchError(
                            f"Embedding dimension mismatch: expected {self.embedding_dimension}, got {len(vals)} "
                            f"from model {self.embedding_model}."
                        )
                    vectors.append(vals)
                if len(vectors) != len(texts):
                    raise RuntimeError(
                        f"Embedding count mismatch: sent {len(texts)} text(s), received {len(vectors)} vector(s) "
                        f"from model {self.embedding_model}."
                    )
                latency_ms = max(1, int((time.monotonic() - start) * 1000))
                api_rate_limiter.record(est_tokens)
                return EmbeddingResponse(
                    vectors=vectors,
                    dimension=self.embedding_dimension,
                    model=self.embedding_model,
                    provider=self.provider_name,
                    total_tokens=est_tokens,
                    latency_ms=latency_ms,
                    retries=attempt,
                )
            except EmbeddingProviderMismatchError:
                raise
            except Exception as exc:
                last_err = exc
                is_rl = self._is_rate_limit_error(exc)
                logger.warning("gemini_embed_retry", attempt=attempt, rate_limited=is_rl, error=str(exc))
                if attempt < self.max_retries:
                    self._sleep_backoff(attempt, is_rate_limit=is_rl)
        raise RuntimeError(f"Gemini embed failed after {self.max_retries + 1} attempts: {last_err}")


def get_llm_provider() -> BaseAIProvider:
    settings = get_settings()
    if settings.llm_provider.lower() == "gemini" and settings.gemini_api_key:
        return GeminiAIProvider()
    return MockAIProvider()


def get_embedding_provider() -> BaseAIProvider:
    settings = get_settings()
    if settings.embedding_provider.lower() == "gemini" and settings.gemini_api_key:
        return GeminiAIProvider()
    return MockAIProvider()


def record_api_usage(
    db: Session,
    *,
    provider: str,
    operation: str,
    model: Optional[str],
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    latency_ms: int = 0,
    success: bool = True,
    retry_count: int = 0,
    document_id: Optional[str] = None,
    query_id: Optional[str] = None,
    error_message: Optional[str] = None,
) -> None:
    metric = ApiUsageMetric(
        provider=provider,
        operation=operation,
        model=model,
        document_id=document_id,
        query_id=query_id,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        latency_ms=latency_ms,
        success=success,
        retry_count=retry_count,
        error_message=error_message,
    )
    db.add(metric)
    db.commit()
