---
name: pr-repair-flow
description: Standard PR-repair workflow for pod `repair` agent sessions. Covers claim/diagnose/fix/verify/push lifecycle and the fix-or-abandon principle.
allowed-tools: Bash, Read, Glob, Grep, Edit, Write
---

# PR Repair Flow for Pod Repair Agents

This skill covers the workflow used by `/repair` sessions. Repair agents
work on PRs, not on feature issues. Their job is to salvage unhealthy PRs
(merge conflicts, failed CI, stuck CI) or close them cleanly when salvage
is not worth doing.

## Core Principle: Fix or Abandon

Repair sessions have exactly four terminal outcomes:

1. **Salvaged** — you pushed a green PR and called `coordination mark-pr-salvaged`.
2. **Abandoned** — you called `coordination close-pr-unsalvageable` after a
   bounded number of failed attempts. This removes `has-pr` from the linked
   issue and adds `replan`, so a fresh plan can be produced.
3. **Needs owner** — the PR is fine except for something only the owner
   can do: a file agents may not edit (such as a spec hash), or a
   decision outside the PR's scope. Call
   `coordination pr-needs-owner N "<what the owner must do, and why>"`.
   It posts the request on the PR, adds `needs-owner` (repair sessions
   skip the PR until the owner removes it) and releases `repair-claimed`.
   Use it only when no change you are allowed to make can fix the PR;
   never end a session that found nothing to fix by only releasing the
   claim, or the next dispatch picks the same PR again.
4. **Blocked** — the PR fails only because it waits for another open PR
   or issue: it is stacked on that PR's branch, or main fails until that
   PR lands. Call `coordination pr-blocked N M "<why>"` (M = the blocker).
   It comments `Blocked on #M` on the PR, records `depends-on: #M` in the
   PR body, adds `blocked` (repair sessions skip the PR) and releases
   `repair-claimed`. Pod's `check-blocked` housekeeping removes `blocked`
   once #M is merged or closed, and the PR becomes a repair candidate
   again.

**Blocked or needs owner?** Before calling `pr-needs-owner`, check whether
the failure comes from somewhere else: another open PR or main itself.
Signs: the same check fails on main, or the PR is stacked on another PR's
branch. If so, find the root PR or issue and run `pr-blocked` pointing at
it. Only the root item that actually needs the owner gets `needs-owner`:
if the root PR does not have `needs-owner` yet, put the owner request
there (`pr-needs-owner <root> "..."`), not on the dependent PR. One owner
decision means one `needs-owner` label.

**Repair sessions do not author `directive` issues.** The `directive`
label flows top-down from the project owner; it is not a place agents
escalate to. Complex conflicts become re-implementations via `replan`,
not human tickets. If verification keeps failing, abandon.

## Coordination Commands

| Command | Purpose |
|---|---|
| `coordination list-pr-repair` | Read-only list of PRs needing repair, priority-ordered (`conflict` > `failed` > `stuck`). Skips `repair-claimed`, `needs-owner` and `blocked` PRs. No label writes. |
| `coordination claim-pr-repair N` | Adds `repair-claimed` label + comment, races detected via a short re-read. Fails if already claimed, `needs-owner`, `blocked`, or another session won the race. |
| `coordination mark-pr-salvaged N` | Clears `repair-claimed`, comments salvage summary. Call after a successful push. |
| `coordination pr-needs-owner N "question"` | Comments the request on the PR, adds `needs-owner`, clears `repair-claimed`. For a PR only the owner can unblock. |
| `coordination pr-blocked N M "why"` | Comments `Blocked on #M`, records `depends-on: #M` in the PR body, adds `blocked`, clears `repair-claimed`. For a PR that only waits for PR/issue #M; refused if #M is already closed or merged. |
| `coordination close-pr-unsalvageable N "reason"` | Closes PR, adds `unsalvageable`, removes `has-pr` on linked issue, adds `replan`. |

PR repair claims live in a namespace distinct from issue claims. Pod's
housekeeping loop runs `check_dead_pr_claimed_prs` every 10 minutes to
release claims whose owning session has died.

## Step 1: Claim a PR

```
coordination list-pr-repair
```

Pick the top line (priority order is conflict > failed > stuck). Parse the
PR number out of `#<num> [<reason>] <title>` and claim it:

```
coordination claim-pr-repair <pr-number>
```

If the claim output says the PR is already `repair-claimed` or you lost
the race, move to the next candidate. If all candidates are claimed,
exit — another dispatch will handle the work later.

## Step 2: Check Out the PR Branch

```bash
gh pr checkout <pr-number>
```

Do **not** create a new branch. You are working on the existing PR's head
branch. The PR will be updated by force-push when you're done.

## Step 3: Diagnose

Look at one thing at a time, in this order:

1. `gh pr view <N> --json mergeable,statusCheckRollup,headRefName,baseRefName`
2. If `mergeable == "CONFLICTING"`: `git fetch origin && git merge origin/<base>`
   (or rebase) to surface the conflicting files.
3. If any check conclusion is `FAILURE`: `gh pr checks <N>` then read the
   failing job's log via `gh run view --log-failed`.
4. If "stuck": the CI suite has been running past the configured threshold.
   Usually this means a worker is hung or a runner was lost. Re-running
   from a fresh commit (`git commit --allow-empty -m "kick CI"`) is a
   reasonable first fix.

## Step 4: Apply the Minimal Fix

- **Merge conflicts**: resolve and commit. Prefer the cleaner of `merge` or
  `rebase` — both produce the same end state but `merge` preserves the
  original commits and is less fiddly if history is messy.
- **Failing CI**: make the smallest change that makes the test pass. Do
  **not** expand scope to refactoring or unrelated cleanup — that belongs
  in separate issues.
- **Stuck CI**: empty commit to trigger a re-run is usually enough. If it
  sticks again, that's a signal to abandon.

## Step 5: Verify

Run the project's own verification — the same build/test flow a `/feature`
session would run before opening a PR. See the project's top-level
`CLAUDE.md` for the exact commands.

**Verification is the arbiter.** Do not push until it passes locally.

## Step 6: Push or Abandon

**If verification passes:**
```bash
git push --force-with-lease
coordination mark-pr-salvaged <pr-number>
```
Auto-merge (already set by `coordination create-pr`) will squash-merge the
PR once the remote CI reports green. Exit the session.

**If the PR only waits for another PR or issue** (it is stacked on that
PR's branch, or the same check fails on main until that PR lands):
```
coordination pr-blocked <pr-number> <blocker-number> "<why>"
```

**If only the owner can unblock the PR** (the failing check needs a change
agents may not make, or a decision outside the PR's scope):
```
coordination pr-needs-owner <pr-number> "<what the owner must do, and why>"
```
First rule out the blocked case above: `needs-owner` goes only on the
root PR or issue that needs the owner, never on PRs that wait for it.

**If verification fails after at most 3 fix → verify cycles:**
```
coordination close-pr-unsalvageable <pr-number> "<reason>"
```
Valid reasons to abandon:
- verification keeps failing despite targeted fixes
- the branch is so stale that redoing the work is cheaper than conflict surgery
- the implementation direction is wrong or has been superseded by other merged work
- CI repair would require effectively reimplementing the feature from scratch

Be specific in the reason — it goes on the closing comment and on the
linked issue, and a future planner will read it when producing a replan.

## Step 7: Exit

Don't poll CI. Don't wait for auto-merge. The session ends once you've
reached one of the four terminal outcomes.

## Labels You'll See

- `repair-claimed` — set by `claim-pr-repair`, cleared by `mark-pr-salvaged`
  / `close-pr-unsalvageable`, or by the housekeeping reconciler if the
  claiming session dies.
- `needs-owner` — set by `pr-needs-owner` (or by a feature session); the
  PR waits for the owner, and `list-pr-repair` / `claim-pr-repair` skip it.
- `blocked` — set by `pr-blocked`; the PR waits for the PR or issue in
  its `depends-on: #M` line. `list-pr-repair` / `claim-pr-repair` skip it,
  and `check-blocked` removes it once every blocker is merged or closed.
- `unsalvageable` — set by `close-pr-unsalvageable` on the PR for
  observability. Not functional.

There is intentionally no `needs-repair` label. Repair candidates are
computed on demand by `list-pr-repair`; a label would drift out of sync.

## What You Will Not Do

- Open new issues (except as part of a `replan` comment if genuinely
  helpful context).
- Author a `directive` to escalate (directives are owner-issued only).
- Keep trying the same fix with minor variations past the 3-cycle budget.
- Fight healthy in-progress CI (the stuck threshold already filters for
  checks past the configured age).
- Modify the project's top-level `.claude/CLAUDE.md` or roadmap files.
