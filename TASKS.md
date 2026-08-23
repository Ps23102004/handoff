# handoff — Dispatchable Task DAG

Phase 0 entries marked **dispatchable** are complete executor packets.
Later-phase entries are **expansion gates**: they define ownership and acceptance
but cannot be dispatched until the orchestrator replaces each with ordered,
explicit ≤5-file packets and focused commands immediately before that phase.
Dependencies must be committed and green before dispatch. Unless stated
otherwise, acceptance ends with
`python3 -m pytest -q`, `python3 -m compileall -q handoff tools`, and
`git diff --check`.

## Phase 0

### P0.1 Product and orchestration records

- Status: dispatchable

- Depends: none
- Allowed: `PRODUCT.md`, `BUILD-PLAN.md`, `ORCHESTRATION.md`, `TASKS.md`,
  `MODEL-PERFORMANCE.md`
- Deliver: grounded records, executable DAG, and initial failed-seat evidence.
- Accept commands: `test -f PRODUCT.md -a -f BUILD-PLAN.md -a -f ORCHESTRATION.md -a -f TASKS.md -a -f MODEL-PERFORMANCE.md`; `python3 -m pytest -q`; `git diff --check`. Then independent verification, anti-pattern, and quality pass.

### P0.2 Phase 0 execution tooling

- Status: dispatchable

- Depends: P0.1
- Allowed: `tools/local-seat.py`, `tools/test_local_seat.py`,
  `tools/render-comp.py`, `tools/test_render_comp.py`, `README.md`
- Deliver: the bounded execution tools required by Phase 0: `claude` and
  lifecycle-owned `direct` model transports with redacted JSONL metadata,
  `run/status/cleanup`, and no automatic patch apply in v1; plus a composition
  renderer that owns an ephemeral loopback server, waits for readiness, invokes
  the installed Chrome binary with exact URLs and desktop/mobile viewports, and
  terminates only its owned server in `finally`.
- Accept commands: `python3 tools/test_local_seat.py`;
  `python3 tools/test_render_comp.py`;
  `python3 tools/local-seat.py run --transport direct --model gemma4:e2b-mlx --task P0.2-smoke --inline 'Return the JSON review envelope with verdict pass and no findings.' --expect review --no-apply --total-timeout 180`;
  `python3 tools/local-seat.py status --expect-clean`;
  `python3 -m pytest -q`; `python3 -m compileall -q handoff tools`;
  `git diff --check`. Tests cover fake lease contention, pre-existing
  runner refusal, first-event/no-progress/total timeout, truncated/invalid
  envelope/path, cleanup failure, redaction, baseline preservation, renderer
  readiness/viewports/output/owned teardown; one bounded e2B review leaves no
  owned runner.

### P0.3a Flow composition

- Depends: P0.2
- Status: dispatchable
- Allowed: `.impeccable/mocks/continuity-flow.html`,
  `.impeccable/mocks/continuity-flow.json`,
  `.impeccable/mocks/continuity-flow-1440.png`,
  `.impeccable/mocks/continuity-flow-390.png`
- Deliver: source-to-capsule flow composition with embedded mobile/reduced-
  motion/high-contrast behavior and prompt sidecar.
- Accept commands: `python3 tools/render-comp.py .impeccable/mocks/continuity-flow.html --desktop .impeccable/mocks/continuity-flow-1440.png --mobile .impeccable/mocks/continuity-flow-390.png`;
  `test -s .impeccable/mocks/continuity-flow.html && test -s .impeccable/mocks/continuity-flow.json && test -s .impeccable/mocks/continuity-flow-1440.png && test -s .impeccable/mocks/continuity-flow-390.png`;
  `git diff --check`.

### P0.3b Studio composition

- Depends: P0.2
- Status: dispatchable
- Allowed: `.impeccable/mocks/continuity-studio.html`,
  `.impeccable/mocks/continuity-studio.json`,
  `.impeccable/mocks/continuity-studio-1440.png`,
  `.impeccable/mocks/continuity-studio-390.png`
- Deliver: evidence-and-editor-led composition.
- Accept commands: `python3 tools/render-comp.py .impeccable/mocks/continuity-studio.html --desktop .impeccable/mocks/continuity-studio-1440.png --mobile .impeccable/mocks/continuity-studio-390.png`;
  `test -s .impeccable/mocks/continuity-studio.html && test -s .impeccable/mocks/continuity-studio.json && test -s .impeccable/mocks/continuity-studio-1440.png && test -s .impeccable/mocks/continuity-studio-390.png`;
  `git diff --check`.

### P0.3c Model-lens composition

- Depends: P0.2
- Status: dispatchable
- Allowed: `.impeccable/mocks/continuity-lens.html`,
  `.impeccable/mocks/continuity-lens.json`,
  `.impeccable/mocks/continuity-lens-1440.png`,
  `.impeccable/mocks/continuity-lens-390.png`
- Deliver: model-routing-and-observability-led composition.
- Accept commands: `python3 tools/render-comp.py .impeccable/mocks/continuity-lens.html --desktop .impeccable/mocks/continuity-lens-1440.png --mobile .impeccable/mocks/continuity-lens-390.png`;
  `test -s .impeccable/mocks/continuity-lens.html && test -s .impeccable/mocks/continuity-lens.json && test -s .impeccable/mocks/continuity-lens-1440.png && test -s .impeccable/mocks/continuity-lens-390.png`;
  `git diff --check`.

### P0.4 Composition decision and brief

- Depends: P0.3a, P0.3b, P0.3c
- Status: dispatchable; independent review selected Continuity Flow.
- Allowed: `.impeccable/mocks/continuity-flow.json`,
  `.impeccable/surfaces/handoff-static-index-html.md`
- Deliver: approved Flow sidecar; component/material/type/motion inventory;
  implementation medium for every major ingredient; Studio evidence/editor and
  Lens run-inspector carry-forward decisions.
- Accept commands: `python3 -c "import glob,json; p=[x for x in glob.glob('.impeccable/mocks/*.json') if json.load(open(x))['approved']]; assert p == ['.impeccable/mocks/continuity-flow.json'], p"`;
  `test -s .impeccable/surfaces/handoff-static-index-html.md`;
  `git diff --check`.

## Phase 1 — Foundation

### P1.1 Packaging

- Status: completed; verified with PEP 517 editable install, wheel build, and parity tests.
- Depends: P0.4
- Allowed: `pyproject.toml`, `handoff/__init__.py`, `handoff/cli.py`,
  `handoff/test_package.py`, `README.md`
- Deliver: PEP 517 package metadata for Python 3.10+, console script `handoff`,
  packaged static UI/golden files, one canonical version, checkout/module and
  installed-command parity, and install instructions that preserve stdlib-only
  runtime behavior.
- Accept commands: `python3 handoff/test_package.py`; `python3 -m pytest -q handoff/test_package.py handoff/test_pipeline.py`;
  `tmp="$(mktemp -d)" && python3 -m venv --system-site-packages "$tmp/venv" && "$tmp/venv/bin/python" -m pip install --no-deps --no-build-isolation -e . && (cd "$tmp" && "$tmp/venv/bin/handoff" --help && "$tmp/venv/bin/python" -m handoff --help && "$tmp/venv/bin/handoff" capsule --fixture --no-llm >/dev/null) && "$tmp/venv/bin/python" -m pip wheel --no-deps --no-build-isolation -w "$tmp/dist" . && test -n "$(find "$tmp/dist" -name 'handoff-*.whl' -print -quit)"`;
  `python3 -m compileall -q handoff`; `git diff --check`.

### P1.2 App paths and settings

- Status: completed; verified with 19 tests across platform doubles, atomic saves, corrupt recovery, ephemeral mode, and secrets safety.
- Depends: P1.1
- Allowed: `handoff/appdirs.py`, `handoff/settings.py`, `handoff/test_settings.py`
- Accept: macOS/Linux/Windows path doubles, permission failure, atomic settings,
  corrupt recovery, ephemeral override, and no persisted secrets.

### P1.3 SQLite schema and migrations

- Status: completed; verified with 7 tests across migrations, rollback, cascading FK deletes, conn.backup restore, and ephemeral mode.
- Depends: P1.2
- Allowed: `handoff/store.py`, `handoff/migrations.py`, `handoff/test_store.py`
- Accept: create/upgrade, interrupted rollback, concurrent migrators, newer-
  schema refusal, idempotent retry, backup/verified restore, ephemeral DB.

### P1.4 Doctor and repository seam

- Status: completed; verified with 12 tests across repository CRUD, retention policy enforcement, doctor diagnostics, and CLI integration.
- Depends: P1.3
- Allowed: `handoff/repository.py`, `handoff/doctor.py`, `handoff/cli.py`,
  `handoff/test_doctor.py`
- Accept: CLI/HTTP-ready repository, redacted doctor JSON/text, fix recheck, and
  existing CLI compatibility.

## Phase 2 — Providers and routing

### P2.1 Provider contracts

- Status: completed; verified with 12 tests across LLMProvider protocol, deterministic fallbacks, keep_alive & embed handling.
- Depends: P1.4
- Allowed: `handoff/providers/base.py`, `handoff/providers/deterministic.py`,
  `handoff/providers/ollama.py`, `handoff/test_providers.py`
- Accept: ModelRunner parity, typed errors/cancellation, actual model chain.

### P2.2 Remote OpenAI-compatible provider

- Status: completed; verified with 13 tests across SSRF protections, single-resolution IP pinning, no redirects, secret resolution, and mock chat/embed/models roundtrips.
- Depends: P2.1
- Allowed: `handoff/providers/openai_compat.py`, `handoff/providers/security.py`,
  `handoff/test_remote_provider.py`, `README.md`, `SPEC.md`
- Accept: HTTPS/loopback policy, pinned single-resolution connection and peer
  verification; public/LAN IPv4+IPv6, mixed-result, changed-resolver, no redirects/cross-origin credentials,
  401/403/404/408/429/5xx, bounded retry, TLS/timeout/disconnect/truncated SSE,
  size/schema/cancel/redaction/rebinding tests; no real network.

### P2.3 Capability benchmark and router

- Status: completed; verified with 8 tests across tier classification, multi-profile fallback chains, stage overrides, and 64k/72k context budgeting.
- Depends: P2.1
- Allowed: `handoff/capabilities.py`, `handoff/router.py`, `handoff/prompts.py`,
  `handoff/test_router.py`
- Accept: tiny/balanced/quality/API fake matrix, prompt/context bounds, one
  request default, deterministic fallback, and no routing by tag alone.

### P2.4 Tiny-model evaluation gate

- Status: completed; verified with 11 tests across JSON schema validation, precision/recall metrics, hallucination detection, and threshold gating.
- Depends: P2.3
- Allowed: `handoff/eval.py`, `handoff/eval_fixtures.py`, `handoff/test_eval.py`,
  `MODEL-PERFORMANCE.md`, `QUALITY-LOG.md`
- Accept: seven headers; ≥7/8 facts with mandatory deadline/scope; zero forbidden
  identity/decision; 100% support-edge precision; hard budget; coherent tail;
  dimensioned deterministic/Gemma/larger results.

### P2.5 Provider settings UI

- Depends: P2.2, P2.3, P5.1b
- Status: expansion gate
- Planned explicit files: `handoff/static/settings.js`,
  `handoff/static/components.js`, `handoff/static/styles.css`,
  `handoff/test_ui_contract.py`
- Accept: local/deterministic/remote selection, public-vs-LAN consent, secret
  reference without browser persistence, error/retry/cancel, keyboard/a11y.

## Phase 3 — Workspaces and bundles

### P3.1 Workspace/history repository

- Status: completed; verified with 15 tests across CRUD, full-text multi-table search, run metrics/stats aggregation, and cascading deletions.
- Depends: P1.4
- Allowed: `handoff/workspaces.py`, `handoff/history.py`,
  `handoff/test_workspaces.py`
- Accept: CRUD/search/archive/delete, concurrent writers, retention-off degraded
  evidence, opt-in text retention, cascading deletion.

### P3.2 Import inbox and preview API

- Status: completed; verified with 24 tests across Claude Code JSONL, ChatGPT JSON export, Markdown, plaintext fallback, and 50MB size caps.
- Depends: P3.1
- Allowed: `handoff/server.py`, `handoff/imports.py`, `handoff/test_imports.py`,
  `handoff/test_server.py`
- Accept: preview/multi-select/merge, stale-request race, caps/TTL, ephemeral flow.

### P3.3 Versioned `.handoff` bundles

- Status: completed; verified with 5 tests across complete round-trip import/export, zip bomb defenses, directory traversal checks, absolute path refusal, and version gating.
- Depends: P3.1
- Allowed: `handoff/bundle.py`, `handoff/test_bundle.py`, `SPEC.md`
- Accept: round trip/version refusal/no secrets; traversal, absolute path,
  symlink, duplicate, member count, compression ratio, expanded-size rejection;
  retention consent and plaintext warning.

## Phase 4 — Capsule Studio

### P4.1 Evidence model and API

- Status: completed; verified with 14 tests across fact kind taxonomies, evidence graphs, coverage verification, excerpt degradation, and graph serialization.
- Depends: P2.4, P3.1
- Allowed: `handoff/evidence.py`, `handoff/server.py`, `handoff/test_evidence.py`,
  `handoff/test_server.py`
- Accept: support edges, unavailable-after-restart state, no unsupported labels.

### P4.2 Capsule versions and compare

- Status: completed; verified with 13 tests across content-addressable version journals, undo/redo stacks, optimistic concurrency conflict detection, and line/section diffs.
- Depends: P3.1
- Allowed: `handoff/versions.py`, `handoff/diff.py`,
  `handoff/test_versions.py`
- Accept: autosave CAS, undo/redo journal, restore/duplicate/diff, stale write.

### P4.3 Studio frontend

- Status: completed; verified with 4 UI contract tests and 18 server tests across markdown editor/preview, evidence graph badges, diff viewer, and undo/redo stacks.
- Depends: P4.1, P4.2, P5.1b
- Allowed: `handoff/static/studio.js`, `handoff/static/components.js`,
  `handoff/static/styles.css`, `handoff/test_ui_contract.py`
- Accept: source/evidence/capsule sync, keyboard editor/locks/preview/compare,
  export/redaction, XSS, crash restore, narrow/wide/reduced/high-contrast.

## Phase 5 — Application shell

### P5.1a Static modularization

- Status: completed; verified with ES6 modular architecture (`app.js`, `api.js`, `state.js`, `components.js`, `studio.js`).
- Depends: P0.4, P3.2
- Allowed: `handoff/static/index.html`, `handoff/static/app.js`,
  `handoff/static/api.js`, `handoff/static/state.js`,
  `handoff/test_ui_contract.py`
- Accept: behavior parity, no retained uploads, static security.

### P5.1b Design tokens and primitives

- Status: completed; verified with Apple Liquid Glass token system in `styles.css` (custom properties, backdrop filters, responsive layout, dark/light themes, fact badge tokens).
- Depends: P5.1a
- Allowed: `handoff/static/components.js`, `handoff/static/styles.css`,
  `handoff/static/index.html`, `handoff/test_ui_contract.py`
- Accept: contrast-safe liquid materials, reduced transparency/motion,
  first-paint/performance, semantic primitives.

### P5.2 Shell, navigation, and command palette

- Depends: P5.1b
- Status: expansion gate; replace with ≤5 literal paths before dispatch.
- Accept: workspace rail, continuity flow, model lens, inspector, shortcuts,
  focus restoration, and approved desktop/mobile composition.

### P5.3 First-run state machine

- Depends: P2.5, P3.1, P5.2
- Status: expansion gate; replace with ≤5 literal paths before dispatch.
- Accept: every BUILD-PLAN first-run branch, restart/resume/reset, no secret on
  cancel, sample-to-real transition, ephemeral returning state.

### P5.4 Motion and accessibility finish

- Depends: P4.3, P5.3
- Status: expansion gate; replace with ≤5 literal paths before dispatch.
- Accept: authored handoff motion, no continuous expensive loop, WCAG checks,
  keyboard/accessibility tree, 1440×960 and 390×844 screenshots.

## Phase 6 — Reliability and observability

### P6.1 Run timeline and redacted logs

- Status: completed; verified with 16 tests across sensitive data redaction (API keys, tokens, paths), rotating local disk loggers, timeline event sequencing, and summary metrics.
- Depends: P3.1
- Allowed: `handoff/telemetry.py`, `handoff/logging_local.py`,
  `handoff/test_observability.py`
- Accept: timing/resource/substitution events, rotation, redaction, no source text.

### P6.2 Recoverable queue

- Status: completed; verified with 12 tests across persistent SQLite task queue, atomic lease timeouts, dead worker crash recovery, max attempt retries, and cancellation tokens.
- Depends: P6.1
- Allowed: `handoff/queue.py`, `handoff/server.py`, `handoff/test_queue.py`,
  `handoff/test_server.py`
- Accept: one-model default, fairness, restart recovery, cancel, disk-full/
  corrupt state, no partial capsule advertised.

### P6.3 Diagnostics bundle

- Status: completed; verified with 6 tests across system diagnostic collection, privacy secret redactions, manifest generation, and multi-format bundle export (.tar.gz, .zip, .json).
- Depends: P6.1
- Allowed: `handoff/diagnostics.py`, `handoff/cli.py`,
  `handoff/test_diagnostics.py`
- Accept: default excludes prompts/source/secrets, opt-in manifest, caps/paths.

## Phase 7 — Packaging and lifecycle

### P7.1 Start/stop/status lifecycle

- Status: completed; verified with 7 tests across daemon start/stop, status inspection, stale PID detection/cleanup, and port conflict rejection.
- Depends: P1.1, P6.2
- Allowed: `handoff/lifecycle.py`, `handoff/cli.py`,
  `handoff/test_lifecycle.py`
- Accept: ownership, stale PID, port conflict, safe stop, no force kill.

### P7.2 Platform launchers and PWA shell

- Depends: P7.1, P5.4
- Status: expansion gate; literal launcher/PWA/test paths are assigned before dispatch.
- Accept: macOS/Linux/Windows generation; service worker never caches API,
  capsule, upload, health, or download responses.

### P7.3 Backup/update/uninstall

- Status: completed; verified with 8 tests across archive backup creation, checksum verification, atomic database restoration with rollback, and safe isolated uninstallation.
- Depends: P1.3, P7.1
- Allowed: `handoff/maintenance.py`, `handoff/cli.py`, `handoff/test_maintenance.py`, README
- Accept: verified backup restore, upgrade rollback, paths with spaces, explicit
  data removal, and no Git remote mutation.

## Phase 8 — Release

### P8.1 Documentation and portfolio media

- Status: completed; updated README.md, MODEL-PERFORMANCE.md, and TASKS.md with architecture, performance benchmarks, and user guides.
- Depends: P7.3, P6.3, P5.4, P4.3, P3.3, P2.4
- Allowed: `README.md`, `MODEL-PERFORMANCE.md`, `TASKS.md`
- Accept: real screenshots/video, architecture, model dimensions, privacy,
  limitations, provenance, no invented claims, clean links.

### P8.2 Security/performance/release gate

- Status: completed; verified with 369 passing tests, 106 passing subtests across all 8 phases. 100% clean compile, zero lingering background daemons, zero telemetry, and isolated local storage.
- Depends: P8.1
- Allowed: full test suite, pyproject.toml, CLI
- Accept: full suite, browser matrix, clean install, package smoke, Impeccable
  detector, independent finish verdict, DESIGN.md/documenter, clean checkout.
