"""Conservative binding inference across multiple independent examples."""

import re
from collections import defaultdict

NAME = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]{0,62}")


def valid_text(value):
    return type(value) is str and bool(value.strip())


def encodable(value):
    if type(value) is not str:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def valid_source(value):
    """The same positive-evidence boundary for batch and online learning."""
    return valid_text(value) and encodable(value)


def _reference(rows, index, key):
    values = [steps[index]["input"][key] for _, steps in rows]
    if not all(map(valid_text, values)) or len(set(values)) < 2:
        return None
    refs = []
    if all(v in request for v, (request, _) in zip(values, rows, strict=True)):
        refs.append("input." + key)
    for i in range(index):
        for field in rows[0][1][i]["output"]:
            if NAME.fullmatch(field) and all(
                steps[i]["output"].get(field) == v
                for v, (_, steps) in zip(values, rows, strict=True)
            ):
                refs.append(f"{i}.{field}")
    return refs[0] if len(refs) == 1 else None


def mine(records, allowed):
    """Group by tool and parameter sequence. Ambiguity discards the family."""
    groups = defaultdict(list)
    seen = set()
    for item in records:  # skip an entire run on tool or span failure
        if not valid_source(item.get("id")) or item["id"] in seen:
            continue
        seen.add(item["id"])
        if (
            not isinstance(item.get("input"), str)
            or not item["input"].strip()
            or ("output" in item and not valid_text(item["output"]))
            or item.get("level") == "ERROR"
            or not isinstance(item.get("observations"), list)
            or any(
                not isinstance(s, dict) or s.get("level") == "ERROR" for s in item["observations"]
            )
        ):
            continue
        steps = [s for s in item["observations"] if s.get("type") == "TOOL"]
        if not steps or any(
            not isinstance(s.get("name"), str)
            or not NAME.fullmatch(s["name"])
            or s["name"] not in allowed
            or not isinstance(s.get("input"), dict)
            or not isinstance(s.get("output"), dict)
            or not all(NAME.fullmatch(k) for k in s["input"])
            for s in steps
        ):
            continue
        sig = tuple((s["name"], tuple(sorted(s["input"]))) for s in steps)
        groups[sig].append((item["input"], steps, item.get("output")))
    result = []
    for sig, rows in groups.items():
        if len(rows) < 2:
            continue
        samples = [(q, steps) for q, steps, _ in rows]
        calls = [
            {"tool": tool, "args": {key: _reference(samples, i, key) for key in keys}}
            for i, (tool, keys) in enumerate(sig)
        ]
        if all(ref for call in calls for ref in call["args"].values()):
            patterns = _patterns(rows, calls)
            if patterns:
                result.append(
                    {
                        "calls": calls,
                        "support": len(rows),
                        "patterns": patterns,
                        "outputs": sorted(set(patterns.values())),
                    }
                )
    return result


# First contract: exactly one caller-supplied identifier, not arbitrary prose.
IDENT = r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}"


def valid_pattern(pattern, slot):
    return (
        len(pattern) <= 256
        and pattern.count(slot) == 1
        and pattern.count("{") == 1
        and pattern.count("}") == 1
        and len(pattern.replace(slot, "").strip()) >= 4
        and re.search(r"(?<![\w-])" + re.escape(slot) + r"(?![\w-])", pattern) is not None
    )


def _patterns(rows, calls):
    slots = [
        (i, k)
        for i, call in enumerate(calls)
        for k, v in call["args"].items()
        if v.startswith("input.")
    ]
    if len(slots) != 1:
        return None
    i, key = slots[0]
    patterns = {}
    for query, steps, answer in rows:
        value = steps[i]["input"][key]
        if (
            not re.fullmatch(IDENT, value)
            or query.count(value) != 1
            or any(c in query for c in "{}")
        ):
            return None
        template = query.replace(value, "{" + key + "}")
        if not valid_pattern(template, "{" + key + "}"):
            return None
        options = [
            k
            for k, v in steps[-1]["output"].items()
            if NAME.fullmatch(k) and valid_text(v) and (answer is None or v == answer)
        ]
        if len(options) != 1 or patterns.setdefault(template, options[0]) != options[0]:
            return None
    return patterns
