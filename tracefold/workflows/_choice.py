"""An optional, host-owned fixed-output capability, never an agent-callable primitive."""

from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic

from ..typed_choice import ChoicePolicy
from ._contract import ident, require, snapshot, text
from ._store import digest

DECISION = """Optional external TypeSafe Jev semantic step. Only this four-step shape is supported:
read source, ["decide",dest,"sourceVariable.field",instructions,{label:criterion,...}],
read sink with only the non-authorizing lookup argument bound directly to dest,
return fields from the sink variable only. See choice for the permitted source, fresh
field, sink, argument and exhaustive labels. Write concise instructions and criteria
for every label including defer (unclear or unsupported); each 1-512 chars. A defer,
uncertain or invalid prediction aborts. Never use a prediction to establish access.
"""


@dataclass(frozen=True)
class JevCapability:
    """Explicit host opt-in to a retained TypeSafe Jev adapter; no built-in transport.

    allow_external(text, questions) approves this exact payload before each call.
    predict(text, questions) must verify the pinned provider/model and enforce
    timeout_s itself, raising TimeoutError on expiry. Late replies also fail here.
    Supply just the decision object: type, choice, confidence and probabilities.
    """

    policy: ChoicePolicy
    policy_revision: str
    provider_revision: str
    timeout_s: float
    min_confidence: float
    allow_external: Callable
    predict: Callable

    def contract(self, api):
        p = self.policy
        require(type(p) is ChoicePolicy and type(p.labels) is frozenset)
        require(
            text(self.policy_revision) and text(self.provider_revision) and callable(self.predict)
        )
        require(type(self.timeout_s) in (float, int) and 0 < self.timeout_s <= 120)
        require(type(self.min_confidence) in (float, int) and 0 < self.min_confidence <= 1)
        require(callable(self.allow_external))
        require(p.source in api and p.source != p.sink and api.get(p.sink) == [p.argument])
        require(ident(p.field) and 3 <= len(p.labels) <= 10 and "defer" in p.labels)
        require(all(ident(k) for k in p.labels))
        return snapshot(dict(vars(p), labels=sorted(p.labels)), public=True)

    def pin(self, api):
        return digest(
            [
                "typesafe-jev",
                self.contract(api),
                self.policy_revision,
                self.provider_revision,
                self.timeout_s,
                self.min_confidence,
            ]
        )

    def infer(self, text, questions, guard):
        guard(self.allow_external, text, questions)
        start = monotonic()
        result = self.predict(text, questions)
        require(monotonic() - start < self.timeout_s)
        result = snapshot(result, 4096)
        require(
            type(result) is dict
            and set(result) == {"type", "choice", "confidence", "probabilities"}
        )
        confidence = result["confidence"]
        require(type(confidence) in (float, int) and self.min_confidence <= confidence <= 1)
        return result
