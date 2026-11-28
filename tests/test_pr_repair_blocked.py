"""A PR that only waits for another PR or issue is `blocked`, not `needs-owner`.

Incident: PR #72 needed the owner to update a hash file agents may not
edit. Five other PRs failed only because they were stacked on #72 or
because main failed until #72 merged, and repair sessions put
`needs-owner` on all six: six owner requests for one decision.
`coordination pr-blocked N M "why"` parks a dependent PR behind its
blocker (`depends-on: #M` in the PR body + `blocked`), list/claim skip it,
and `check-blocked` unblocks it once the blocker is merged or closed.
"""
from __future__ import annotations

import json
import unittest

from pod import cli, coordination

from test_coordination import _gh_result
from test_pr_repair_needs_owner import _pr, _run


def _gh_argvs(client):
    return [c["argv"] for c in client.calls if c["method"] == "GH"]


class PrBlockedTests(unittest.TestCase):
    def _handler(self, blocker_state="OPEN", body="Implements #10."):
        def handler(*argv):
            if argv[:3] == ("issue", "view", "72"):
                return _gh_result(stdout=blocker_state)
            if argv[:2] == ("pr", "view"):
                return _gh_result(stdout=body)
            return _gh_result()
        return handler

    def test_records_dep_comments_labels_and_releases(self):
        rc, out, client = _run(coordination.cmd_pr_blocked,
                               ["75", "72", "Stacked on #72's branch"],
                               self._handler())
        self.assertEqual(rc, 0)
        argvs = _gh_argvs(client)
        body_edit = next(a for a in argvs
                         if a[:2] == ("pr", "edit") and "--body" in a)
        self.assertEqual(body_edit[2], "75")
        new_body = body_edit[body_edit.index("--body") + 1]
        self.assertTrue(new_body.startswith("Implements #10."))
        self.assertIn("depends-on: #72", new_body)
        comment = next(a for a in argvs if a[:2] == ("issue", "comment"))
        self.assertEqual(comment[2], "75")
        text = comment[comment.index("--body") + 1]
        self.assertIn("Blocked on #72", text)
        self.assertIn("Stacked on #72's branch", text)
        self.assertIn("sess-A", text)
        self.assertIn(("pr", "edit", "75", "--repo", "owner/repo",
                       "--add-label", "blocked"), argvs)
        self.assertIn(("pr", "edit", "75", "--repo", "owner/repo",
                       "--remove-label", "repair-claimed"), argvs)
        self.assertFalse(any("needs-owner" in a for a in argvs))

    def test_existing_dep_not_duplicated(self):
        rc, _, client = _run(coordination.cmd_pr_blocked,
                             ["75", "#72", "why"],
                             self._handler(body="x\n\ndepends-on: #72"))
        self.assertEqual(rc, 0)
        argvs = _gh_argvs(client)
        self.assertFalse(any(a[:2] == ("pr", "edit") and "--body" in a
                             for a in argvs))
        self.assertIn(("pr", "edit", "75", "--repo", "owner/repo",
                       "--add-label", "blocked"), argvs)

    def test_refuses_closed_or_merged_blocker(self):
        for state in ("MERGED", "CLOSED"):
            rc, out, client = _run(coordination.cmd_pr_blocked,
                                   ["75", "72", "why"],
                                   self._handler(blocker_state=state))
            self.assertEqual(rc, 1)
            self.assertIn(state, out)
            argvs = _gh_argvs(client)
            self.assertFalse(any(a[:2] in (("pr", "edit"),
                                           ("issue", "comment"))
                                 for a in argvs))

    def test_registered(self):
        self.assertIs(coordination._COMMANDS["pr-blocked"],
                      coordination.cmd_pr_blocked)
        self.assertIn("pr-blocked", coordination._USAGE)


class ListAndClaimSkipBlockedTests(unittest.TestCase):
    def test_list_skips_blocked(self):
        prs = [_pr(1), _pr(2, "blocked"),
               _pr(3, "blocked", mergeable="CONFLICTING"),
               _pr(4, mergeable="CONFLICTING")]

        def handler(*argv):
            if argv[:2] == ("pr", "list"):
                return _gh_result(stdout=json.dumps(prs))
            return _gh_result()

        rc, out, _ = _run(coordination.cmd_list_pr_repair, [], handler)
        self.assertEqual(rc, 0)
        listed = [ln.split()[0] for ln in out.splitlines() if ln.strip()]
        self.assertEqual(listed, ["#4", "#1"])

    def test_claim_refuses_blocked(self):
        def handler(*argv):
            if argv[:2] == ("pr", "view"):
                return _gh_result(stdout="enhancement,blocked")
            return _gh_result()

        rc, out, client = _run(coordination.cmd_claim_pr_repair, ["75"],
                               handler)
        self.assertEqual(rc, 1)
        self.assertIn("blocked", out)
        self.assertFalse(any("--add-label" in a for a in _gh_argvs(client)))


class CheckBlockedPrTests(unittest.TestCase):
    def _handler(self, states, body="depends-on: #72"):
        def handler(*argv):
            if argv[:2] == ("issue", "list"):
                return _gh_result(stdout="[]")
            if argv[:2] == ("pr", "list"):
                return _gh_result(stdout=json.dumps(
                    [{"number": 75, "body": body}]))
            if argv[:2] == ("issue", "view") and "state" in argv:
                return _gh_result(stdout=states[argv[2]])
            return _gh_result()
        return handler

    def test_unblocks_when_blocker_merged(self):
        rc, out, client = _run(coordination.cmd_check_blocked, [],
                               self._handler({"72": "MERGED"}))
        self.assertEqual(rc, 0)
        self.assertIn("Unblocked PR #75", out)
        argvs = _gh_argvs(client)
        self.assertIn(("pr", "edit", "75", "--repo", "owner/repo",
                       "--remove-label", "blocked"), argvs)
        comment = next(a for a in argvs if a[:2] == ("issue", "comment"))
        self.assertEqual(comment[2], "75")
        text = comment[comment.index("--body") + 1]
        self.assertIn("#72", text)
        self.assertIn("Merge main", text)

    def test_unblocks_when_blocker_closed(self):
        rc, out, _ = _run(coordination.cmd_check_blocked, [],
                          self._handler({"72": "CLOSED"}))
        self.assertIn("Unblocked PR #75", out)

    def test_keeps_blocked_while_blocker_open(self):
        for states in ({"72": "OPEN"}, {"72": "MERGED", "73": "OPEN"}):
            body = "\n".join(f"depends-on: #{n}" for n in states)
            rc, out, client = _run(coordination.cmd_check_blocked, [],
                                   self._handler(states, body))
            self.assertEqual(rc, 0)
            argvs = _gh_argvs(client)
            self.assertFalse(any(a[:2] in (("pr", "edit"),
                                           ("issue", "comment"))
                                 for a in argvs))

    def test_keeps_blocked_when_blocker_state_unknown(self):
        def handler(*argv):
            if argv[:2] == ("pr", "list"):
                return _gh_result(stdout=json.dumps(
                    [{"number": 75, "body": "depends-on: #72"}]))
            if argv[:2] == ("issue", "view"):
                return _gh_result(returncode=1)
            return _gh_result(stdout="[]")

        _, _, client = _run(coordination.cmd_check_blocked, [], handler)
        self.assertFalse(any(a[:2] == ("pr", "edit")
                             for a in _gh_argvs(client)))

    def test_orphan_blocked_pr_cleared(self):
        rc, out, client = _run(coordination.cmd_check_blocked, [],
                               self._handler({}, body="no marker"))
        self.assertEqual(rc, 0)
        argvs = _gh_argvs(client)
        self.assertTrue(any(a[:2] == ("pr", "edit") and "--remove-label" in a
                            and "blocked" in a for a in argvs))
        self.assertIn("Cleared orphan blocked on PR", out)


class ParserReleaseTests(unittest.TestCase):
    """`pr-blocked` releases the repair claim, so the session parsers
    clear `repair_pr` as for pr-needs-owner."""

    def _state(self):
        s = cli.AgentState()
        s.worker_type = "repair"
        s.repair_pr = 75
        return s

    def test_codex(self):
        s = self._state()
        cli._parse_codex_jsonl_line(json.dumps({
            "type": "item.completed",
            "item": {"type": "command_execution",
                     "command": 'coordination pr-blocked 75 72 "why"',
                     "aggregated_output": ""}}).encode(), s)
        self.assertEqual(s.repair_pr, 0)

    def test_claude(self):
        s = self._state()
        cli._parse_claude_jsonl_line(json.dumps({
            "type": "assistant",
            "message": {"usage": {}, "content": [
                {"type": "tool_use", "name": "Bash",
                 "input": {"command": 'coordination pr-blocked 75 72 "why"'}}]},
        }).encode(), s)
        self.assertEqual(s.repair_pr, 0)


if __name__ == "__main__":
    unittest.main()
