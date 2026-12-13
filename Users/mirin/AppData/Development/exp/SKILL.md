---
name: exp
description: Use only when the user invokes /exp. Coordinate GPT-6.3 Astra workers for implementation, exploration and deep review via Codex CLI. Run workers concurrently only with user permission.
---

# /exp

You are the **orchestrator**. You handle understanding, scoping, planning, dispatch, integration and verification. The task is the text after `/exp`. If there is none, ask for it.

## Worker: `gpt-worker`

Absolute path: `~/.gemini/config/skills/exp/gpt-worker` (beside this file).

```
gpt-worker [-x | -r] [-d RUN_DIR] WORKSPACE BRIEF_FILE
```

Runs one non-interactive Codex session in WORKSPACE with BRIEF_FILE as stdin, writes `report.md` and `log.txt` to RUN_DIR (default `~/.local/state/exp/runs/<timestamp>-<pid>`), prints the report and exits with Codex's status.

### Choose the worker by task

All workers use `gpt-6.3-astra`. Use the same routing in single and multi mode. Tell the user the role and effort before dispatch.

| Task | Command | Effort | Permissions |
| --- | --- | --- | --- |
| Implement a scoped change, run tests or apply a fix | `gpt-worker` | `low` | `workspace-only` |
| Explore an unfamiliar area, trace callers or narrow a question | `gpt-worker -x` | `medium` | `workspace-only+net` |
| Review security, performance or logic, verify findings or re-review fixes | `gpt-worker -r` | `high` | `workspace-only+net` |

The wrapper selects the model and effort. Keep the same role on retries. Split mixed jobs into separate briefs. All three roles can read files and write only inside WORKSPACE. This includes temporary files and test output. Use a directory inside WORKSPACE if a tool needs writable scratch space. Do not expand permissions on failure. The launcher stores its own report and log in RUN_DIR.

Exploration and review also have live web search and outbound network access. Keep private code and secrets out of external queries. Use these roles to gather evidence. Change project files only when the user requests changes.

### Review brief requirements

Apply these requirements to every review pass. Inspect the code or diff yourself before dispatch. Use exploration to narrow a broad request.

1. **Bounded target**: specific files, functions/entrypoints, diff range (`base..head`), or call paths. Split broad surfaces into narrow slices instead of one sweeping pass.
2. **Concrete hypotheses & invariants**: explicit questions to test—
   - *Security*: trust boundaries, attacker-controlled inputs, authn/authz or privilege invariants, injection/deserialization/TOCTOU/secret-leak vectors.
   - *Performance*: exact hot path, expected input/load scale, complexity/allocation/lock-contention/I/O-amplification bounds.
   - *Logic*: state transitions, boundary conditions, concurrency/ordering invariants, partial-failure/rollback semantics, external API contracts.
3. **Verifiable evidence bar**: require exact `path:line`, a concrete trigger path or counterexample (plus source URLs when external docs/advisories are cited). Forbid speculative "might be an issue" remarks and style nits.
4. **Fixed output contract**: severity-ordered findings (`[P0]`–`[P3] Imperative title — path:line`, trigger scenario & impact, minimal fix direction), or `No findings.`, followed by residual risks / unverified assumptions.

If key assumptions remain unclear after exploration, ask the user focused questions before dispatching the review.

## Mode

- **Single** (default): one worker at a time.
- **Multi**: when the user allows more models or agents (e.g. "可以启用更多模型", "多开几个", "multi-agent", "swarm"), either at invocation or mid-conversation.

Show the stages with `update_steps` and keep the checklist current.

## Single mode

### Exploration (`-x`)

Write a brief under `<artifact dir>/scratch/exp/` with a concrete question, starting paths and scope limits. Ask for a map of relevant files, call paths, evidence with `path:line` and unresolved questions. Run `gpt-worker -x <workspace> <brief>` via `run_command` and wait for notification. Check the evidence yourself. For an exploration-only request, report the result and stop. Otherwise use the evidence to scope the next brief.

### Implementation

1. **Set up.** Workspace = absolute `git rev-parse --show-toplevel` of the active workspace. Record pre-existing edits with `git status --short`.
2. **Understand and plan** yourself: read code, run read-only commands, follow repo rules (`AGENTS.md`, etc.). Decide files in scope, acceptance criteria, and verification commands. Ask the user only about real ambiguity.
3. **Brief.** Write to `<artifact dir>/scratch/exp/<job>.md`. Include:
   - Goal: the user's task verbatim, plus your interpretation.
   - Context: relevant files, findings, constraints, and applicable repo rules.
   - Scope: files it may edit; preserve pre-existing changes; leave commits, pushes, deploys and system switches (`nixos-rebuild switch`, `home-manager switch`, …) to the user.
   - Acceptance criteria and verification commands to run.
   - Report format: changed files, summary of changes, each command run with exit code and short output excerpt, open issues.
4. **Dispatch** with `run_command`: `gpt-worker <workspace> <brief>`, `WaitMsBeforeAsync` 10000, `NotificationTimeoutSeconds` 1800. End your turn and wait for the notification. Do not poll.
5. **Review.** Read the report, then `git status --short` and `git diff`. Compare against plan and baseline. Run verification commands yourself; a check counts as passed only when your own tool output confirms it. (If the user also asked for a security/performance/logic review of the change, run an Astra `-r` pass once the diff is well-defined.)
6. **Fix round.** If issues remain, write a follow-up brief (original brief + findings + current state) and dispatch the implementation worker again. Fix trivial few-line issues yourself. Stop and report after two failed fix rounds.
7. **Report:** changed files, verification commands with results, model and effort used, remaining issues. Leave committing to the user unless asked.

### Security / performance / logic review (`-r`)

1. **Scope and gate.** Inspect the target files/diff yourself, establish baseline context, and enforce the **review brief requirements**. Ask the user first if core assumptions or boundaries are missing.
2. **Brief.** Write to `<artifact dir>/scratch/exp/<job>.md` containing the four required gate elements (bounded target, concrete invariants/hypotheses, verifiable evidence bar, fixed `[P0]`–`[P3]` output contract) plus any external specs/docs worth checking via search/network.
3. **Dispatch** with `run_command`: `gpt-worker -r <workspace> <brief>`, `WaitMsBeforeAsync` 10000, `NotificationTimeoutSeconds` 1800. Wait for the notification without polling.
4. **Verify findings.** Read `report.md` and check every cited `path:line` and call path against the actual codebase yourself (and run a reproducer or benchmark/test command when safe and confined to the workspace). Drop or downgrade any claim that does not hold up in the code.
5. **Report:** verified findings ordered by severity, dismissed/unverified claims (if any), model and effort used, and residual risks. Do not edit files unless the user asks to proceed with fixes (use the implementation worker for fixes and `-r` for any follow-up review).

## Multi mode (swarm)

1. **Plan and split.** Cut work into slices with disjoint file ownership (for implementation) or narrow, disjoint audit targets/axes (for review). Name slices and workers by job (`api`, `ui`, `tests`, `security-audit`, `perf-audit`, `logic-audit`).
2. **Assign workers.** Use the task table for every slice. Apply the review brief requirements to each audit slice and to any integrated diff review.
3. **Isolation.** Implementation slices with disjoint files may share the main checkout; otherwise give each implementation slice its own worktree (`git worktree add -b exp/<slice> ~/.local/state/exp/worktrees/<repo>-<slice> HEAD`) and pass that path as WORKSPACE. Give exploration and review workers separate scratch paths. Wait for edits to finish before reviewing the same files.
4. **Launch** background `run_command` calls in a single tool block, each with its own `-d <run dir>`, one per slice. Keep at most 4 concurrent Codex workers unless the user says otherwise. Wait for notifications.
5. **Integrate and verify.** Review and land worktree slices (`git -C <wt> add -A && git -C <wt> diff --cached --binary HEAD | git apply --3way`, then remove the worktree and temp branch). Verify review findings against the real code, dispatch implementation fixes if needed, and run full verification in the main checkout yourself.
6. **Report** per slice (role, model, mode, effort, result), overall verification, and remaining issues.

## Failures

- Codex quota or auth errors (usage limit, 401, login): stop dispatching and tell the user. Offer to wait, or to have Antigravity models carry out the task instead. Do not quietly take over worker tasks yourself.
- Worker exits nonzero or writes no report: read `log.txt`, report the failed stage and observed error, then retry or re-plan.
