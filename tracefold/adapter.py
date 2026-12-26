"""Opt-in observation for a serial Python host with injected read tools."""

from functools import wraps
from inspect import isasyncgenfunction, iscoroutinefunction, isgeneratorfunction
from math import isfinite
from types import MappingProxyType
from uuid import uuid4

from .mine import NAME
from .online import AgentJIT


def _sync(fn):
    return callable(fn) and not any(
        iscoroutinefunction(f) or isasyncgenfunction(f) or isgeneratorfunction(f)
        for f in (fn, fn.__call__)
    )


def _named_strings(kwargs):
    return all(
        type(k) is str and NAME.fullmatch(k) and type(v) is str and v for k, v in kwargs.items()
    )


def _flat(row):
    return type(row) is dict and all(
        type(key) is str
        and NAME.fullmatch(key)
        and (
            value is None
            or type(value) in (str, int, bool)
            or (type(value) is float and isfinite(value))
        )
        for key, value in row.items()
    )


def _replay(tool):
    @wraps(tool)
    def read(**kwargs):
        result = tool(**kwargs)
        if not _flat(result):
            raise ValueError("unsupported read result")  # Runtime invalidates and falls back
        return result

    return read


def adapt(run, read_tools, path, *, version, policy=None, teacher=None, decide=None):
    """Return an AgentJIT for ``run(query, tools) -> str``.

    Pass only trusted, synchronous, permission-checked reads; the mapping is the
    allowlist. Never wrap writes or hosts with hidden side effects. A replay may
    skip the host or repeat reads before falling back. Use a private registry per
    permission scope and bump version when the host or tool contract changes.
    Without an explicit ReplayPolicy this only calls the original. The policy
    must certify the intent, field and applicable conditions on current reads,
    not just that the host once returned this column. Never reuse a dirty path.
    Raw observations stay in worker memory. Templates retain request wording;
    optional teacher/decide callbacks must also be trusted with their inputs.

    Only named string kwargs and flat dictionary results are learnable. Other
    calls run unchanged but disqualify the entire request from learning.
    """
    tools = dict(read_tools)
    if not _sync(run):
        raise ValueError("a synchronous host is required")
    for name, tool in tools.items():
        if type(name) is not str or not NAME.fullmatch(name) or not _sync(tool):
            raise ValueError("expected named synchronous read tools")

    def original(query):
        steps = []
        attempts = 0

        def wrap(name, tool):
            @wraps(tool)
            def read(*args, **kwargs):
                # Only a complete, sequential prefix can be recorded. A caught
                # exception or an overlapping call leaves a gap for the whole run.
                nonlocal attempts
                sequential = steps is not None and attempts == len(steps)
                attempts += 1
                result = tool(*args, **kwargs)
                if sequential and not args and _named_strings(kwargs) and _flat(result):
                    steps.append(
                        {"type": "TOOL", "name": name, "input": kwargs, "output": result.copy()}
                    )
                return result

            return read

        reads = MappingProxyType({name: wrap(name, tool) for name, tool in tools.items()})
        try:
            answer = run(query, reads)
        finally:
            recorded, steps = steps, None  # detach even if the host retains a wrapper
        if attempts != len(recorded) or type(answer) is not str or not answer.strip():
            recorded = []
        return {"id": uuid4().hex, "input": query, "output": answer, "observations": recorded}

    replay = {name: _replay(tool) for name, tool in tools.items()}
    jit = AgentJIT(
        replay, original, path, version=version, policy=policy, teacher=teacher, decide=decide
    )
    jit.tools = MappingProxyType(replay)
    return jit
