"""One fixed-output inference inside a read-only tool. No agent routing or permissions."""

from copy import deepcopy
from dataclasses import dataclass
from math import isclose, isfinite
from re import fullmatch

PRIVATE = "tfPrivateChoice"


class Abstain(ValueError):
    """Stop the entire workflow; return control to the caller without a partial result."""


class Deferred(Abstain):
    """The validated decision explicitly declined to choose a label."""


@dataclass(frozen=True)
class ChoicePolicy:
    """Host-approved data flow. The sink argument must be non-authorizing."""

    source: str
    field: str
    sink: str
    argument: str
    labels: frozenset[str]


def _text(x):
    return type(x) is str and bool(x.strip()) and len(x) <= 512


def _accept(result, labels):
    if type(result) is not dict or result.get("type") != "choice":
        return None
    winner = result.get("choice")
    scores = result.get("probabilities")
    if (
        type(scores) is not dict
        or scores.keys() != labels
        or type(winner) is not str
        or winner not in labels
    ):
        return None
    if not all(type(p) in (int, float) and 0 <= p <= 1 and isfinite(p) for p in scores.values()):
        return None
    if not isclose(sum(scores.values()), 1, abs_tol=1e-4):
        return None
    top = scores[winner]
    second = max(p for k, p in scores.items() if k != winner)
    # Conservative policy, not a calibration guarantee.
    return winner if top >= 0.62 and top - second >= 0.18 else None


def lower(program, policy: ChoicePolicy):
    """Lower one decision into a private VM binding. Still validate the full lowered
    tool with the normal VM and host policy. Never publish PRIVATE in the agent menu
    or admit it in raw deterministic programs. The host owns the predictor and timeout.
    """
    match program:
        case [
            ["read", str() as src, source, dict()],
            ["decide", str() as dest, ref, instruction, dict() as criteria],
            ["read", str() as out, sink, dict() as args],
            ["return", dict() as fields],
        ]:
            pass
        case _:
            raise ValueError("unsupported decision program")
    if not (
        source == policy.source
        and sink == policy.sink
        and PRIVATE not in (source, sink)
        and ref == src + "." + policy.field
        and args == {policy.argument: dest}
        and len({src, dest, out}) == 3
        and fields
        and all(_text(v) and v.startswith(out + ".") for v in fields.values())
        and _text(instruction)
        and criteria.keys() == policy.labels
        and "defer" in criteria
        and 3 <= len(criteria) <= 10
        and all(
            _text(k) and fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,62}", k) and _text(v)
            for k, v in criteria.items()
        )
    ):
        raise ValueError("decision outside host policy")
    steps = deepcopy(program)
    steps[1] = ["read", dest, PRIVATE, {"state": ref}]
    question = {
        "decision": {"type": "choice", "instructions": instruction, "criteria": dict(criteria)}
    }
    labels = frozenset(criteria)

    def choose(text, predict):
        if not _text(text):
            raise Abstain("invalid decision input")
        try:
            answer = _accept(predict(text, deepcopy(question)), labels)
        except Exception:  # noqa: BLE001 - do not leak predictor exceptions to the agent
            answer = None
        if answer is None:
            raise Abstain("decision unavailable")
        if answer == "defer":
            raise Deferred()
        return answer

    return steps, choose
