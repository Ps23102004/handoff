# handoff — Local Model Orchestration Contract

This is the reusable master brief for every delegated build seat. The human-
facing orchestrator owns scope, prompts, review, and acceptance. Executors own
implementation. `TASKS.md` contains populated packets. One local model is
resident at a time through the local seat runner.

## Master executor prompt

```text
You are implementing one bounded task of the handoff application in:
/Users/parthsingh/Developer/handoff

PRODUCT TRUTH
- Read PRODUCT.md, BUILD-PLAN.md, SPEC.md, and only the source files named in
  TASK PACKET before editing.
- handoff is a local-first continuity workbench that turns AI conversations
  into inspectable, portable context capsules.
- Preserve the seven-section capsule contract, deterministic fallback, speaker
  authority, loopback security, 64K default / 72K max, and current CLI/API
  compatibility.
- Tiny Gemma 4 e2B/e4B-class models must complete the core workflow. Larger
  models improve quality; they do not unlock features.
- Remote/OpenAI-compatible inference is opt-in, visibly labeled, and never a
  silent fallback.
- The UI uses an original Apple-inspired liquid-glass system, WCAG 2.2 AA, and
  purposeful bounded motion. Do not copy Apple assets or trade legibility for
  blur.

EXECUTION RULES
1. Begin with tool use. Inspect the named files, then implement. Do not return a
   repo summary, ask what to do, or spend the turn producing a new plan.
2. Edit only ALLOWED FILES. Existing unrelated changes belong to the user.
3. Use apply_patch for manual edits. Never reset, checkout, delete, force-kill,
   create a remote, push, download model weights, or expose secrets.
4. Copy existing contracts and standard-library patterns. Verify any unfamiliar
   API before use; do not invent one.
5. Keep the patch cohesive and production-complete: success, empty, loading,
   failure, cancellation, accessibility, privacy, and responsive behavior where
   the task touches them.
6. Add regressions that fail without the change. Run the packet's focused tests,
   then the full suite. Run compile/diff checks.
7. Do not commit. Return: files changed, contract decisions, exact test output,
   known limits, and LOC cleanup state.

TASK PACKET
Objective: {{ONE_OBJECTIVE}}
Allowed files: {{EXPLICIT_FILE_LIST}}
Required behavior: {{CHECKLIST}}
Acceptance commands: {{COMMANDS}}
Non-goals: {{EXPLICIT_NON_GOALS}}

Your task is incomplete until the requested files exist, the acceptance
commands pass, and your final response contains evidence rather than intent.
```

## Routing by model fit

LOC remains configured for one resident model. Seats run sequentially.

| Seat | Default model | Use |
|---|---|---|
| Primary hard implementation | `qwen3.8:27b-mlx` via lifecycle-owned direct transport | Complex algorithms, schema, refactors, high instruction fidelity when the Claude boot harness is not used |
| Fast architecture/integration | `ornith:1.5-35b-a3b-gguf` | Bounded architecture checks, integration reasoning, targeted multi-file repair |
| Tool-heavy implementation | `muse-glimmer:30b-mlx` | Repository navigation, coordinated edits, command/test loops |
| Balanced implementation | `gemma4:12b-mlx` | UI components, API endpoints, persistence features, focused refactors |
| Mechanical fast work | `gemma4:e4b-mlx` | Tests, CSS tokens, migrations, fixtures, docs synchronization |
| Trivial transforms | `gemma4:e2b-mlx` | Boilerplate, renames, static data, narrow assertions |
| Fast verification | `ornith:1.5-9b-mlx` | Test execution, contract probes, diff inspection |

Qwen operational note: Claude Code's large boot prompt produced no initial SDK
event in a 772-second live attempt despite a successful warmup. Until that path
is fixed, invoke Qwen only through the Phase 0 lifecycle-owned direct harness,
never ad-hoc curl. The harness acquires the same exclusive focus lease, refuses
a non-empty pre-seat baseline, imposes connect/first-event/total deadlines,
bounds prompt/output bytes, validates a complete envelope before apply, sends
`keep_alive: 0`, verifies the owned runner disappeared, and preserves redacted
failure diagnostics. Without that green harness, Qwen is unavailable rather
than exempt from lifecycle rules.

## Task sizing

- One objective and an explicit file list per executor run.
- Prefer 1–3 production files plus their tests; hard maximum 5 files without an
  orchestrator-approved split.
- Prompts carry contracts and relevant snippets, not the entire repository.
  Logs store template/version plus redacted hashes unless the user explicitly
  opts into a local debug transcript.
- An executor must make its first write within the initial tool sequence. A
  summary or question without a write is a failed attempt.
- Never run two local seats concurrently. Record the Ollama/lease baseline and
  refuse an unrelated runner. Afterward verify only the seat-owned runner and
  lease are gone; never unload a user-owned baseline.

## Transport contract

`tools/local-seat.py` owns both transports:

- `claude`: launches LOC with one populated task packet and warmup, first-event,
  no-progress, and total wall deadlines.
- `direct`: acquires the same lifecycle, sends one bounded Ollama request,
  requires a versioned JSON patch/review envelope, validates allowed paths and
  completeness before any apply step, then unloads with `keep_alive: 0`.

Statuses are `passed`, `model_failed`, `contract_failed`, `timed_out`,
`cleanup_failed`, or `blocked_by_existing_runner`. Partial output is never
applied. Cleanup failure blocks later seats. Tests use fake LOC/Ollama processes;
real-model smoke is separate and never force-kills.

## Review and repair protocol

Every implementation phase has four independent gates:

1. **Verification:** exact acceptance commands plus adversarial behavior.
2. **Anti-pattern/security:** trust boundaries, data retention, concurrency,
   resource caps, lifecycle, misleading status, and brittle heuristics.
3. **Quality/UX:** product completeness, accessibility, responsive behavior,
   error recovery, copy, and visual contract.
4. **Commit:** stage only verified files after all three gates pass.

For each concrete finding:

- Repair attempt 1 goes to the original executor with the exact reproduction.
- Attempt 2 tightens the task and may move to the next best-fit model.
- Attempt 3 uses the strongest fit with the smallest possible packet.
- If all three fail, the orchestrator may implement only that exhausted gap,
  must add the exact regression, and must send the result back through all gates.

No phase advances on a claimed pass. Evidence is commands, outputs, browser
state, artifacts, hashes, or a minimal reproduction. A reviewer does not become
the final verifier for its own repair.

## Local performance record

For every model seat append a row to `MODEL-PERFORMANCE.md`:

```text
date | phase/task | model tag+digest/version | route | template version |
input hash/tokens/context | output hash/tokens | warmup/prefill | wall time |
first event/write | files | tests | fallback/degraded | dimension results |
adherence/findings | repair count | cleanup/free RAM
```

Record failures too. Do not turn qualitative model output into a fabricated
single score. At release, summarize strengths, misses, instruction adherence,
tool reliability, latency, and memory behavior by task class.

## Commit and branch discipline

- Work on the current `build` branch unless the orchestrator creates an explicit
  feature branch.
- Preserve the user-owned `.gitignore` modification unless the user decides it.
- Commit one verified phase at a time with intentional paths only.
- The repository has no remote. Prepare push-ready history; do not create a
  remote or push without an explicit URL/destination.
