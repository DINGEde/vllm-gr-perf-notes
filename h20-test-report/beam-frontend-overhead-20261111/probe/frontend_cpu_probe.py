"""Benchmark-only frontend CPU probe: zero-sync spans on the serving envelope.

The Worker probe (``frontend_probe.py``) measures the six CUDA intervals. It
cannot see anything outside those intervals, which is where the residual
Outside time lives. This module instruments the *frontend process* instead:
the gRPC servicer envelope and the Beam client that talks to EngineCore.

Design follows the Worker probe so both can run without disturbing the
measurement:

* Only ``time.perf_counter_ns()`` is read inside a request (on Linux that is
  ``clock_gettime(CLOCK_MONOTONIC)``), so the client's timestamps and these
  share one host-wide axis.
* Nothing is written, flushed or synchronised inside a request; spans
  accumulate in a list.
* Records leave the process through the benchmark's existing drain RPC, which
  is excluded from every measured sample.

Spans are recorded as (name, t0, t1) and nest like this:

    execute
      build_batch
      submit_once
      wait_final
        terminal_result
      build_response
      close

Both ends of the envelope are bounded, so every gap between spans is
attributable.
"""

import json
import os
import time

now = time.perf_counter_ns

_ENABLED = False
_INSTALLED = False
_ACTIVE = None
_PENDING = []
_SEQUENCE = [0]


def _record(name, t0, t1):
    if _ACTIVE is not None:
        _ACTIVE["spans"].append((name, t0, t1))


def _wrap_sync(owner, name, kind):
    original = getattr(owner, name, None)
    if original is None or getattr(original, "_cpu_probe", False):
        return

    def wrapper(*args, **kwargs):
        if not _ENABLED:
            return original(*args, **kwargs)
        t0 = now()
        try:
            return original(*args, **kwargs)
        finally:
            _record(kind, t0, now())

    wrapper._cpu_probe = True
    setattr(owner, name, wrapper)


def _wrap_async(owner, name, kind):
    original = getattr(owner, name, None)
    if original is None or getattr(original, "_cpu_probe", False):
        return

    async def wrapper(*args, **kwargs):
        if not _ENABLED:
            return await original(*args, **kwargs)
        t0 = now()
        try:
            return await original(*args, **kwargs)
        finally:
            _record(kind, t0, now())

    wrapper._cpu_probe = True
    setattr(owner, name, wrapper)


def install():
    """Patch the frontend envelope and the client-to-EngineCore calls."""
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True

    from vllm_gr.entrypoints.beam_search_v1 import client as client_module
    from vllm_gr.entrypoints.grpc import serving

    servicer = serving.BeamVllmEngineServicer
    _wrap_sync(servicer, "build_batch", "build_batch")
    _wrap_sync(servicer, "build_response", "build_response")

    beam_client = client_module.AsyncBeamSearchClient
    _wrap_async(beam_client, "submit_once", "submit_once")
    # wait_final returns once the terminal result exists, so it also bounds
    # every CUDA interval plus the terminal validation that runs inside it.
    _wrap_async(beam_client, "wait_final", "wait_final")
    _wrap_async(beam_client, "close", "close")

    original_execute = servicer._execute
    if not getattr(original_execute, "_cpu_probe", False):

        async def execute(self, *args, **kwargs):
            global _ACTIVE
            if not _ENABLED:
                return await original_execute(self, *args, **kwargs)
            # One explicit batch is in flight, so one slot is enough.
            _ACTIVE = {"spans": []}
            t0 = now()
            try:
                return await original_execute(self, *args, **kwargs)
            finally:
                _ACTIVE["spans"].append(("execute", t0, now()))
                _PENDING.append(_ACTIVE)
                _ACTIVE = None

        execute._cpu_probe = True
        servicer._execute = execute


def configure(enabled):
    install()
    if _ACTIVE is not None or _PENDING:
        raise RuntimeError("Drain the frontend probe before reconfiguring")
    global _ENABLED
    _ENABLED = bool(enabled)
    return {"enabled": _ENABLED, "pid": os.getpid()}


def drain():
    """Drain pending rows and append them to disk; runs outside the timed RPC."""
    rows, _PENDING[:] = list(_PENDING), []
    if not rows:
        return 0
    directory = os.environ.get("GR_FRONTEND_PROBE_DIR")
    if not directory:
        return 0
    os.makedirs(directory, exist_ok=True)
    _SEQUENCE[0] += 1
    path = os.path.join(directory, f"frontend-{_SEQUENCE[0]:04d}.json")
    with open(path, "w") as handle:
        json.dump(rows, handle)
    return len(rows)
