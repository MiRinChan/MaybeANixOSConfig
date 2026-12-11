---
name: exp
description: Orchestrated execution and deep audit. This conversation is the orchestrator that plans, dispatches, reviews and verifies; GPT Sol models implement changes via Codex CLI, and GPT Astra models run read-only (with search and network) for well-defined security, performance and logic reviews. Switches to a swarm-style multi-agent mode when the user allows more models. Use only when the user invokes /exp.
---

# /exp

You are the **orchestrator**. You handle understanding, scoping, planning, dispatch, integration and verification. The task is the text after `/exp`. If there is none, ask for it.

## Worker: `gpt-worker`

Absolute path: `~/.gemini/config/skills/exp/gpt-worker` (beside this file).

```
gpt-worker [-r] [-m MODEL] [-e EFFORT] [-d RUN_DIR] WORKSPACE BRIEF_FILE
```

Runs one non-interactive Codex session in WORKSPACE with BRIEF_FILE as stdin, writes `report.md` and `log.txt` to RUN_DIR (default `~/.local/state/exp/runs/<timestamp>-<pid>`), prints the report and exits with Codex's status.

### Models & sandbox modes

- **Implementation (default, `workspace-write`)**: `gpt-6.2-sol` (fallback: `gpt-6.1-sol`, then `gpt-6-sol`). Used for all code edits and test runs.
- **Deep review (`-r`, `read-only+net`)**: `gpt-6.2-astra` (fallback: `gpt-6-astra`), allowed **only** when the user asks to review/audit **security, performance, or code logic errors** (either as a standalone audit task or as a review pass on changes).
  - `gpt-worker` enforces `-r` for all Astra models (calling Astra without `-r` exits with code `2`).
  - `-r` locks the filesystem to read-only via Codex's `:read-only` permission profile while enabling live `web_search` and outbound network access—so Codex can run `rg`/`git`/analysis commands, search the web, and fetch upstream docs, RFCs, CVEs, or library specs, without modifying any file.

### Astra Well-Defined Problem Gate (mandatory)

Never send an open-ended or unscoped prompt (e.g. "audit this repo for security, performance, and logic bugs") to Astra—unbounded queries burn tokens without actionable return. Before dispatching Astra, **inspect the code/diff yourself** and verify the brief satisfies all four criteria:

1. **Bounded target**: specific files, functions/entrypoints, diff range (`base..head`), or call paths. Split broad surfaces into narrow slices instead of one sweeping pass.
2. **Concrete hypotheses & invariants**: explicit questions to test—
   - *Security*: trust boundaries, attacker-controlled inputs, authn/authz or privilege invariants, injection/deserialization/TOCTOU/secret-leak vectors.
   - *Performance*: exact hot path, expected input/load scale, complexity/allocation/lock-contention/I/O-amplification bounds.
   - *Logic*: state transitions, boundary conditions, concurrency/ordering invariants, partial-failure/rollback semantics, external API contracts.
3. **Verifiable evidence bar**: require exact `path:line`, a concrete trigger path or counterexample (plus source URLs when external docs/advisories are cited). Forbid speculative "might be an issue" remarks and style nits.
4. **Fixed output contract**: severity-ordered findings (`[P0]`–`[P3] Imperative title — path:line`, trigger scenario & impact, minimal fix direction), or `No findings.`, followed by residual risks / unverified assumptions.

If the target scope, threat model, workload scale, or expected invariant is still ambiguous after your own reading, **ask the user focused questions first** (or narrow the target with Sol/yourself) before spending Astra tokens.

### Effort

Choose per task or per slice, and tell the user which model and effort you picked:

| Effort | Use for |
| --- | --- |
| `low` | Single-file mechanical edits, renames, config tweaks |
| `medium` | Ordinary bug fixes/features touching a few files; focused Astra review on a small diff (default) |
| `high` | Multi-file features, refactors, tricky tests; standard Astra security/performance/logic audit |
| `xhigh` | Hard debugging, concurrency, cryptographic/authz invariants, or subtle architectural logic |
| `max` / `ultra` | Only when the user explicitly asks, or a retry after `xhigh` failed on reasoning |

On a retry caused by reasoning (not environment or vague framing), raise effort one step. For Astra, fix vague framing instead of blindly raising effort.

## Mode

- **Single** (default): one worker at a time.
- **Multi**: when the user allows more models or agents (e.g. "可以启用更多模型", "多开几个", "multi-agent", "swarm"), either at invocation or mid-conversation.

Show the stages with `update_steps` and keep the checklist current.

## Single mode

### A. Implementation task (Sol)

1. **Set up.** Workspace = absolute `git rev-parse --show-toplevel` of the active workspace. Record pre-existing edits with `git status --short`.
2. **Understand and plan** yourself: read code, run read-only commands, follow repo rules (`AGENTS.md`, etc.). Decide files in scope, acceptance criteria, verification commands and effort. Ask the user only about real ambiguity.
3. **Brief.** Write to `<artifact dir>/scratch/exp/<job>.md`. Include:
   - Goal: the user's task verbatim, plus your interpretation.
   - Context: relevant files, findings, constraints, and applicable repo rules.
   - Scope: files it may edit; preserve pre-existing changes; leave commits, pushes, deploys and system switches (`nixos-rebuild switch`, `home-manager switch`, …) to the user.
   - Acceptance criteria and verification commands to run.
   - Report format: changed files, summary of changes, each command run with exit code and short output excerpt, open issues.
4. **Dispatch** with `run_command`: `gpt-worker -e <effort> <workspace> <brief>`, `WaitMsBeforeAsync` 10000, `NotificationTimeoutSeconds` 1800. End your turn and wait for the notification. Do not poll.
5. **Review.** Read the report, then `git status --short` and `git diff`. Compare against plan and baseline. Run verification commands yourself; a check counts as passed only when your own tool output confirms it. (If the user also asked for a security/performance/logic review of the change, run an Astra `-r` pass once the diff is well-defined.)
6. **Fix round.** If issues remain, write a follow-up brief (original brief + findings + current state) and dispatch Sol again. Fix trivial few-line issues yourself. Stop and report after two failed fix rounds.
7. **Report:** changed files, verification commands with results, model and effort used, remaining issues. Leave committing to the user unless asked.

### B. Security / performance / logic review task (Astra `-r`)

1. **Scope and gate.** Inspect the target files/diff yourself, establish baseline context, and enforce the **Astra Well-Defined Problem Gate**. Ask the user first if core assumptions or boundaries are missing.
2. **Brief.** Write to `<artifact dir>/scratch/exp/<job>.md` containing the four required gate elements (bounded target, concrete invariants/hypotheses, verifiable evidence bar, fixed `[P0]`–`[P3]` output contract) plus any external specs/docs worth checking via search/network.
3. **Dispatch** with `run_command`: `gpt-worker -r -m gpt-6.2-astra -e <effort> <workspace> <brief>`, `WaitMsBeforeAsync` 10000, `NotificationTimeoutSeconds` 1800. Wait for the notification without polling.
4. **Verify findings.** Read `report.md` and check every cited `path:line` and call path against the actual codebase yourself (and run a reproducer or benchmark/test command when safe and read-only). Drop or downgrade any claim that does not hold up in the code.
5. **Report:** verified findings ordered by severity, dismissed/unverified claims (if any), model and effort used, and residual risks. Do not edit files unless the user asks to proceed with fixes (which then run via Sol).

## Multi mode (swarm)

1. **Plan and split.** Cut work into slices with disjoint file ownership (for implementation) or narrow, disjoint audit targets/axes (for review). Name slices and workers by job (`api`, `ui`, `tests`, `security-audit`, `perf-audit`, `logic-audit`).
2. **Assign workers.**
   - **Sol (`gpt-worker`)**: default for implementation slices (`workspace-write`), with effort chosen per slice.
   - **Astra (`gpt-worker -r -m gpt-6.2-astra`)**: only for security, performance, or code-logic audit slices that pass the **Well-Defined Problem Gate** (either auditing existing hotspots in parallel or auditing the integrated diff).
   - **Other models (`swarm`)**: this skill authorizes the native `swarm` tool in multi mode. Use `swarm models`, `swarm title`, and `swarm add` (`workspace: "share"` for editors, `inherit` for readers/verifiers) with a self-contained brief ("report back to the coordinator when done").
3. **Isolation.** Implementation slices with disjoint files may share the main checkout; otherwise give each Sol slice its own worktree (`git worktree add -b exp/<slice> ~/.local/state/exp/worktrees/<repo>-<slice> HEAD`) and pass that path as WORKSPACE. Read-only (`-r`) workers can safely point at the target checkout or worktree concurrently.
4. **Launch** background `run_command` calls in a single tool block, each with its own `-d <run dir>`, and add any `swarm` workers. Keep at most 4 concurrent Codex workers unless the user says otherwise. Wait for notifications.
5. **Integrate and verify.** Review and land worktree slices (`git -C <wt> add -A && git -C <wt> diff --cached --binary HEAD | git apply --3way`, then remove the worktree and temp branch); land `swarm` worker edits before `swarm kill`. Verify any Astra/reviewer findings against the real code, dispatch Sol fix rounds if needed, and run full verification in the main checkout yourself.
6. **Report** per slice (role, model, mode, effort, result), overall verification, and remaining issues.

## Failures

- Codex quota or auth errors (usage limit, 401, login): stop dispatching and tell the user. Offer to wait, or to have Antigravity models carry out the task instead. Do not quietly take over implementation or Astra audits yourself.
- Worker exits nonzero or writes no report: read `log.txt`, report the failed stage and observed error, then retry or re-plan.
