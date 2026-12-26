"""LLM-assisted specialization. Never load generated code."""

from copy import deepcopy

from .mine import valid_pattern


def optimize(draft, propose):
    """Produce a review candidate; teacher may not change tools or introduce new data reads."""
    candidate = deepcopy(draft)
    answer = propose(deepcopy(draft))
    if not isinstance(answer, dict) or set(answer) != {"description", "aliases"}:
        raise ValueError("unexpected proposal")
    desc, aliases = answer["description"], answer["aliases"]
    if not isinstance(desc, str) or not 1 <= len(desc.strip()) <= 500:
        raise ValueError("invalid scope")
    if not isinstance(aliases, dict) or len(aliases) > 12:
        raise ValueError("invalid aliases")
    (key,) = [
        ref.split(".")[1]
        for call in draft["calls"]
        for ref in call["args"].values()
        if ref.startswith("input.")
    ]
    slot = "{" + key + "}"
    for query, field in aliases.items():
        if (
            not isinstance(query, str)
            or not valid_pattern(query, slot)
            or field not in draft["outputs"]
            or candidate["patterns"].setdefault(query, field) != field
        ):
            raise ValueError("invalid field or alias")
    candidate["description"] = desc.strip()
    return candidate
