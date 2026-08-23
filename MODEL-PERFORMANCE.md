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
| 2026-08-22 | P0.2 executor A1 | Gemma 4 12B `117d0d84cf2a` / LOC Claude, medium | bounded five-file execution packet; 138,603 input / 4,901 output tokens reported by Claude | prefill 206 tok/s; boot estimate 124s; stream TTFT 108.15s; wall 437.32s | failed | read/listed packet files but made no Edit/Write before the 180s no-progress cutoff | graceful PTY interrupt; busy-safe cooldown/unload; lease none; zero runners; 27.5 GiB free |
| 2026-08-22 | P0.2 executor A2 | Muse Glimmer 30B `ef32a55b4976` / LOC Claude, medium | short imperative five-file execution packet | prefill 96 tok/s; boot estimate 267s; rejected against 180s safety limit | blocked before Claude | correct safety refusal; no event/write/file | graceful warmup unload; lease none; zero runners; 26.0 GiB free |
| 2026-08-22 | P0.2 protocol smoke | Gemma 4 e2B `e98b54fe1913` / lifecycle-owned direct Ollama 0.32.15 | review-envelope fixture; prompt body retained only as SHA-256 metadata | repeated acceptance 6.4–15.1s including warmup; whole-response JSON fence normalized | passed | returned complete version-1 review envelope; no patch applied | `keep_alive:0` plus owned stop; lease none; zero runners; final 27.9 GiB free |
| 2026-08-22 | P0.3 Flow composition A1 | Gemma 4 12B `117d0d84cf2a` / lifecycle-owned direct Ollama | bounded two-file HTML/JSON patch envelope | wall 132.6s | failed | malformed multi-file patch envelope; no output applied | owned `keep_alive:0`; lease none; zero runners |
| 2026-08-22 | P0.3 Flow composition A2 | Gemma 4 12B `117d0d84cf2a` / lifecycle-owned direct Ollama | narrower HTML-only patch envelope | wall about 221s | failed | malformed patch envelope after retry; no output applied | owned `keep_alive:0`; lease none; zero runners |
| 2026-08-22 | P0.3 Flow composition A3 | Gemma 4 e4B `aa6f2058d5dc` / LOC Claude tool seat | single-study implementation packet | repository activity but no write for more than 180s | failed | no implementation write before bounded no-progress cutoff | graceful interrupt of owned seat; lease none; zero runners |
| 2026-08-22 | P0.3 composition review | Orchestrator fallback plus three independent read-only reviewers | three synthetic HTML/JSON studies and exact 1440×960 / 390×844 renders | renderer 9/9; full suite 155 passed + 106 subtests | passed after repair | Flow ranked first; Studio evidence/editor and Lens Run Inspector retained; synthetic provenance, factuality, semantics, and exact mobile viewport repaired | no model resident; no lease |

Future rows use `ORCHESTRATION.md`'s full schema: model digest/version,
template version, input/output hashes and tokens, context, first event/write,
tests, fallback/degraded state, dimension results, repair count, and cleanup.
