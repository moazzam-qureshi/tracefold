"""Explicit first-party account policy; no credentials, persistence or API fallback."""

import re
from uuid import UUID


def authorize(doc, *, team):
    if (
        type(doc) is not dict
        or doc.get("loggedIn") is not True
        or doc.get("authMethod") != "claude.ai"
        or doc.get("apiProvider") != "firstParty"
        or doc.get("apiKeySource") not in (None, "none")
        or doc.get("apiKey") is not None
    ):
        return None
    plan = doc.get("subscriptionType")
    if not team:
        return (plan,) if plan in ("pro", "max") else None
    email, org = doc.get("email"), doc.get("orgId")
    if (
        plan != "team"
        or doc.get("storedClaudeAiLogin") is not True
        or type(email) is not str
        or not email.isprintable()
        or not 1 <= len(email) <= 320
        or "@" not in email
        or type(org) is not str
        or org != doc.get("storedLoginOrganizationUuid")
    ):
        return None
    try:
        if str(UUID(org)) != org or not UUID(org).int:
            return None
    except ValueError:
        return None
    return email, org


# Observed with an empty HOME and Internet sockets denied. Only these client
# metadata records belong to this version. Never accept arbitrary preambles.
V358 = "2.1.358"
BUILTINS = frozenset(
    "cc-plugin-" + n
    for n in ("agents-md", "privacy", "plugin-authoring", "flag-gate", "flag", "verbs")
)


def builtin_inventory(header):
    plugins = header.get("plugins", [])
    if plugins == []:
        return True
    if header.get("claude_code_version") != V358 or type(plugins) is not list:
        return False
    seen = set()
    for plugin in plugins:
        name = plugin.get("name") if type(plugin) is dict else None
        if type(name) is not str or name not in BUILTINS or name in seen:
            return False
        if plugin != {"name": name, "path": "builtin", "source": name + "@builtin"}:
            return False
        seen.add(name)
    return True


def start_index(events):
    first = events[0]
    if (first.get("type"), first.get("subtype")) != ("system", "ui_invalidate"):
        return 0
    if (
        len(events) < 4
        or events[1].get("claude_code_version") != V358
        or first.get("session_id") != events[1].get("session_id")
        or first.get("event") != "ui.render"
        or set(first) != {"type", "subtype", "event", "session_id", "uuid", "written_at"}
    ):
        return None
    uid = first["uuid"]
    stamp = first["written_at"]
    if (
        type(uid) is not str
        or type(stamp) is not str
        or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z", stamp
        )
    ):
        return None
    try:
        return 1 if str(UUID(uid)) == uid else None
    except ValueError:
        return None
