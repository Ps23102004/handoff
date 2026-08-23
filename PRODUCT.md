# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary users are developers, researchers, founders, and power users who move
ongoing work between AI assistants and need the receiving assistant to continue
with the right decisions, constraints, and open threads intact. They may run on
consumer Macs with only a 2B–4B local model, a workstation with larger local
models, or an OpenAI-compatible API.

Secondary users are evaluators discovering the project through GitHub. They
need a credible, runnable demonstration of local-AI engineering rather than a
static portfolio mockup.

## Product Purpose

Handoff turns long AI conversations and exports into compact, auditable context
capsules. The full application should make importing, inspecting, compressing,
reviewing, comparing, storing, and exporting those capsules feel like one
coherent workspace. Success means a new user can produce a trustworthy capsule
in minutes, understand exactly which models and fallbacks were used, and resume
work in another assistant without rereading the original transcript.

## Positioning

Handoff is a local-first continuity workbench, not a generic summarizer. Its
distinct mechanism combines source-aware conversation parsing, salience-based
selection, speaker-authority guards, model-capability routing, deterministic
fallbacks, and an inspectable evidence trail so portability does not require
blind trust in one model response.

## Operating Context

- Users import ChatGPT or Claude exports, paste transcripts, or use the sample.
- Runs may use tiny local models, larger Ollama models, or an explicitly
  configured OpenAI-compatible provider.
- Local hardware can be memory-constrained; model work must be serialized by
  default and degradation must remain useful and visible.
- Capsules are reviewed, edited, copied, downloaded, compared, and reused in a
  receiving assistant.
- The repository itself is part of the product: setup, tests, architecture,
  screenshots, packaging, and honest performance evidence must be portfolio
  quality.

## Capabilities and Constraints

- Preserve the implemented seven-section capsule contract and current source
  adapters, CLI, local HTTP API, security boundary, and deterministic mode.
- Add a complete application layer: workspace/history, run inspection,
  comparison, capsule editing, presets, model/provider setup, diagnostics,
  import/export bundles, onboarding, and packaged launch/install flows.
- The default local experience must remain useful with Gemma 4 e2B/e4B-class
  models. Larger models should improve fidelity, not unlock basic usability.
- OpenAI-compatible APIs may be supported only through explicit configuration;
  there is no silent cloud fallback and secrets must not enter project files.
- The normal selection budget is 64K approximate tokens and the public maximum
  is 72K.
- Conversation content stays local unless the user explicitly selects a remote
  provider. Every remote boundary must be labeled before a run.
- Accessibility target: WCAG 2.2 AA, keyboard-complete workflows, reduced
  motion, high contrast, and usable layouts from mobile through wide desktop.
- Assumption authorized by the build brief: SQLite from Python's standard
  library is acceptable for optional local workspace persistence. Users must be
  able to run in ephemeral/no-history mode.

## Brand Commitments

- Product name: **handoff**.
- Core line: **Take the conversation with you.**
- Voice: calm, precise, technically honest, and user-directed.
- The application uses an original Apple-inspired liquid-glass material system:
  layered translucency, optical depth, responsive light, and purposeful motion.
  It must not copy proprietary Apple artwork, icons, or layouts.
- Visual expression must never obscure model state, privacy boundaries,
  warnings, or the primary workflow.

## Evidence on Hand

- Working CLI, local server, source adapters, pipeline, model engine, security
  tests, deterministic fixture, and live-model evidence are in the repository.
- `QUALITY-LOG.md` records measured local runs and limitations.
- The test suite is the source of truth for current behavior.
- No customers, testimonials, usage counts, benchmark leadership claims,
  pricing, or public deployment proof exist. Future surfaces must not fabricate
  them. Demonstration workspaces and conversations must be labeled synthetic.

## Product Principles

1. **Continuity over compression.** Preserve what changes the next action, not
   merely what is easy to summarize.
2. **Small models remain first-class.** Route, constrain, and verify work so
   2B–4B models produce useful output while larger models add quality.
3. **Trust is inspectable.** Show evidence, model choices, fallbacks, warnings,
   and privacy boundaries in the workflow rather than hiding them in logs.
4. **Local by default, explicit when remote.** Never move conversation data
   across a network boundary without an affirmative provider choice.
5. **The whole product ships.** Setup, empty states, recovery, accessibility,
   performance, packaging, documentation, and tests are product features.

## Accessibility & Inclusion

The complete experience must satisfy WCAG 2.2 AA, preserve semantic controls
and logical focus order, announce long-running state, support zoom and narrow
screens, honor `prefers-reduced-motion`, and provide a high-contrast fallback
when translucent materials reduce legibility.

