"""Thin wrapper around the Anthropic Messages API.

Responsibilities: one place for model parameters (effort, thinking display, caching,
server-side refusal fallbacks), streaming for timeout safety, usage/cost accounting
into RAGOps, and typed error translation for graceful recovery. The SDK itself
retries transient failures (max_retries), so there is no retry loop here.
"""
from __future__ import annotations

import logging
import time

import anthropic

from hecwise.ops import trace

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1"}


class LLMError(RuntimeError):
    """A model call failed after the SDK's own retries. `user_message` is safe to show."""

    def __init__(self, user_message: str, kind: str):
        super().__init__(user_message)
        self.user_message = user_message
        self.kind = kind


class LLM:
    def __init__(self, settings, metrics=None, client=None):
        self.settings = settings
        self.metrics = metrics
        lim = settings.limits
        self._client = client
        self._timeout = lim.get("request_timeout_s", 180)
        self._retries = lim.get("sdk_max_retries", 2)
        self.use_fallbacks = bool(settings.models.get("server_side_fallbacks", True))

    @property
    def client(self):
        if self._client is None:
            self._client = anthropic.Anthropic(max_retries=self._retries, timeout=self._timeout)
        return self._client

    def create(self, *, model: str, agent: str, messages: list, system=None, tools=None,
               max_tokens: int = 16000, effort: str | None = None, output_format: dict | None = None,
               container: str | None = None, cache: bool = True, tool_choice: dict | None = None):
        kwargs: dict = {"model": model, "max_tokens": max_tokens, "messages": messages}
        betas: list[str] = []
        if system is not None:
            if cache and isinstance(system, str):
                # explicit breakpoint: tools + system prompt are reused across turns and agents
                system = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
            kwargs["system"] = system
        if tools:
            kwargs["tools"] = tools
            if tool_choice:
                kwargs["tool_choice"] = tool_choice
        output_config: dict = {}
        if effort:
            output_config["effort"] = effort
        if output_format:
            output_config["format"] = output_format
        if output_config:
            kwargs["output_config"] = output_config
        if cache:
            kwargs["cache_control"] = {"type": "ephemeral"}
        if container:
            kwargs["container"] = container
        if self.use_fallbacks and model in FALLBACK_MODELS:
            betas.append(FALLBACK_BETA)
            kwargs["fallbacks"] = "default"
        if betas:
            kwargs["betas"] = betas

        scope = trace.current()
        if scope is not None:
            scope.check_cancel()
            scope.emit("llm_start", agent=agent, model=model)
        t0 = time.time()
        try:
            with self.client.beta.messages.stream(**kwargs) as stream:
                if scope is not None:
                    # consume the stream event by event so a Stop request takes effect mid-generation
                    for _ in stream:
                        if scope.cancel.is_set():
                            raise trace.TurnCancelled()
                resp = stream.get_final_message()
        except anthropic.BadRequestError as exc:
            msg = str(getattr(exc, "message", exc))
            if "fallback" in msg.lower() and kwargs.get("fallbacks"):
                # account does not accept the beta: disable and retry once, deterministically
                log.warning("server-side fallbacks rejected; disabling: %s", msg)
                self.use_fallbacks = False
                return self.create(model=model, agent=agent, messages=messages, system=system, tools=tools,
                                   max_tokens=max_tokens, effort=effort, output_format=output_format,
                                   container=container, cache=cache, tool_choice=tool_choice)
            self._fail(agent, "bad_request", msg)
            raise LLMError(f"The model request was rejected ({msg[:200]}).", "bad_request") from exc
        except anthropic.AuthenticationError as exc:
            self._fail(agent, "auth", "authentication failed")
            raise LLMError("Anthropic authentication failed: check ANTHROPIC_API_KEY in .env.", "auth") from exc
        except anthropic.PermissionDeniedError as exc:
            self._fail(agent, "permission", "permission denied")
            raise LLMError("The API key lacks permission for this model or feature.", "permission") from exc
        except anthropic.NotFoundError as exc:
            self._fail(agent, "not_found", model)
            raise LLMError(f"Model '{model}' was not found. Check config/settings.yaml.", "not_found") from exc
        except anthropic.RateLimitError as exc:
            self._fail(agent, "rate_limit", "rate limited after retries")
            raise LLMError("Rate limited by the API (after retries). Please wait a moment and try again.",
                           "rate_limit") from exc
        except anthropic.APIStatusError as exc:
            self._fail(agent, f"status_{exc.status_code}", str(exc)[:200])
            raise LLMError(f"The API returned an error ({exc.status_code}). Please retry.", "status") from exc
        except anthropic.APIConnectionError as exc:
            self._fail(agent, "connection", str(exc)[:200])
            raise LLMError("Network error reaching the Anthropic API. Check your connection.", "connection") from exc

        latency = time.time() - t0
        cost = self._account(agent, model, resp, latency)
        if scope is not None:
            u = resp.usage
            scope.emit("llm_end", agent=agent, model=model, served_by=getattr(resp, "model", model) or model,
                       latency_s=round(latency, 2), stop_reason=resp.stop_reason or "",
                       input_tokens=(getattr(u, "input_tokens", 0) or 0) + (getattr(u, "cache_read_input_tokens", 0) or 0)
                       + (getattr(u, "cache_creation_input_tokens", 0) or 0),
                       cached_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
                       output_tokens=getattr(u, "output_tokens", 0) or 0, cost_usd=round(cost or 0.0, 5))
        return resp

    def _fail(self, agent: str, kind: str, detail: str) -> None:
        if self.metrics:
            self.metrics.record_error(f"llm:{agent}", f"{kind}: {detail}")

    def _account(self, agent: str, model: str, resp, latency: float) -> float:
        if not self.metrics:
            return 0.0
        u = resp.usage
        stu = getattr(u, "server_tool_use", None)
        searches = getattr(stu, "web_search_requests", 0) or 0 if stu else 0
        served = getattr(resp, "model", model) or model
        cost = self.metrics.record_llm_call(
            model=served, agent=agent,
            input_tokens=getattr(u, "input_tokens", 0) or 0,
            output_tokens=getattr(u, "output_tokens", 0) or 0,
            cache_read=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write=getattr(u, "cache_creation_input_tokens", 0) or 0,
            web_searches=searches, latency_s=latency, stop_reason=resp.stop_reason or "", served_by=served)
        if served != model:
            self.metrics.event("model_fallback", {"agent": agent, "requested": model, "served_by": served})
        if resp.stop_reason == "refusal":
            self.metrics.event("model_refusal", {"agent": agent, "model": served})
        return cost


def text_of(resp) -> str:
    return "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text").strip()
