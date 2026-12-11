"""Embedding client (OpenAI text-embedding-3-large, reduced to 1024 dims).

Only text from documents that passed the eligibility policy is ever embedded.
"""
from __future__ import annotations

import logging
import time

import numpy as np

log = logging.getLogger(__name__)


class EmbeddingError(RuntimeError):
    pass


class Embedder:
    def __init__(self, model: str = "text-embedding-3-large", dimensions: int = 1024,
                 batch_size: int = 64, metrics=None, pricing: dict | None = None):
        self.model = model
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.metrics = metrics
        self.pricing = pricing or {}
        self._client = None
        self._cache: dict[str, np.ndarray] = {}

    @property
    def client(self):
        if self._client is None:
            import openai

            self._client = openai.OpenAI(max_retries=2, timeout=60)
        return self._client

    def embed(self, texts: list[str], purpose: str = "query") -> np.ndarray:
        out: list[np.ndarray | None] = [self._cache.get(t) if purpose == "query" else None for t in texts]
        todo = [i for i, v in enumerate(out) if v is None]
        for start in range(0, len(todo), self.batch_size):
            idx = todo[start:start + self.batch_size]
            batch = [texts[i][:24000] for i in idx]
            t0 = time.time()
            try:
                resp = self.client.embeddings.create(model=self.model, input=batch, dimensions=self.dimensions)
            except Exception as exc:
                if self.metrics:
                    self.metrics.record_error("embeddings", type(exc).__name__)
                raise EmbeddingError(f"embedding request failed: {type(exc).__name__}: {exc}") from exc
            tokens = getattr(resp.usage, "total_tokens", 0) or 0
            if self.metrics:
                price = self.pricing.get(self.model, {}).get("input", 0.0)
                self.metrics.record_llm_call(model=self.model, agent=f"embed_{purpose}", input_tokens=tokens,
                                             output_tokens=0, latency_s=time.time() - t0,
                                             cost_usd=tokens * price / 1e6)
            for i, d in zip(idx, resp.data):
                v = np.asarray(d.embedding, dtype=np.float32)
                v /= (np.linalg.norm(v) + 1e-9)
                out[i] = v
                if purpose == "query":
                    self._cache[texts[i]] = v
        return np.vstack(out) if out else np.zeros((0, self.dimensions), dtype=np.float32)
