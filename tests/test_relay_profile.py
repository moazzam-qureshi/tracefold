"""Synthetic, local subscription and Claude Code wire profiles. Never runs Claude."""

import json
from unittest.mock import patch

from test_relay_teacher import AUTH_OK, OK_STREAM, TOOL, Base, assistant, init, result, stream

from tracefold.relay import teacher

ORG = "00000000-0000-4000-8000-000000000001"
TEAM = dict(
    AUTH_OK,
    subscriptionType="team",
    storedClaudeAiLogin=True,
    orgId=ORG,
    storedLoginOrganizationUuid=ORG,
    email="demo@example.invalid",
)


class Subscription(Base):
    def test_explicit_team_and_identity_recheck(self):
        seen = []

        def approve(account, org):
            seen.append((account, org))
            return True

        candidate = teacher.compile_tool(
            {"x": 1}, claude=self.fake(auth=TEAM), team_consent=approve
        )
        self.assertEqual(candidate, TOOL)
        self.assertEqual(seen, [(TEAM["email"], ORG)])
        self.assertEqual([x["stdin"] for x in self.records()], ["", "", '{"x":1}'])

    def test_team_reject_before_data(self):
        for auth in (
            TEAM,
            AUTH_OK,
            dict(TEAM, orgId=""),
            dict(TEAM, storedClaudeAiLogin=False),
            dict(TEAM, apiProvider="bedrock"),
            dict(TEAM, apiKeySource="external"),
            dict(TEAM, storedLoginOrganizationUuid="different"),
        ):
            with self.subTest(auth=auth), self.assertRaises(teacher.TeacherError):
                teacher.compile_tool(
                    {"x": 1},
                    claude=self.fake(auth=auth),
                    team_consent=lambda *_, allowed=auth is not TEAM: allowed,
                )
        self.assertFalse(any(r["stdin"] for r in self.records()))

    def test_account_changed_during_review(self):
        other = dict(TEAM, email="other@example.invalid")
        with patch.object(
            teacher,
            "_run",
            side_effect=[json.dumps(x).encode() for x in (TEAM, other)] + [OK_STREAM.encode()],
        ) as run:
            with self.assertRaises(teacher.TeacherError):
                teacher.compile_tool({"x": 1}, claude=self.fake(), team_consent=lambda *_: True)
            self.assertEqual(run.call_count, 2)


NOTICE = dict(
    type="system",
    subtype="ui_invalidate",
    event="ui.render",
    session_id="s1",
    uuid=ORG,
    written_at="2026-12-26T12:09:31.546Z",
)
BUILTIN = dict(name="cc-plugin-privacy", source="cc-plugin-privacy@builtin", path="builtin")
HEADER = init(claude_code_version="2.1.358", skills=[], plugins=[BUILTIN])


class ClientWire(Base):
    def test_release_envelope(self):
        wire = stream(NOTICE, HEADER, assistant(), result())
        self.assertEqual(teacher.compile_tool({}, claude=self.fake(wire)), TOOL)

    def test_reject_nearby_envelopes(self):
        for h in (
            dict(HEADER, claude_code_version="0.0"),
            dict(HEADER, plugins=[dict(BUILTIN, path="/usr")]),
            dict(HEADER, skills=["foo"]),
            dict(HEADER, plugins=[dict(BUILTIN, name="not-allowed")]),
        ):
            with self.assertRaises(teacher.TeacherError):
                teacher.compile_tool({}, claude=self.fake(stream(NOTICE, h, assistant(), result())))
        for prefix in (
            [NOTICE, NOTICE],
            [dict(NOTICE, session_id="s2")],
            [dict(NOTICE, content="unexpected")],
            [dict(NOTICE, event="other")],
            [dict(NOTICE, parent_tool_use_id="parent")],
        ):
            with self.assertRaises(teacher.TeacherError):
                teacher.compile_tool(
                    {}, claude=self.fake(stream(*prefix, HEADER, assistant(), result()))
                )

    def test_single_message_and_auth(self):
        for wire in (
            stream(init(), assistant(""), assistant(), result()),
            stream(init(), assistant(), result(api_error="failure")),
            stream(init(), assistant(), result(usage={"fallback_credit": "paid"})),
            stream(init(), assistant(), result(num_turns=True)),
        ):
            with self.subTest(wire=wire), self.assertRaises(teacher.TeacherError):
                teacher.compile_tool({}, claude=self.fake(wire))


class OwnerInterface(Base):
    def test_explicit_option(self):
        from tracefold.relay.__main__ import arguments

        with patch("sys.argv", ["tracefold", "compile", "a" * 64, "--subscription", "team"]):
            self.assertEqual(arguments().subscription, "team")
        with patch("sys.argv", ["tracefold", "compile", "a" * 64]):
            self.assertEqual(arguments().subscription, "personal")
