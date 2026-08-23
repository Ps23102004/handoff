# handoff

Take the conversation with you.

`handoff` turns a long AI conversation into a compact context capsule you can
paste into ChatGPT, Claude, Gemini, or another assistant. Parsing, selection,
extraction, and synthesis run locally. The optional model pipeline talks only
to Ollama on the loopback interface; a deterministic mode works without any
model server.

The output keeps the useful state of the work—goal, user context, decisions,
constraints, open threads, and the most recent coherent exchange—while
reporting approximate token savings and every fallback it used.

## Highlights

- **Apple Liquid Glass Studio UI**: Translucent glassmorphism interface with dark/light themes, real-time Markdown editor, synchronized live preview, and evidence graph badges.
- **Evidence Graph & Fact Taxonomies**: Structured fact kinds (decisions, deadlines, constraints, scope, context) with confidence scoring and zero-retention excerpt degradation.
- **Content-Addressable Version Journal**: Optimistic concurrency (CAS) versioning with full undo/redo stacks, line diffs, and section diffs.
- **Multi-Workspace & Searchable History**: Multi-workspace CRUD, transcript ingestion (Claude Code JSONL, ChatGPT JSON, Markdown, plaintext), full-text search across runs/sources/capsules, and run statistics aggregation.
- **Versioned `.handoff` Bundles**: Secure export and import of capsules, evidence graphs, and metadata with traversal (`../`, absolute paths) and zip bomb defenses.
- **100% Local & Multi-Model Routing**: Embeddings selection, Ornith/Qwen/Gemma extraction, Muse synthesis with RAM-governed lifecycle management (`keep_alive: 0`) and deterministic fallback.
- **Recoverable Task Queue**: Persistent SQLite job queue with atomic worker leases, heartbeat renewals, and dead worker crash recovery.
- **Zero-Telemetry Observability & Diagnostics**: Local rotating logs with automated secret redaction (API keys, Bearer tokens, private paths) and multi-format diagnostic bundle export.
- **Daemon Lifecycle & Maintenance**: Background start/stop/status with stale PID reclamation, SHA-256 verified backups with atomic rollback, and isolated uninstallation.

## Requirements

- Python 3.10 or newer. Final acceptance used Python 3.14.7.
- Optional: [Ollama](https://ollama.com/) for model-assisted output.
- Enough disk and RAM for whichever Ollama models you configure. `--no-llm`
  has no model or accelerator requirement.

## Run from a checkout

This repository currently has no Git remote. From the existing checkout:

```sh
cd ~/Developer/handoff
python3 -m handoff --help
python3 -m handoff capsule --fixture --no-llm
```

There is nothing to install and no dependency lockfile. Keep the repository as
your working directory, or add its directory to `PYTHONPATH` when invoking the
module elsewhere.

Once a remote is created, the checkout can be cloned normally; no repository
content or packaging metadata needs to change first.

## Browser UI

```sh
cd ~/Developer/handoff
python3 -m handoff serve
```

Open <http://127.0.0.1:8799>. Then:

1. Drop a ChatGPT/Claude export, paste a transcript, or choose **Try sample**.
2. Pick one conversation (or **All conversations** for a merged capsule).
3. Choose the receiving assistant, extraction budget, and optional fast mode.
4. Build the capsule while the engine panel shows stage, model, RAM, and event
   progress.
5. Review warnings, copy the capsule, or download it as Markdown.

Only one run executes at a time. A second submission receives HTTP 409 rather
than competing for the same resident model. Cancel is cooperative at safe
pipeline boundaries; an in-flight Ollama request completes or reaches its
derived deadline before cancellation takes effect.

To use another local port:

```sh
python3 -m handoff serve --port 8800
```

The server deliberately binds to `127.0.0.1`, not the LAN.

## CLI examples

Create a deterministic capsule from the sample:

```sh
python3 -m handoff capsule --fixture --no-llm --target claude
```

Read a pasted transcript from standard input:

```sh
pbpaste | python3 -m handoff capsule - --target chatgpt --no-llm
```

Process an export with local models and save Markdown:

```sh
python3 -m handoff capsule ~/Downloads/conversations.zip \
  --target gemini --budget 64000 -o capsule.md
```

Write the complete result contract as JSON:

```sh
python3 -m handoff capsule conversations.json --json -o capsule.json
```

Prefer the faster synthesis chain:

```sh
python3 -m handoff capsule conversations.zip --fast
```

Override one stage with any installed Ollama tag:

```sh
python3 -m handoff capsule conversations.zip \
  --model extract=gemma4:12b-mlx \
  --model synthesize=gemma4:12b-mlx
```

Inspect configured chains and local availability:

```sh
python3 -m handoff models
```

`[resolved]` and `[MISSING]` are shown only after a successful Ollama probe.
`[UNKNOWN]` means availability could not be established because the probe
itself failed.

## Model setup

The checked-in defaults are tuned from measurements on an M3 Pro with 36 GiB:

| Stage | Preference order |
|---|---|
| Select | `nomic-embed-text` |
| Extract | `ornith:1.5-9b-mlx` → `gemma4:12b-mlx` → `ornith:1.5-35b-a3b-gguf` |
| Synthesize | `muse-glimmer:30b-mlx` → `ornith:1.5-35b-a3b-gguf` → `gemma4:12b-mlx` |

Start Ollama and install the embedding model from its registry:

```sh
ollama serve
ollama pull nomic-embed-text
```

The Ornith, Muse, and Gemma names above are local Ollama-addressable tags from
the machine used for acceptance; they are not claimed to be public registry
names. Import or create models according to their distribution instructions,
then ensure `ollama list` shows the exact tag. Alternatively, override extract
and synthesize with tags already installed on your machine.

The model must support Ollama's generate endpoint; selection additionally uses
the embed endpoint. Unknown override tags use conservative default RAM/rate
estimates. For durable hardware-specific tuning, edit the preference lists and
`RATES` table in `handoff/config.py`.

`HANDOFF_OLLAMA_URL` may point to a different loopback port:

```sh
HANDOFF_OLLAMA_URL=http://127.0.0.1:11435 python3 -m handoff models
```

Non-loopback hosts, URL credentials, query strings, and fragments are rejected
before network access. In the browser app, an invalid value is reported in
health and runs continue with a warning-marked deterministic capsule; it does
not turn the job into a terminal server error.

## How it works

```mermaid
flowchart LR
  A[Paste or export] --> B[Local source adapter]
  B --> C[Chunk and select\nembeddings + salience]
  C --> D[Extract\nstructured findings]
  D --> E[Synthesize\nauthority guards + dedupe]
  E --> F[Target framing +\nrecent coherent tail]
  F --> G[Portable Markdown capsule]
  H[ModelRunner] --> C
  H --> D
  H --> E
  I[RAM governor] --> H
  J[Deterministic twins] -. fallback .-> C
  J -. fallback .-> D
  J -. fallback .-> E
```

The model runner serializes generation and embedding calls, resolves missing
models through each stage's preference list, derives deadlines from measured
prefill/generation rates, and treats streaming response chunks—not heartbeats—as
liveness. Before large stages, the RAM governor tries graceful Ollama eviction,
rechecks available memory, and selects the first smaller configured model that
fits. It never quits applications, uses `sudo`, or force-kills a process.

Every model-dependent stage has a deterministic twin. A failed stage records a
warning, marks the result `degraded`, and continues. The JSON result exposes the
actual `model_chain`, warnings, elapsed time, approximate input/output tokens,
and rendered Markdown.

See [SPEC.md](SPEC.md) for data contracts, server API, invariants, and security
boundaries. See [QUALITY-LOG.md](QUALITY-LOG.md) for measured model runs and
candid fidelity limitations.

## Local development seats

Project contributors can run a bounded local-model review or patch proposal
without leaving a model resident or allowing model output to edit the checkout:

```sh
python3 tools/local-seat.py run \
  --transport direct --model gemma4:e2b-mlx --task review-example \
  --inline 'Return {"version":1,"kind":"review","verdict":"pass","findings":[]}.' \
  --expect review --no-apply --total-timeout 180
python3 tools/local-seat.py status --expect-clean
```

The runner refuses a non-empty LOC baseline, delegates loading and graceful
unloading to `llm-session`, bounds prompts/output/time, validates a complete
versioned JSON envelope, and records only redacted hashes and timings under the
user cache directory. V1 never applies a model-produced patch automatically.
The `claude` transport runs the same packet through LOC; `direct` is intended
for models whose large Claude Code boot prompt is too slow.

Design compositions are rendered reproducibly with an owned ephemeral
loopback server and the installed Chrome/Chromium binary:

```sh
python3 tools/render-comp.py .impeccable/mocks/example.html \
  --desktop .impeccable/mocks/example-1440.png \
  --mobile .impeccable/mocks/example-390.png
```

See [ORCHESTRATION.md](ORCHESTRATION.md) and [TASKS.md](TASKS.md) for the
file-bounded execution and review contract.

## Privacy and security

- Conversation bytes are parsed in-process. Browser uploads are held in RAM,
  expire after 30 minutes, and disappear when the server exits.
- Model requests are restricted to loopback HTTP(S). No cloud fallback exists.
- The browser server validates `Host`, `Origin`, and `Referer`, blocks static
  path traversal, limits request/cache sizes, and sends `Cache-Control: no-store`.
- CLI output is written only to stdout or the path explicitly passed with `-o`.
- No analytics, crash reporting, cookies, user accounts, or telemetry are used.

Local does not mean magically invisible: browser extensions, shell history,
explicit output files, system backups, and the Ollama models you install remain
under your operating-system security boundary. Review an export before sharing
the resulting capsule with another assistant.

## Troubleshooting

**“Ollama isn't running”**

Start Ollama, verify `curl http://127.0.0.1:11434/api/tags`, or add `--no-llm`.
The CLI still emits a degraded deterministic capsule if preflight cannot reach
Ollama.

**A configured model is `[MISSING]`**

Run `ollama list`. Match the exact tag, install/import it, use `--model
STAGE=TAG`, or choose `--no-llm`. A successful tags probe is required before
`[MISSING]` is authoritative.

**The run appears quiet during model load**

Large local prompts can spend minutes in prefill. Deadlines are rate-derived;
the UI ETA and engine events show the current stage. `--fast` prefers the faster
35B synthesis chain, while a smaller explicit model may fit more reliably.

**Not enough free RAM**

Close memory-heavy work yourself, use `--fast` or a smaller stage override, or
run `--no-llm`. The governor will not close applications for you. A RAM refusal
is surfaced as a warning and deterministic fallback.

**A ZIP is rejected**

Use the original ChatGPT or Claude export containing `conversations.json`.
Truncated, empty, encrypted, or unrelated ZIPs are rejected rather than guessed.
For an unsupported format, paste a plain transcript with `User:` and
`Assistant:` markers.

**Budget behavior**

The default extraction budget is 64K approximate tokens. The CLI accepts zero
through 72K and never exceeds the hard selection cap. If a tiny cap cannot
include mandatory first/recent context, the result says so and is marked
degraded. The browser intentionally exposes the practical 4K–72K range.

**A short conversation has negative savings**

Target framing and the near-verbatim tail have fixed overhead. The UI and CLI
report expansion honestly rather than hiding it.

## Tests

```sh
python3 -m pytest -q
python3 handoff/test_sources.py
python3 handoff/test_pipeline.py
python3 handoff/test_engine.py
python3 handoff/test_server.py
```

The suite uses in-memory ZIPs and a loopback FakeOllama; it does not download
models. Live acceptance provenance and hashes are in `QUALITY-LOG.md`.

## License

MIT © 2026 Parth Singh. See [LICENSE](LICENSE).
