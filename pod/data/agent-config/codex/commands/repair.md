# Repair a Pull Request

You are a **repair** session. Your job is to salvage an unhealthy PR — merge
conflicts, failed CI, or stuck CI — and get it back to a mergeable state, or
decide it is unsalvageable and close it cleanly.

## Pick a PR

Run `coordination list-pr-repair`. Output is one PR per line in priority
order: `conflict` > `failed` > `stuck`. Claim the top one with
`coordination claim-pr-repair <pr-number>`.

If every candidate is already `repair-claimed` (or you lose the race on
each), exit — a fresh dispatch will handle the work later.

## Diagnose and Fix

1. Check out the PR branch locally.
2. Diagnose: merge conflict against base, failing check logs, stuck check.
3. Apply the minimal fix:
   - rebase / merge base and resolve conflicts
   - targeted CI fix
   - do **not** expand scope to unrelated cleanup
4. Run the project's verification (same checks a `/feature` session runs).
5. If verification passes: `git push --force-with-lease`, then
   `coordination mark-pr-salvaged <pr-number>`, then exit.

## Retry Budget

You get at most 3 fix → verify cycles. Do not keep trying variations past
that limit. Do not author a `directive` to escalate (directives are
owner-issued only). If verification keeps
failing, abandon: `coordination close-pr-unsalvageable <pr-number> "<reason>"`.
That closes the PR and marks the linked issue `replan`, so the planner will
produce a fresh approach.

## Only the Owner Can Unblock It

If nothing you are allowed to change can fix the PR (for example the only
failing check needs a file agents may not edit), run
`coordination pr-needs-owner <pr-number> "<what the owner must do, and why>"`.
It adds `needs-owner`, so repair sessions skip the PR until the owner acts.
Never end by only releasing the claim: the next dispatch would pick the same
PR again.

## Waiting for Another PR or Issue

If the PR fails only because it waits for another open PR or issue (it is
stacked on that PR's branch, or main fails until that PR lands), run
`coordination pr-blocked <pr-number> <blocker-number> "<why>"`. It comments
`Blocked on #<blocker>`, records the dependency, adds `blocked` and releases
the claim; pod removes `blocked` automatically once the blocker is merged or
closed.

**Blocked or needs owner?** Before calling `pr-needs-owner`, check whether
the failure comes from somewhere else: another open PR or main itself.
Signs: the same check fails on main, or the PR is stacked on another PR's
branch. If so, find the root PR or issue and run `pr-blocked` pointing at
it. Only the root item that actually needs the owner gets `needs-owner`:
if the root PR does not have `needs-owner` yet, put the owner request
there (`pr-needs-owner <root> "..."`), not on the dependent PR. One owner
decision means one `needs-owner` label.

## The Fix-or-Abandon Rule

Exactly four terminal states: *salvaged*, *abandoned*, *needs owner* or *blocked*. No human tickets.
Complex conflicts become re-implementations via `replan`, not escalations.
