# Quality log

## 2026-08-22 — milestone 5 finalization and degradation drill

Final documentation and release-readiness verification ran without downloading
models, stopping Ollama, or mutating a Git remote.

- The full automated suite passed (`128 passed, 94 subtests passed`), including malformed/truncated exports,
  stream stalls, empty responses, missing-model substitution, deterministic
  stage fallback, hard budgets, cooperative cancellation, single-run HTTP 409,
  hostile-origin/Host rejection, and loopback-only model traffic.
- `HANDOFF_OLLAMA_URL=http://127.0.0.1:1` exercised an unreachable preflight
  without disrupting the real daemon. The CLI emitted a capsule, marked it
  degraded, recorded the actionable Ollama warning, and reported the actual
  deterministic model chain.
- The built-in fixture completed through `--no-llm`; CLI help for every
  subcommand and an ephemeral-port server/API smoke test completed successfully.
- Final budget acceptance verifies a 64K default, a 72K inclusive CLI/API/UI
  maximum, rejection at 72,001, and the unchanged hard selected-token cap.
- A synthetic conversation above 72K verifies that both 64K and 72K selection
  remain within their hard caps and complete comfortably inside the regression
  runtime ceiling.
- Final API drills reject absent, duplicate, empty, numeric, and otherwise
  incorrectly typed `parse_token`/`data_b64` inputs; downloads are no-store.
  A hostile `HANDOFF_OLLAMA_URL` sends no traffic and now completes as an
  explicitly degraded deterministic capsule instead of a terminal job error.
- `python3 -m handoff models` accurately reported availability from the live
  loopback daemon. This was a read-only tags probe and did not load a model.
- No remote is configured. Finalization prepared the repository for an owner-
  chosen remote but did not create one, commit, or push.

The plan's destructive “stop Ollama mid-run” wording was satisfied by equivalent
unreachable/stall fault injection rather than interrupting an unrelated local
session. Missing-model, truncated-ZIP, cancel, budget, and concurrent-run drills
are deterministic regression tests. No demo GIF is committed; the browser flow
is documented in `README.md`. Task 7 separately verified the real UI in Chrome
through CDP at desktop and mobile viewports; server behavior remains covered by
the automated tests.

## 2026-08-22 — milestone 3 live-model verification

### Scope and provenance

This acceptance used **representative, synthetic exports in the real ChatGPT and
Claude ZIP formats**. They were not supplied by a user and must not be described
as user-originated exports. No real user export was present in the repository.

Both archives were deterministically generated from the committed
`handoff.sources.fixture.FIXTURE_TEXT`. The fixture parser produced the source
conversation; the generator selected turns `0..7` and the final four turns,
preserving their original text and roles. The title was
`Representative Next.js Migration Handoff (synthetic)`.

The ChatGPT archive used a linear `mapping` tree with `parent`, `children_ids`,
`message.author.role`, and text `content.parts`. The Claude archive used
`uuid`, `name`, and `chat_messages` with `human`/`assistant` senders. JSON was
serialized with `ensure_ascii=False`, `indent=2`, and `sort_keys=True`.
`conversations.json` was stored with DEFLATE, mode `0644`, and a fixed ZIP
timestamp of `2026-08-22 12:00:00`. Message times began at Unix
`1787414400`, increasing by 60 seconds per turn; Claude used corresponding
fixed ISO timestamps.

Generated inputs (temporary verification artifacts, not committed):

| Format | Path | Bytes | SHA-256 | Detection | Turns / approx tokens |
|---|---|---:|---|---|---:|
| ChatGPT | `/tmp/handoff-task6-representative-chatgpt.zip` | 2,398 | `413e84f8a3cda5e6788d2b30259fe6cba7bd6e267bc531ddabdf24a5061adcb9` | `chatgpt_export` | 12 / 927 |
| Claude | `/tmp/handoff-task6-representative-claude.zip` | 2,104 | `067da5dbf48b5585d50ebcb14eb6c889b2917a2edc4e639f3bfc73c30f023134` | `claude_export` | 12 / 927 |

The exact generation logic was:

```python
source = parse_conversations(FIXTURE_TEXT, kind="fixture")[0]
turns = source.turns[:8] + source.turns[-4:]
title = "Representative Next.js Migration Handoff (synthetic)"

mapping = {}
for index, turn in enumerate(turns):
    node_id = f"node-{index:02d}"
    child = f"node-{index + 1:02d}" if index + 1 < len(turns) else None
    mapping[node_id] = {
        "id": node_id,
        "parent": f"node-{index - 1:02d}" if index else None,
        "children_ids": [child] if child else [],
        "message": {
            "id": f"message-{index:02d}",
            "author": {"role": turn.role},
            "create_time": 1787414400 + index * 60,
            "content": {"content_type": "text", "parts": [turn.text]},
        },
    }

chatgpt = [{
    "id": "representative-chatgpt-nextjs-001",
    "title": title,
    "create_time": 1787414400,
    "mapping": mapping,
}]
claude = [{
    "uuid": "representative-claude-nextjs-001",
    "name": title,
    "created_at": "2026-08-22T12:00:00Z",
    "chat_messages": [{
        "uuid": f"message-{index:02d}",
        "sender": "human" if turn.role == "user" else "assistant",
        "text": turn.text,
        "created_at": f"2026-08-22T12:{index:02d}:00Z",
    } for index, turn in enumerate(turns)],
}]

# For each payload: json.dumps(..., ensure_ascii=False, indent=2,
# sort_keys=True), then ZipInfo("conversations.json",
# date_time=(2026, 8, 22, 12, 0, 0)), ZIP_DEFLATED,
# external_attr=(0o100644 << 16).
```

### Environment and session safety

- Final fidelity verification window: `2026-08-22T19:08:21-04:00` through
  `2026-08-22T19:10:53-04:00`. Several earlier serialized iterations
  were run while closing issues found by inspecting the preceding output; the
  results table records the final pair only.
- Machine: Apple Silicon (`arm64`), macOS 27.0, M3 Pro with 36 GiB RAM.
- Python: 3.14.7. Ollama: 0.32.15 at `127.0.0.1:11434`.
- Live model digests: `nomic-embed-text:latest`
  `0a109f422b47...`, `ornith:1.5-9b-mlx` `13d9513d824d...`,
  `gemma4:12b-mlx` `117d0d84cf2a...`.
- `llm-session status` was checked before the runs: daemon up, SSD mounted,
  no configuration drift, no resident runner, 22.7 GiB free, and 88% memory-
  pressure free. The post-run check showed one idle (`ok`) Gemma runner, 16.4
  GiB free, and the same 88% memory-pressure free.
- Runs were serialized. No process was killed or force-stopped. Synthesis was
  explicitly set to Gemma 12B so the verification did not invoke the RAM
  governor's unload path. The final Gemma runner was idle and left to expire
  normally.

### Commands and measured results

```sh
/usr/bin/time -p python3 -m handoff capsule \
  /tmp/handoff-task6-representative-chatgpt.zip \
  --target chatgpt --model synthesize=gemma4:12b-mlx --json \
  -o /tmp/handoff-task6-chatgpt-output-final.json

/usr/bin/time -p python3 -m handoff capsule \
  /tmp/handoff-task6-representative-claude.zip \
  --target claude --model synthesize=gemma4:12b-mlx --json \
  -o /tmp/handoff-task6-claude-output-final.json
```

| Source | Wall / pipeline seconds | Actual model chain | Warnings | Degraded | Approx tokens | Reduction | Output SHA-256 |
|---|---:|---|---|---|---:|---:|---|
| ChatGPT ZIP | 42.50 / 42.36 | `select=nomic-embed-text`, `extract=ornith:1.5-9b-mlx`, `synthesize=gemma4:12b-mlx` | none | false | 927 → 626 | 32% | `0f5fa2be6a9849bbdfbc99b58b109a3b9daf87e70f447f3988cdfb7a7e03b92a` |
| Claude ZIP | 43.90 / 43.74 | `select=nomic-embed-text`, `extract=ornith:1.5-9b-mlx`, `synthesize=gemma4:12b-mlx` | none | false | 927 → 547 | 41% | `17da4b57fed7d82c6eb9facdead40e3eb7c0c3fb80075eb248fc04aa9e805e64` |

Observed engine rates were 66.7 extract / 87.1 synth tok/s for ChatGPT and
62.6 extract / 101.1 synth tok/s for Claude. These are end-to-end stream rates,
not isolated generation-only benchmarks.

### Section and quality review

Both capsules contained all required sections and the correct target framing.
Both preserved the near-verbatim final user → assistant exchange.

- **The user:** both correctly say `Not specified.` No unsupported person,
  company, or team was presented as the user's identity.
- **Goal:** both retain CRA → Next.js and the protected end-of-Q3 deadline.
  Neither promotes dashboard migration, the design-system rewrite, or an
  assistant-only deployment mechanism into Goal.
- **Decisions:** both final capsules say `Not established.` The conservative
  full-subject authority check prevents fabricated or contradictory decisions,
  but in this stochastic pair it also omits the valid App Router and existing
  REST choices because the generated decision wording was not fully supported
  by one matching declaration. Omission is the intended failure mode. Server
  Actions remains correctly scoped as a preference for marketing pages; the
  former broad REST/Server Actions contradiction is absent.
- **Constraints and preferences:** both retain staging stability, Thursday QA,
  cache safety, and the exact out-of-scope sentence. Both retain the user's
  marketing-only Server Actions preference. No dashboard/design-system scope
  conflict or assistant-only settled decision appears.
- **Open threads:** both retain the identity-sensitive caching question. The
  richer route-inventory/API-evidence detail appears only in ChatGPT; both omit
  the design-system choice in this run.
- **Fidelity:** the final approved authority layer has live evidence with no
  warnings or fallback. No deterministic authority violation was observed.
  Remaining drift is conservative decision omission and section/detail
  placement; local generation is stochastic and is not general entailment.

### Additional live cascade evidence

Before the real-format runs, the full fixture exposed and verified three fixes.
The following temporary JSON artifacts were still present when this log was
written and were hashed directly:

| Run | Path | SHA-256 | Recorded result |
|---|---|---|---|
| Initial full fixture | `/tmp/handoff-live-fixture.json` | `84489f937ec4310c1f4e40c81be7bbb666eb69ca0868b7346bbcbf9a9d853ad0` | 74.35 s; degraded after malformed chunk 2 and synthesis RAM fallback; 2,688 → 611 |
| Repaired full fixture | `/tmp/handoff-live-fixture-v2.json` | `30bef9d36d9512320d1c0fb67c4caa63154506d268d2ddde37c00d536224d1f8` | 135.15 s; no warnings; `nomic → ornith 9B → gemma 12B`; 2,688 → 1,213 |
| Representative pasted input | `/tmp/handoff-live-pasted.json` | `fab5e55953d0efea5273d3df4e7f6cf1e791e9906599e13eaac689140b1018c5` | 28.23 s; no warnings; 246 → 516 |
| Forced missing synthesis | `/tmp/handoff-live-cascade.json` | `fa1b40f54bc3ec78eecf0650764a968e5e8f6ab4ed514b571650582b77d53538` | 11.88 s; deterministic synthesis fallback; 111 → 254 |

Those JSON files authenticate the result metadata and capsule text, but they do
not contain `/usr/bin/time` output or the per-stage rate lines. The durations
and the earlier full-fixture rate observations were transcribed from live
stderr and are therefore narrative observations, not hash-auditable metrics.
The commands used the same `python3 -m handoff capsule ... --json -o ...`
workflow shown above; the exact earlier argv/stderr transcript was not persisted.
Accordingly, the earlier rate and command-detail claims should not be treated as
stronger evidence than the hashed JSON fields plus this contemporaneous record.

The observed fixes were:

1. Ollama reports `nomic-embed-text:latest`, while the base alias is accepted by
   `/api/embed`; model discovery now resolves both names.
2. Ornith intermittently returned malformed finding JSON. A one-time real-model
   retry recovered successfully before deterministic fallback.
3. With roughly 21.5 GiB available, Muse 21B + the 4 GiB reserve could not fit.
   Gemma 12B was added as a real synthesis substitute. A repaired fixture run
   completed in 135.15 seconds with no warnings or degradation, using
   `nomic → ornith 9B → gemma 12B` and compressing 2,688 → 1,213 approximate
   tokens (55%).

A deliberate missing synthesis override also verified the final cascade:
11.88 seconds, `synthesize=deterministic`, `degraded=true`, and warning
`stage synthesize fell back to deterministic synthesis (engine: missing)`.

RAM substitution now preserves configured preference order. A regression with
25.5 GiB available proves that Muse is selected before Gemma when both fit.

### Limitations

- Acceptance used representative real-format ZIPs, not real user exports.
- The archives and JSON outputs are temporary `/tmp` verification artifacts;
  they are not committed. Their committed source fixture, exact transformation,
  fixed ZIP metadata, sizes, and hashes above make the inputs auditable and
  reproducible. Model output is stochastic, so output hashes are evidence for
  this run rather than a reproducibility promise.
- At 927 input tokens, target framing and the near-verbatim tail limit savings
  to 32–41%. Very short conversations can expand; the CLI reports that honestly.
- End-of-Q3 is present in both final Goals. Remaining fidelity limitations are
  recorded candidly above: both omit valid settled decisions, both omit the
  design-system thread, and detail placement varies stochastically. The
  deterministic guard is intentionally conservative: omission is preferred to
  fabricated identity or decisions, but it does not pretend to solve general
  natural-language entailment.
- The default quality model, Muse 30B, was not forced into memory because doing
  so would violate the non-disruption constraint. Gemma 12B was explicitly used
  for the two export runs. The default RAM substitution path was verified on the
  full fixture.
- Token counts use the documented characters/3.6 approximation.
