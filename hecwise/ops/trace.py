"""Per-turn execution scope: accounting, structured execution events and cancellation.

A `TurnScope` lives in a context variable, so concurrent turns (web server threads)
never mix their token/cost accounting or their events. Parallel tool calls inside a
turn run through `submit_in_context`, which carries the scope into worker threads.

Events describe *operations* (agents, tools, retrieval hits, verification verdicts,
timings): never hidden reasoning, system prompts or credentials.
"""
from __future__ import annotations

import contextvars
import threading
import time
from typing import Callable


class TurnCancelled(BaseException):
    """Raised at the next checkpoint when the user stops a running turn.

    Derives from BaseException so generic `except Exception` handlers inside tools
    cannot swallow it."""


class TurnScope:
    def __init__(self, emit: Callable[[dict], None] | None = None, cancel: threading.Event | None = None,
                 user_id: str | None = None, source: str = "cli"):
        self.emit_fn = emit
        self.cancel = cancel or threading.Event()
        self.user_id = user_id
        self.source = source
        self.turn_id: str | None = None
        self.conversation: str | None = None
        self.acc = self.new_acc()
        self.t0 = time.time()
        self.lock = threading.Lock()
        self.seq = 0
        self.events: list[dict] = []

    @staticmethod
    def new_acc() -> dict:
        return {"cost": 0.0, "in": 0, "out": 0, "errors": 0, "calls": 0}

    def start(self, turn_id: str, conversation: str) -> None:
        self.turn_id, self.conversation = turn_id, conversation
        self.acc = self.new_acc()
        self.t0 = time.time()
        self.events = []

    def emit(self, type_: str, **data) -> None:
        with self.lock:
            self.seq += 1
            event = {"type": type_, "seq": self.seq, "t": round(time.time() - self.t0, 3), **data}
            self.events.append(event)
        if self.emit_fn:
            try:
                self.emit_fn(event)
            except Exception:  # a broken listener must never break a turn
                pass

    def check_cancel(self) -> None:
        if self.cancel.is_set():
            raise TurnCancelled()


_current: contextvars.ContextVar[TurnScope | None] = contextvars.ContextVar("hecwise_turn_scope", default=None)


def current() -> TurnScope | None:
    return _current.get()


def activate(scope: TurnScope) -> contextvars.Token:
    return _current.set(scope)


def ensure() -> TurnScope:
    scope = _current.get()
    if scope is None:
        scope = TurnScope()
        _current.set(scope)
    return scope


def emit(type_: str, **data) -> None:
    scope = _current.get()
    if scope is not None:
        scope.emit(type_, **data)


def check_cancel() -> None:
    scope = _current.get()
    if scope is not None:
        scope.check_cancel()


def submit_in_context(pool, fn, *args):
    """Submit to a thread pool while keeping the current turn scope."""
    ctx = contextvars.copy_context()
    return pool.submit(ctx.run, fn, *args)
