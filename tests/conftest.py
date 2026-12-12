"""Shared fixtures. Unit tests use NO network: a deterministic fake embedder and a
scripted fake Anthropic client. Real-API tests live in test_e2e.py (opt-in)."""
from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
import pytest

from hecwise.config import load_settings


class FakeEmbedder:
    """Bag-of-words hashing embedder: similar texts -> similar vectors, offline."""
    model = "fake-embed"

    def __init__(self, dim=256, fail=False):
        self.dim = dim
        self.fail = fail

    def embed(self, texts, purpose="query"):
        from hecwise.kb.embeddings import EmbeddingError

        if self.fail:
            raise EmbeddingError("offline")
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in re.findall(r"\w{3,}", t.lower()):
                out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % self.dim] += 1
            out[i] /= np.linalg.norm(out[i]) + 1e-9
        return out


@pytest.fixture(autouse=True)
def _no_deployment_env(monkeypatch):
    """A developer's .env may hold production web settings (HTTPS-only cookies, a public URL).
    The tests talk plain HTTP to http://testserver, so pin them; .env never overrides a variable
    that is already set."""
    monkeypatch.setenv("HECWISE_COOKIE_SECURE", "0")
    monkeypatch.setenv("HECWISE_PUBLIC_URL", "")


@pytest.fixture
def settings(tmp_path):
    s = load_settings(data_dir=tmp_path / "data")
    s.raw["models"]["server_side_fallbacks"] = False
    s.raw["retrieval"]["min_semantic_score"] = 0.05
    return s


# ------------------------------------------------------------ fake Anthropic
def block_text(text):
    return SimpleNamespace(type="text", text=text, model_dump=lambda: {"type": "text", "text": text})


def block_tool(name, input_, id_):
    return SimpleNamespace(type="tool_use", name=name, input=input_, id=id_,
                           model_dump=lambda: {"type": "tool_use", "name": name, "input": input_, "id": id_})


def response(blocks, stop_reason="end_turn", model="claude-opus-5-5"):
    usage = SimpleNamespace(input_tokens=100, output_tokens=50, cache_read_input_tokens=0,
                            cache_creation_input_tokens=0, server_tool_use=None)
    return SimpleNamespace(content=blocks, stop_reason=stop_reason, usage=usage, model=model, container=None)


class _FakeStream:
    """Mimics the SDK stream: iterable (events) and get_final_message()."""

    def __init__(self, resp):
        self.resp = resp

    def __iter__(self):
        return iter(())

    def get_final_message(self):
        return self.resp


class FakeAnthropic:
    """Scripted client. `script` handles orchestrator/research calls in order;
    `verifier` produces the JSON for calls that request structured output."""

    def __init__(self, script, verifier=None):
        self.script = list(script)
        self.verifier = verifier or (lambda kwargs: {"claims": [], "uncited_material_claims": [], "omissions": [],
                                                     "overall": "ok"})
        self.calls = []
        outer = self

        class _Messages:
            @contextmanager
            def stream(self, **kwargs):
                outer.calls.append(kwargs)
                if (kwargs.get("output_config") or {}).get("format"):
                    data = outer.verifier(kwargs)
                    resp = response([block_text(json.dumps(data))], model=kwargs["model"])
                else:
                    item = outer.script.pop(0)
                    resp = item(kwargs) if callable(item) else item
                yield _FakeStream(resp)

        self.beta = SimpleNamespace(messages=_Messages())
