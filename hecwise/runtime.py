"""Builds the shared runtime objects (settings, metrics, LLM, store, retriever...)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from hecwise.config import Settings, load_settings
from hecwise.kb.embeddings import Embedder
from hecwise.kb.retrieval import HybridRetriever
from hecwise.kb.store import KnowledgeStore
from hecwise.llm.client import LLM
from hecwise.ops.metrics import Metrics
from hecwise.security.policy import Manifest


@dataclass
class Runtime:
    settings: Settings
    metrics: Metrics
    llm: LLM
    manifest: Manifest
    store: KnowledgeStore
    embedder: Embedder
    retriever: HybridRetriever


def build_runtime(settings: Settings | None = None, data_dir: Path | None = None, llm_client=None,
                  embedder: Embedder | None = None, manifest: Manifest | None = None) -> Runtime:
    settings = settings or load_settings(data_dir=data_dir)
    metrics = Metrics(settings.ragops_path, settings.pricing, settings.privacy.get("log_user_text", False))
    llm = LLM(settings, metrics, client=llm_client)
    manifest = manifest or Manifest()
    store = KnowledgeStore(settings.index_path)
    e = settings.embeddings
    embedder = embedder or Embedder(e.get("model"), e.get("dimensions", 1024), e.get("batch_size", 64),
                                    metrics=metrics, pricing=settings.pricing)
    retriever = HybridRetriever(store, embedder, settings, metrics)
    return Runtime(settings, metrics, llm, manifest, store, embedder, retriever)
