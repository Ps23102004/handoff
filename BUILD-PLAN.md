# handoff — Portfolio Application Build Plan

Status: approved for execution

This plan expands the verified `0.1.0` local capsule engine into a complete,
packaged local-AI application. Existing CLI/API contracts remain supported.
Each phase is implemented by a local-model executor, independently verified,
reviewed for anti-patterns and quality, and committed only after every gate is
green.

## Product direction

The user has pinned an original Apple-inspired liquid-glass world. The required
Impeccable concept seed was `fb3a994b`, mode `operate`, assigned grounded
direction 5. The seven grounded directions considered were:

1. **Evidence ribbon workstation** — chronological proof rails around the capsule.
2. **Memory constellation** — conversation fragments orbit a resumable core.
3. **Archival film table** — translucent strips, crops, and annotations.
4. **Relay desk** — source, transformation, and destination as a physical handoff.
5. **Optical continuity chamber** — layered glass volumes hold source, evidence,
   models, and capsule at distinct depths. Light travels through the active path;
   privacy and degradation appear as material changes, not hidden status text.
6. **Instrument console** — dense, calibrated model and token instrumentation.
7. **Studio storyboard** — capsule versions arranged as editable scenes.

Direction 5 is binding because it satisfies the seed and the user's explicit
liquid-glass commitment. It is an operating interface, not a decorative glass
landing page. Glass is reserved for hierarchy and spatial state; primary text
always rests on contrast-controlled surfaces.

### Direction contract

- **Thesis:** continuity is visible as light crossing source, evidence, and
  destination; refuse the category-default upload card plus generic dashboard.
- **Own world:** black-blue optical depth, milk-glass volumes, spectral edge
  light, warm active-state glow, sparse technical labels, and spatially grouped
  controls with contrast fallbacks.
- **Story:** import work, inspect what matters, choose local intelligence,
  generate, verify, edit, and carry a capsule onward.
- **First viewport:** a desktop-like continuity chamber with a compact workspace
  rail, central source-to-capsule flow, live model lens, and one unmistakable
  **Build handoff** action. Mobile becomes a focused step stack.
- **Form:** grounded direction 5, seed `fb3a994b`, mode `operate`.
- **Finish:** unreviewed and undocumented is unfinished; this build ends with
  the finish review, the verdict, and DESIGN.md.

## Non-negotiable architecture rules

- Python 3.10+ standard library remains the runtime baseline. Authenticated
  encryption is never implemented by hand: encrypted bundles are out of the
  initial release unless an audited optional crypto dependency is separately
  approved, isolated, pinned, and reviewed.
- SQLite persistence uses `sqlite3`, is local and optional, and has an explicit
  ephemeral mode.
- No silent remote inference. A remote/OpenAI-compatible provider requires an
  explicit profile and a pre-run network-boundary confirmation.
- Remote profiles use HTTPS by default, disable redirects, cap request/response
  bytes and time, never forward credentials across an origin, redact headers
  and query values from logs, and require explicit per-profile consent. HTTP is
  allowed only for literal loopback development endpoints.
- Public HTTPS profiles resolve once before connection, reject any mixed or
  non-global address set, pin the selected IPv4/IPv6 address for the socket, and
  retain the original hostname for TLS SNI/certificate verification. The peer
  address must equal the pin. An explicit LAN profile may allow RFC1918/ULA but
  still rejects loopback, link-local, multicast, unspecified, reserved, and
  mixed-policy results. Resolver output is never trusted separately from the
  connected peer.
- Secrets come from environment variables or OS keychain references, never
  committed configuration or browser storage.
- One inference request is in flight by default. Hardware profiles may opt into
  limited concurrency only after a memory-capability check.
- Gemma 4 e2B/e4B-class models must complete the workflow. Larger local or API
  models improve fidelity and throughput rather than unlocking features.
- Every feature has deterministic or gracefully degraded behavior.
- Preserve loopback Host/Origin defenses, no-store responses, path safety, body
  limits, cancellation, and the always-emits-capsule invariant.
- Public selection budget remains 64K default / 72K maximum.

## Phase 0 — Product, composition, and execution harness

Deliverables:

- `PRODUCT.md`, this plan, and `ORCHESTRATION.md`.
- Three compositional liquid-glass studies of the first viewport, produced as
  code/rendered artifacts from the same real product content.
- Chosen composition recorded in the direction contract and a small surface
  brief for `handoff/static/index.html`.
- A local task runner that can invoke one local model at a time and record
  duration, exit status, changed files, tests, and cleanup state. By default it
  records template/version and SHA-256 input/output hashes, never prompt bodies,
  source snippets, tool transcripts, secrets, or conversation data.

Acceptance:

- No model runner remains resident after each delegated seat.
- Cleanup compares against the pre-seat Ollama baseline and releases only the
  seat-owned runner/lease. A pre-existing user runner is a hard stop, not a
  cleanup target.
- Composition works at 1440×960 and 390×844, with reduced-motion and high-
  contrast variants specified before UI implementation.
- Master brief is executable in file-bounded tasks and contains the repair loop.

## Phase 1 — Package and durable application foundation

Deliverables:

- `pyproject.toml`, versioned package metadata, console entry point, and
  reproducible editable install.
- Local application-data path resolution for macOS/Linux/Windows.
- SQLite schema and migrations for workspaces, sources, runs, capsule versions,
  provider profiles, and settings. Raw source/evidence text retention is one
  opt-in policy and defaults to off. Default history stores capsule text, run
  metadata, finding kinds, source hashes, and evidence-edge hashes—not transcript
  excerpts. After restart its evidence drawer says source evidence was not
  retained. Opt-in retention stores normalized turns/excerpts as plaintext in
  the user's local app-data boundary; deletion cascades through turns, excerpts,
  indexes, caches, and app-managed backups. External bundles and OS/user copies
  are outside application ownership; export/delete UX warns that users must
  remove those copies separately.
- Repository/service boundary so CLI, HTTP API, and tests share persistence
  without coupling pipeline logic to SQLite.
- First-run diagnostics and an idempotent `handoff doctor` command.

Acceptance:

- Fresh install, migration, upgrade, backup/export, ephemeral mode, corruption
  recovery, and uninstall-data documentation tests. Migration cases include
  rollback on interruption, concurrent migrator serialization, newer-schema
  refusal, verified backup restore, and idempotent retry.
- Existing 0.1.0 commands and all current tests remain compatible.
- No source bytes persist unless the user chooses a workspace retention policy.

## Phase 2 — Provider and capability routing

Deliverables:

- Provider protocol covering Ollama, deterministic local, and explicit
  OpenAI-compatible endpoints.
- The first remote dialect is OpenAI Chat Completions JSON/streaming. Endpoint
  normalization accepts a configured `/v1` base and constructs
  `/chat/completions`; redirects are disabled. Typed errors cover 401/403, 404,
  408, 429 with bounded `Retry-After`, 5xx, TLS, timeout, disconnect, truncated
  SSE, invalid JSON/schema, oversized response, and cancellation with redacted
  diagnostics.
- Capability profiles: tiny (2B–4B), balanced (9B–12B), quality (27B–35B+),
  and remote API, based on measured capabilities rather than name alone.
- On-device benchmark/doctor: context window, JSON adherence, tool/schema
  reliability, prefill, generation rate, memory footprint, and warmup status.
- Stage router that chooses prompts, chunk size, retry strategy, and model by
  capability. Tiny models use shorter constrained prompts and more
  deterministic post-validation.
- Provider settings UI with explicit local/remote boundary and secret-reference
  handling.

Acceptance:

- Fake-provider matrix covers 2B, 4B, 12B, large local, missing, malformed,
  slow, and remote profiles.
- The labeled tiny-model fixture must render all seven headers, retain at least
  7 of 8 critical facts (deadline and out-of-scope fact mandatory), introduce
  zero forbidden identity/decision claims, keep evidence precision at 100% for
  any support edge, stay within budget, and emit a coherent tail. Merely non-
  empty output fails. Deterministic, larger, and API profiles use the same
  dimensions; no fabricated aggregate quality score is used.
- The phase updates README/SPEC privacy contracts and migration notes from
  loopback-only inference to explicit local-by-default provider selection.
- Remote requests are impossible until the user enables a remote profile.

## Phase 3 — Workspace, history, and import library

Deliverables:

- Workspaces with rename, archive, delete, search, tags, and recent activity.
- Import inbox supporting ChatGPT/Claude ZIP/JSON, paste, sample, and capsule
  bundle re-import.
- Conversation preview with participant/turn/time/token summaries and multi-
  select merge.
- Run history with resumable status, model chain, warnings, timing, token
  savings, source provenance, and version links.
- Portable `.handoff` ZIP bundle containing a versioned manifest, capsule
  versions, settings snapshot without secrets, and source/evidence material only
  when retention is enabled. Initial bundles are not encrypted and state that
  plainly before export.

Acceptance:

- Migration and CRUD concurrency tests, deletion/retention tests, bundle round
  trip, malformed/oversized bundle rejection, and search performance tests.
- Bundle tests cover traversal, absolute paths, symlinks, duplicate members,
  compression ratio, member count, and total expanded-size caps.
- The user can complete a run without creating a persistent workspace.

## Phase 4 — Capsule Studio and evidence

Deliverables:

- Split source/evidence/capsule Studio with synchronized section navigation.
- Evidence drawer showing which turns/findings support each generated section.
- Safe Markdown editor with section locks, autosave, undo/redo, validation, and
  rendered preview.
- Version timeline, duplicate, restore, compare, and side-by-side target framing
  for ChatGPT, Claude, Gemini, and generic.
- Quality checklist: unsupported identity/decision warnings, missing deadline or
  scope hints, unresolved open threads, and degradation explanation.
- Export Markdown, JSON, clipboard, `.handoff` bundle, and share-safe redacted
  copy.

Acceptance:

- Editor keyboard/a11y tests, evidence-link integrity, version restore, diff,
  redaction, unsafe Markdown/XSS, stale-write, and crash recovery tests.
- No model claim is presented as supported without a source reference or a
  visible “model-derived” label.

## Phase 5 — Liquid-glass application shell and onboarding

Deliverables:

- Modular static assets (`app.js`, `api.js`, `state.js`, `components.js`,
  `styles.css`) replacing the single-file prototype without adding a build step.
- Optical continuity chamber app shell: workspace rail, command palette,
  source-to-capsule flow, model lens, run inspector, and Studio.
- Material tokens for depth, blur, tint, edge light, shadows, contrast, focus,
  motion, and reduced-transparency fallback.
- Purposeful motion: handoff light path, stage transitions, pane focus, model
  warmup, and capsule completion. No continuous expensive blur/particle loop.
- Guided first run, sample workspace, empty/error/offline/remote-confirmation
  states, keyboard shortcuts, responsive tablet/mobile flows, high contrast,
  reduced motion, and screen-reader announcements.

First-run state contract:

1. Choose ephemeral versus retained workspace before importing source bytes.
2. Detect deterministic mode and Ollama availability without loading a model.
   Missing Ollama/models offers deterministic sample, local setup, or explicit
   remote-provider setup.
3. Remote setup shows the network boundary and requires confirmation; cancel
   saves no secret and returns to local choices.
4. Sample completion leads to import-your-own-work and Studio review/export.
5. Returning users see recent work only when retention is enabled; otherwise a
   clean ephemeral import state explains why history is absent.
6. Interrupted setup resumes at the last non-secret step; every branch has back,
   retry, and reset.

Acceptance:

- Real-browser desktop/mobile screenshots in one inspection round, one batched
  fix round, and one confirmation round only.
- WCAG 2.2 AA automated/mechanical checks plus keyboard and screen-reader tree
  review.
- Performance budgets: useful first paint <1s on local server, interaction
  response <100ms excluding inference, no layout shift, no retained upload
  buffers, and bounded visual effects.
- Impeccable detector passes or every remaining finding has an explicit verdict.

## Phase 6 — Observability, automation, and reliability

Deliverables:

- Run timeline with stage durations, throughput, substitutions, retries,
  cancellations, and resource samples.
- Local evaluation harness with labeled fixture expectations and quality reports
  by model profile. No invented single “quality score”; show dimensions.
- Queue and retry controls that respect one-model residency and persist safe job
  metadata across server restarts.
- Diagnostics bundle with redacted config/logs, never conversation contents or
  secrets unless explicitly included.
- Structured local logs with rotation and privacy filters.

Acceptance:

- Restart/recovery, queue fairness, cancellation, timeout, disk-full, corrupted
  state, log-redaction, and diagnostics-bundle tests.

## Phase 7 — Packaging and distribution

Deliverables:

- `pipx`/editable installation, versioned releases, macOS double-click launcher,
  Linux desktop entry, and Windows launcher script.
- Optional PWA manifest/service worker for installable chrome while all API/data
  stays on the local Python server. Offline shell must never cache conversation
  responses.
- `handoff start`, `stop`, `status`, `doctor`, `backup`, and `update` lifecycle
  commands with safe ownership and no force-kill behavior.
- Example provider profiles and hardware tuning wizard.

Acceptance:

- Clean-machine install matrix, paths with spaces, port conflict, stale PID,
  upgrade/rollback, uninstall, and no-store/service-worker privacy tests.

## Phase 8 — Portfolio and release finish

Deliverables:

- GitHub-ready README with architecture, demo GIF/video, screenshots, feature
  matrix, privacy model, performance table, model evaluation, and honest limits.
- `DESIGN.md` and Impeccable sidecar generated from the shipped UI.
- Contributor guide, issue templates, security policy, changelog, license audit,
  example data provenance, and release checklist.
- Final local-model performance report: prompts, roles, attempts, duration,
  adherence, defects found, repair passes, tests, and memory cleanup.

Acceptance:

- Full tests, security review, dependency/license scan, browser/device matrix,
  package install smoke, docs-link check, and clean checkout reproduction.
- Independent finish reviewer returns a passing verdict or the final report lists
  every open material finding without softening it.
- Every phase commit is local and push-ready. No remote is created or pushed
  without the user's explicit destination.

## Dispatch source of truth

These phase descriptions are not executor prompts. `TASKS.md` is the ordered
task DAG with allowed files, dependencies, exact acceptance, and rollback gates.
Executors receive one task ID at a time; no model is asked to “implement a
phase.”
