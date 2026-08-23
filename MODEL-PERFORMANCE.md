# Local Model Performance Record

Failures are retained because instruction adherence and transport behavior are
part of the product evidence. No aggregate quality score is claimed.

| Date | Task | Model / route | Input | Runtime evidence | Result | Adherence / finding | Cleanup |
|---|---|---|---|---|---|---|---|
| 2026-08-22 | Architecture artifacts A1 | Ornith 1.5 35B / LOC Claude | broad three-file brief | prefill 608 tok/s; boot estimate 42s; wall >10m | failed | repeated reasoning `max_tokens`; no file | graceful unload; +22.3 GiB; zero runners |
| 2026-08-22 | PRODUCT.md A2 | Ornith 1.5 35B / LOC Claude | four-doc bounded brief | prefill 608 tok/s; wall 214.58s | failed | read, ignored write, asked what to do; misstated Git history | graceful unload; +22.9 GiB; zero runners |
| 2026-08-22 | PRODUCT.md A3 | Qwen 3.8 27B / LOC Claude `--allow-slow` | minimal imperative brief | prefill 96 tok/s; boot estimate 268s; wall 771.97s | failed | warmup passed; no assistant/tool event | graceful unload; +21.8 GiB; zero runners |
| 2026-08-22 | Plan review A1 | Ornith 1.5 9B / LOC Claude | five docs | prefill 350 tok/s; boot estimate 73s; wall 578.99s | failed | read files; no final event for >5m | graceful unload; +8.7 GiB; zero runners |
| 2026-08-22 | Plan review A2 | Ornith 1.5 9B / direct Ollama | 6,610 prompt tokens; JSON; 1,800 cap | 88.43s; 348.28 prompt tok/s; 26.72 output tok/s | failed | ignored JSON envelope; visible deliberation truncated | `keep_alive:0`; zero runners |

Future rows use `ORCHESTRATION.md`'s full schema: model digest/version,
template version, input/output hashes and tokens, context, first event/write,
tests, fallback/degraded state, dimension results, repair count, and cleanup.

