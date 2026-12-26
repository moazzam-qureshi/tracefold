"""Experimental two-input shadow compiler. No serving or registry integration.

Use a trusted, complete batch from one immutable host contract and permission
scope. Only use isolated, independently permission-checked, pure reads. A
projection is research data, never an authorized answer or a fallback.
"""

import re
from collections import Counter
from dataclasses import dataclass, replace
from itertools import combinations

from .adapter import _flat, _named_strings, _sync
from .mine import IDENT, NAME, encodable, valid_source

_TOKEN = rf"(?<![\w-])({IDENT})(?![\w-])"
_SLOTS = ("input.s0", "input.s1")
_LIMIT = 8


@dataclass(frozen=True)
class Call:
    tool: str
    args: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Plan:
    template: str
    calls: tuple[Call, ...]
    field: str
    sources: tuple[str, ...]
    description: str | None = None


def _supported(q):
    return valid_source(q) and len(q) <= 320 and not set("{}").intersection(q)


def _unique(q, pair):
    tokens = [x[1] for x in re.finditer(_TOKEN, q)]
    return all(tokens.count(v) == 1 for v in pair)


def _eligible(row, allowed):
    steps = row.get("observations")
    return (
        valid_source(row.get("id"))
        and valid_source(row.get("output"))
        and row.get("level") != "ERROR"
        and row.get("completed", True) is True
        and row.get("failed", False) is False
        and not row.get("rejected")
        and type(steps) is list
        and 1 <= len(steps) <= 12
        and all(
            type(s) is dict
            and s.get("level") != "ERROR"
            and s.get("type") == "TOOL"
            and valid_source(s.get("name"))
            and NAME.fullmatch(s["name"])
            and s["name"] in allowed
            and type(s.get("input")) is dict
            and _named_strings(s["input"])
            and all(map(valid_source, s["input"].values()))
            and _flat(s.get("output"))
            and all(encodable(v) for v in s["output"].values() if type(v) is str)
            for s in steps
        )
    )


def _templates(row):
    # Hypothesize spans, not origins: equality to an earlier read must not
    # silently delete a caller. Slots are ordered by text, not argument name.
    q = row["input"]
    values = {v for s in row["observations"] for v in s["input"].values()}
    tokens = [m for m in re.finditer(_TOKEN, q) if m[1] in values]
    for a, b in combinations(tokens, 2):
        prefix, middle, suffix = q[: a.start()], q[a.end() : b.start()], q[b.end() :]
        if len((prefix + middle + suffix).strip()) >= 4:
            yield prefix + "{s0}" + middle + "{s1}" + suffix


def _pattern(template):
    prefix, middle, suffix = re.split(r"\{s[01]\}", template)
    return re.compile(_TOKEN.join(map(re.escape, (prefix, middle, suffix))))


def _signature(steps):
    return tuple((s["name"], tuple(sorted(s["input"]))) for s in steps)


def _infer(template, rows, slots):
    traces = [r["observations"] for r in rows]
    signature = _signature(traces[0])
    if any(_signature(t) != signature for t in traces):
        return None
    fields = []
    for row, trace in zip(rows, traces, strict=True):
        matches = [k for k, v in trace[-1]["output"].items() if v == row["output"]]
        if len(matches) != 1:
            return None
        fields.append(matches[0])
    if len(set(fields)) != 1:
        return None

    # Each source is a column over the entire family, including colliding
    # examples. Never choose between two indistinguishable producers.
    columns = {ref: [pair[j] for pair in slots] for j, ref in enumerate(_SLOTS)}
    used = set()
    calls = []
    for i, (tool, keys) in enumerate(signature):
        args = []
        for key in keys:
            values = [t[i]["input"][key] for t in traces]
            refs = [ref for ref, column in columns.items() if column == values]
            if len(set(values)) < 2 or len(refs) != 1:
                return None
            args.append((key, refs[0]))
            used.add(refs[0])
        calls.append(Call(tool, tuple(args)))
        for key in traces[0][i]["output"]:
            columns[f"{i}.{key}"] = [t[i]["output"].get(key) for t in traces]
    if not used.issuperset(_SLOTS):
        return None
    return Plan(template, tuple(calls), fields[0], tuple(sorted(r["id"] for r in rows)))


def compile_shadow(records, allowed):
    """Infer frozen plans from normalized traces; no routes supplied by host."""
    records = list(records)
    ids = Counter(r["id"] for r in records if valid_source(r.get("id")))
    eligible = []
    counts = Counter()
    for row in records:
        q = row.get("input")
        ok = _supported(q) and _eligible(row, allowed) and ids[row["id"]] == 1
        eligible.append(ok)
        if ok:
            counts.update(_templates(row))
    plans = []
    for template, count in sorted(counts.items()):
        if count < 2:
            continue
        rx = _pattern(template)
        rows, slots = [], []
        # Include incompatible or failed observations of the same wording.
        for row, ok in zip(records, eligible, strict=True):
            q = row.get("input")
            if type(q) is not str or not (m := rx.fullmatch(q)):
                continue
            if not ok or not _unique(q, m.groups()):
                break
            rows.append(row)
            slots.append(m.groups())
        else:
            if plan := _infer(template, rows, slots):
                plans.append(plan)
    return tuple(plans)


def describe(plans, teacher):
    """Optional one-shot descriptions only. On failure retain the exact arm."""
    if not _sync(teacher) or len(plans) > _LIMIT:
        return plans
    taught = []
    for plan in plans:
        draft = {
            "template": plan.template,
            "calls": [{"tool": c.tool, "args": dict(c.args)} for c in plan.calls],
            "field": plan.field,
        }
        try:
            proposal = teacher(draft)
        except Exception:  # noqa: BLE001 - no retries or partial menu
            return plans
        if type(proposal) is not dict or set(proposal) != {"description"}:
            return plans
        text = proposal["description"]
        if not valid_source(text) or len(text) > 500:
            return plans
        taught.append(replace(plan, description=text.strip()))
    return tuple(taught)


@dataclass(frozen=True)
class Trial:
    reason: str
    plan: Plan | None = None
    bindings: tuple[str, ...] = ()
    steps: tuple[dict, ...] = ()
    projection: str | None = None
    choice: str | None = None


def _read(plan, pair, tools):
    if not all(_sync(tools.get(c.tool)) for c in plan.calls):
        return Trial("unbound", plan, pair)
    values = dict(zip(_SLOTS, pair, strict=True))
    steps = []
    try:
        for i, call in enumerate(plan.calls):
            args = {k: values[ref] for k, ref in call.args}
            if not all(map(valid_source, args.values())):
                raise ValueError("bad link")
            steps.append({"name": call.tool, "input": args})
            row = tools[call.tool](**args)
            if not _flat(row):
                raise ValueError("unsupported read")
            steps[-1]["output"] = row.copy()
            values.update({f"{i}.{k}": v for k, v in row.items()})
        result = steps[-1]["output"][plan.field]
        if not valid_source(result):
            raise ValueError("unsupported projection")
    except Exception:  # noqa: BLE001 - record attempted reads, never substitute historical data
        return Trial("read_failed", plan, pair, tuple(steps))
    return Trial("exact", plan, pair, tuple(steps), result)


def _nominate(plans, query, tools, decide):
    if not _sync(decide) or len(plans) > _LIMIT or not all(p.description for p in plans):
        return Trial("uncovered")
    # Keep only the learned literal between slots. Look ahead so overlapping
    # pairs (A/B/C) cannot pass as a single binding. The selector extracts nothing.
    candidates = {}
    pairs = set()
    for i, plan in enumerate(plans):
        middle = re.split(r"\{s[01]\}", plan.template)[1]
        rx = _TOKEN + re.escape(middle) + _TOKEN
        for m in re.finditer(rf"(?={rx})", query):
            pairs.add(m.groups())
            candidates[f"plan{i}"] = plan
    if not pairs:
        return Trial("uncovered")
    if len(pairs) != 1:
        return Trial("ambiguous")
    pair = pairs.pop()
    if not _unique(query, pair):
        return Trial("ambiguous")
    options = {k: f"{p.template} | {p.description}" for k, p in candidates.items()}
    options["NONE"] = "Different intent, extra request, uncertain roles or not fully covered."
    try:
        label = decide(query, options)
    except Exception:  # noqa: BLE001 - a failed selector cannot nominate
        return Trial("selector_error")
    if type(label) is not str or label not in {*candidates, "NONE"}:
        return Trial("selector_error")
    if label == "NONE":
        return Trial("none", choice=label)
    trial = _read(candidates[label], pair, tools)
    return replace(trial, choice=label, reason="semantic" if trial.projection else trial.reason)


def project(plans, query, read_tools, *, decide=None):
    """Return diagnostics only. The caller must independently run the original."""
    if not _supported(query):
        return Trial("unsupported")
    matches = [(p, m.groups()) for p in plans if (m := _pattern(p.template).fullmatch(query))]
    if not matches:
        return _nominate(plans, query, read_tools, decide)
    if len(matches) != 1 or not _unique(query, matches[0][1]):
        return Trial("ambiguous")
    plan, pair = matches[0]
    return _read(plan, pair, read_tools)
