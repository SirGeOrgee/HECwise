"""Manual agentic loop shared by the orchestrator and the research agent.

A manual loop (rather than an SDK tool runner) because HECwise needs inline control
of every call: deterministic access checks, per-tool logging, a hard iteration cap,
a stop tool for structured hand-off, and graceful degradation on errors.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from hecwise.llm.client import text_of
from hecwise.ops import trace

PARALLEL_SLOW = {"delegate_research", "web_research"}


@dataclass
class LoopResult:
    text: str
    stop_reason: str
    messages: list
    stop_payload: dict | None = None
    iterations: int = 0
    hit_limit: bool = False
    notes: list = field(default_factory=list)


def run_tool_loop(*, llm, model: str, effort: str, agent: str, system, messages: list, tools: list,
                  toolbox, max_iterations: int, stop_tool: str | None = None,
                  max_tokens: int = 32000) -> LoopResult:
    iterations = 0
    pause_resumes = 0
    while True:
        trace.check_cancel()
        resp = llm.create(model=model, agent=agent, system=system, messages=messages, tools=tools,
                          effort=effort, max_tokens=max_tokens)
        messages.append({"role": "assistant", "content": resp.content})

        if resp.stop_reason == "refusal":
            return LoopResult(text_of(resp) or "", "refusal", messages, iterations=iterations)
        if resp.stop_reason == "pause_turn" and pause_resumes < 3:
            pause_resumes += 1
            continue
        if resp.stop_reason != "tool_use":
            return LoopResult(text_of(resp), resp.stop_reason or "end_turn", messages, iterations=iterations)

        calls = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]
        iterations += 1
        stop_payload = None
        results: list[dict] = [None] * len(calls)  # type: ignore[list-item]

        def execute(i_call):
            i, call = i_call
            if stop_tool and call.name == stop_tool:
                return i, ("Findings received.", False, call.input)
            out, is_err = toolbox.run(call.name, call.input)
            return i, (out, is_err, None)

        slow = sum(1 for c in calls if c.name in PARALLEL_SLOW)
        if len(calls) > 1 and slow:
            with ThreadPoolExecutor(max_workers=min(4, len(calls))) as pool:
                futures = [trace.submit_in_context(pool, execute, x) for x in enumerate(calls)]
                outcomes = [f.result() for f in futures]
        else:
            outcomes = [execute(x) for x in enumerate(calls)]
        for i, (out, is_err, payload) in outcomes:
            if payload is not None:
                stop_payload = payload
            block = {"type": "tool_result", "tool_use_id": calls[i].id, "content": out}
            if is_err:
                block["is_error"] = True
            results[i] = block
        # all results of one round go back in ONE user message
        messages.append({"role": "user", "content": results})

        if stop_payload is not None:
            return LoopResult("", "stop_tool", messages, stop_payload=stop_payload, iterations=iterations)

        if iterations >= max_iterations:
            # hard cap: one final call without tools to force a conclusion
            messages.append({"role": "user", "content": [{"type": "text", "text": (
                "Tool budget for this turn is exhausted. Do not call more tools. "
                + ("Call nothing; instead write your findings as plain text now." if stop_tool else
                   "Write the best final answer now from the evidence already gathered, and say explicitly "
                   "what could not be checked."))}]})
            resp = llm.create(model=model, agent=agent, system=system, messages=messages, tools=tools,
                              effort=effort, max_tokens=max_tokens, tool_choice={"type": "none"})
            messages.append({"role": "assistant", "content": resp.content})
            return LoopResult(text_of(resp), resp.stop_reason or "end_turn", messages, iterations=iterations,
                              hit_limit=True)
