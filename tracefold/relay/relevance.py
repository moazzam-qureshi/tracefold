"""One opt-in menu for one task. Ranking never creates a grant."""

import getpass
import http.client
import json
import re
import sys
import warnings

from ..workflows._contract import require, snapshot, text
from ..workflows._store import digest
from .composition import children
from .config import parse
from .engine import Session, declaration


def selection(project, names):
    project.check()
    return json.dumps({"scope": digest(project.grant), "names": names})


class Filtered(Session):
    """Keep the source inventory intact for saved programs and explicit discovery."""

    def __init__(self, p, read, menu):
        super().__init__(p, read)
        spec = parse(menu)
        names = spec["names"]
        require(spec["scope"] == digest(p.grant))
        require(type(names) is list and 0 < len(names) <= 7 and len(set(names)) == len(names))
        self.hidden = set(self.tools) - set(names)
        self.mounted = {}
        for name in names:
            if name not in self.tools:
                entry = self.index.get(name)
                children(self.index, entry)
                require(self._plan(entry).tool["name"] == name)
                self.mounted[name] = entry
        self.expanded = False

    def menu(self):
        visible = []
        for item in super().menu():
            if item["name"] == "search_tools":
                item = dict(
                    item,
                    description="Find saved tools and reveal hidden source reads. "
                    "Use call_saved for either kind of result. No business reads.",
                )
            if item["name"] not in self.hidden:
                visible.append(item)
        return visible

    def call(self, name, args):
        try:
            return self._dispatch(name, args)
        except Exception:
            self.clean = False
            raise

    def _dispatch(self, name, args):
        if name == "search_tools":
            self.expanded = False
            result = super().call(name, args)
            result["tools"].extend(t for t in super().menu() if t["name"] in self.hidden)
            self.expanded = True
            return result
        if name == "finish":
            self.expanded = False
        if name == "call_saved" and type(args) is dict and args.get("name") in self.hidden:
            require(self.expanded and set(snapshot(args, public=True)) == {"name", "arguments"})
            return super().call(args["name"], args["arguments"])
        require(name not in self.hidden)
        return super().call(name, args)


def shortlist(p, prompt):
    """Use the project's local search mode, then fill open slots with recent tools."""
    session = Session(p, None)
    sources = [t for t in session.menu() if t["name"] in session.tools]
    saved = {**session._search(prompt), **session.mounted}
    candidates = [declaration(entry) for entry in list(saved.values())[:3]]
    if len(sources) + len(candidates) > 7:
        terms = set(re.findall(r"\w+", prompt.lower()))

        def overlap(t):
            doc = t["name"].replace("_", " ") + " " + t["description"]
            return len(terms.intersection(re.findall(r"\w+", doc.lower())))

        sources.sort(key=overlap, reverse=True)
    return sources[: 7 - len(candidates)] + candidates


def payload(prompt, tools):
    questions = {}
    for t in tools:
        card = dict(
            name=t["name"],
            description=t["description"],
            required=t["inputSchema"].get("required", []),
        )
        questions[t["name"]] = {
            "type": "noul",
            "instructions": "Can this tool, with inputs supplied in the request, directly answer "
            "a requested part without going beyond its scope? Tool: " + json.dumps(card),
            "criteria": {
                "true": "Available inputs match the required types and the output directly "
                "satisfies a requested goal.",
                "false": "Only a related topic, wrong starting identifier, an unrequested deeper "
                "lookup, or an intermediate result alone.",
            },
        }
    return dict(state={"request": prompt}, questions=questions, model="jev-latest")


def request_scores(body, check):
    """One direct request; no redirects, retries, model fallback or key persistence."""
    require(sys.stdin.isatty() and sys.stdout.isatty())
    print(json.dumps(body, indent=2, ensure_ascii=True))
    if input("Send exactly this to TypeSafe Jev once? May incur charges. Type yes: ") != "yes":
        raise PermissionError("declined")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("TypeSafe API key (hidden, not saved): ")
    require(text(key) and key.isascii() and key.isprintable())
    conn = http.client.HTTPSConnection("api.typesafe.ai", timeout=6)
    try:
        check()
        conn.request(
            "POST",
            "/v1/systemone",
            json.dumps(body).encode(),
            {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + key,
            },
        )
        res = conn.getresponse()
        require(res.status == 200)
        raw = res.read(65537)
        require(len(raw) <= 65536)
        return parse(raw)
    finally:
        conn.close()


def pick(names, result):
    require(result["model"] == "jev-1.14.0")
    answers = result["answers"]
    require(type(answers) is dict and answers.keys() == names)
    kept = []
    for name in names:
        score = answers[name]["noul"]
        require(answers[name]["type"] == "noul" and type(score) in (float, int) and 0 <= score <= 1)
        if score >= 0.70:
            kept.append(name)
    return kept


def configure(p, prompt):
    p.check()
    if text(prompt, 2048):
        body = payload(prompt, shortlist(p, prompt))
        if body["questions"] and len(json.dumps(body)) <= 16384:
            try:
                result = request_scores(body, p.check)
                names = pick(body["questions"].keys(), result)
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                RecursionError,
                http.client.HTTPException,
            ):
                names = []
            p.check()
            if names:
                return ["--menu", selection(p, names)]
    print("No Jev selection. Using the standard tool list.", file=sys.stderr)
    return []
