# handoff technical specification

Status: implemented, version `0.1.0`

Binding implementation: `handoff/`

Runtime: Python 3.10+, standard library only

## Product contract

Given a pasted conversation or supported export, handoff produces a portable
Markdown context capsule for a receiving assistant. The capsule contains:

1. What this is
2. The user
3. Goal
4. Decisions made
5. Constraints & preferences
6. Open threads
7. Where we left off

The final section contains the newest coherent user → assistant pair. A trailing
unanswered user request appears alone; if no user turn exists, the latest
assistant turn appears alone.

Token counts are always approximate (`characters / 3.6`). The selection budget
defaults to 64K approximate tokens and is a hard cap, including zero. Public
CLI/UI inputs are bounded at 72K. If mandatory first/recent context cannot fit,
the capsule is still returned with an explicit warning and `degraded=true`.

## Inputs

`sources.REGISTRY` performs ordered format detection and parsing:

| Kind | Accepted shape |
|---|---|
| `chatgpt_export` | ChatGPT `conversations.json`, raw or inside a ZIP |
| `claude_export` | Claude conversation JSON, raw or inside a ZIP |
| `pasted` | Plain text, optionally with user/assistant/system role markers |
| `fixture` | The exact built-in deterministic fixture marker and body |

Structured/container-looking corrupt input is not silently treated as pasted
prose. Unknown roles/nodes are skipped with source warnings where recovery is
safe. Export adapters preserve timestamps as source strings and never coerce
them into a fabricated chronology.

For multiple conversations, the CLI merges them when their combined size is
below the selection budget; otherwise it uses the largest and records a warning.
The UI offers each conversation and an explicit merged “All conversations”
choice.

## Pipeline

The state machine is:

`parsing → selecting → extracting k/K → synthesizing → rendering → done`

Progress is represented by `RunEvent(stage, msg, kind, at)`. Callback failures
are isolated: they disable future events, add a warning, and mark the returned
capsule degraded. Unrecognized input is the intentional error that escapes the
pipeline; recoverable stage/model errors preserve the always-emits invariant.

### Select

- Turns are chunked near 1,200 approximate tokens.
- Oversized turns are sliced with a role prefix on every slice.
- Multi-turn chunks account for joined separators and rounding and never exceed
  the configured chunk target.
- Embedding salience combines probe similarity, recency, user-role/question
  bonus, and information density.
- Selection never exceeds the extraction budget.

### Extract

Each selected chunk requests strict JSON findings with kind:

`goal | decision | fact | preference | constraint | open_thread`

Malformed schema retries once for live models, then uses deterministic
extraction. Unknown keys/kinds are not promoted into findings.

### Synthesize

Findings are deduplicated and rendered into the fixed sections. Conservative
authority guards prefer omission to fabrication:

- Assistant suggestions cannot become user decisions.
- Questions, tentative statements, and rejected/negated choices do not authorize
  decisions, deadlines, or scope.
- Later explicit user declarations supersede earlier declarations for the same
  subject/timeline.
- Identity requires a clear self-introduction or direct role declaration.
- Subject matching requires every meaningful normalized model-claim token to be
  supported by one explicit user declaration.
- Protected identity/deadline/scope facts receive reserved allocation under the
  global 3,200-character synthesis ceiling. The ceiling remains absolute; an
  explicit marker records deterministic compaction when protected material alone
  exceeds it.

### Render

Target presets change framing for `chatgpt`, `claude`, `gemini`, or `generic`.
Every result is a `Capsule` with Markdown, approximate token counts, actual
model chain, warnings, degraded flag, and elapsed seconds.

## Model execution

`ModelRunner` is the only Ollama boundary used by pipeline stages.

- Generate and embed share one lock: at most one request is in flight.
- `/api/tags` resolves preference candidates and missing aliases.
- Streaming NDJSON response chunks reset liveness; heartbeat-only traffic does
  not.
- Deadlines derive from configured prompt/output rates with a floor and margin.
- Empty responses retry once with an explicit answer reminder.
- HTTP 404 refreshes installed-model knowledge and substitutes once.
- Connection, timeout, HTTP, malformed JSON, response schema, and RAM failures
  are typed so warnings describe the real failure.
- Actual successful/substituted/fallback stage choices populate `model_chain`.

`RAMGovernor` computes available memory from `vm_stat` on macOS,
`MemAvailable` on Linux, and `GlobalMemoryStatusEx` on Windows. Unknown systems
return infinity rather than inventing a low-memory failure. Embedding-sized
models are exempt. For larger models it keeps 4 GiB clear, gracefully asks
Ollama to unload advisory residents, rechecks after each request, and chooses
the first smaller configured candidate that fits. It never invokes privileged
commands or manages unrelated applications.

## CLI contract

```text
python3 -m handoff capsule [INPUT|-] [--fixture] [--no-llm] [--fast]
  [--target chatgpt|claude|gemini|generic] [--budget N]
  [--model STAGE=TAG ...] [--json] [-o PATH]
python3 -m handoff models
python3 -m handoff serve [--port 0..65535]
```

Negative budgets are argparse errors (exit 2). An unrecognized input is exit 2.
Other user/configuration errors return 1. A successfully emitted capsule returns
0 even when degraded; callers must inspect `degraded`/`warnings` in JSON when
they need a strict quality gate.

## HTTP API

The UI server binds only to `127.0.0.1`.

| Method | Route | Contract |
|---|---|---|
| GET | `/` | Single-file UI |
| GET | `/api/health` | Ollama availability, installed tags, free RAM, config error |
| GET | `/api/sample` | Built-in fixture text |
| POST | `/api/parse` | Raw bytes → format, parse token, conversation summaries |
| POST | `/api/run` | JSON run request → `202 {run_id}`; `409` if another run is active |
| GET | `/api/runs/{id}?after=N` | State, incremental events/cursor, final capsule |
| POST | `/api/runs/{id}/cancel` | Cooperative cancellation request |
| GET | `/api/download/{id}` | Final capsule as Markdown; `409` before completion |

Run request fields:

```json
{
  "parse_token": "token returned by /api/parse",
  "conv_id": "conversation id or all",
  "target": "chatgpt",
  "budget": 64000,
  "fast": false
}
```

`data_b64` may replace `parse_token` for API clients. A run must contain exactly
one key, and its value must be a non-empty string (`data_b64` must also be valid
base64). Empty, falsey, or incorrectly typed values are rejected with HTTP 400.
JSON writes require `Content-Type: application/json`.

The browser/API accepts integer budgets from 4K through 72K and defaults to 64K.

Limits: 200 MiB per upload, 280 MiB JSON body, 240 MiB/24-entry in-memory upload
cache, 30-minute upload TTL, and 200 retained events per run. Health results are
cached for five seconds and bounded by a two-second aggregate deadline.

## Privacy and trust boundary

- Ollama URLs must use HTTP(S) on `127.0.0.1`, `localhost`, or `::1`, with no
  credentials, query, fragment, or non-root path.
- Browser requests require a loopback Host. Mutating requests with Origin or
  Referer must be same-origin HTTP.
- Static path resolution must remain under `handoff/static`.
- Browser uploads and jobs are process-memory state, not persistent storage.
- Responses and static assets use no-store caching.
- Markdown downloads also send `Cache-Control: no-store`.
- No cloud APIs, analytics, accounts, cookies, or telemetry are part of the
  implementation.

The output itself is designed to be pasted elsewhere. That receiving assistant
is outside handoff's local privacy boundary.

## Degradation and cancellation

The required cascade is retry → configured substitution → deterministic twin.
Every shortcut is appended to `warnings`; any fallback or callback failure sets
`degraded=true`. Source adapter warnings propagate into the capsule.

An invalid `HANDOFF_OLLAMA_URL` is a configuration degradation in the browser
server: health reports the configuration error, a run uses deterministic twins,
and the returned capsule carries the warning and `degraded=true`. The server does
not attempt traffic to the rejected address.

Cancellation is cooperative before/after stages and between extracted chunks.
It does not terminate an active HTTP request or kill Ollama. Server jobs end in
`cancelled`; no partial capsule is advertised as complete.

## Verification contract

The repository gate is:

```sh
python3 -m pytest -q
python3 -m handoff capsule --fixture --no-llm
python3 -m handoff models
python3 -m handoff serve --port 8799
```

Tests must remain network-independent except for loopback FakeOllama/server
doubles. Real-model acceptance is recorded separately in `QUALITY-LOG.md` with
input provenance, commands, timings, actual chain, warnings/degraded state,
token savings, hashes, and limitations.

## Non-goals and known limitations

- No hosted service, authentication system, cloud sync, or collaborative job
  queue.
- No exact tokenizer claim; counts are cross-model approximations.
- No general natural-language entailment. Authority guards are deliberately
  conservative and may omit valid decisions.
- No guarantee that proprietary or custom model tags are redistributable.
- Model output is stochastic; live hashes document an observed run, not a
  reproducibility guarantee.
- Representative real-format exports—not private user exports—were used for
  final live acceptance.
