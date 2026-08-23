"""Stage→model routing, measured rates, budgets. All knobs in one place.

RATES are measured 2026-08-22 on M3 Pro 36GB, Ollama 0.32.15 (prefill on a
6K-token prompt / generation tok/s). They drive rate-derived deadlines so a
slow model with a long prompt gets minutes, not a 30s timeout — the failure
mode that kills local agent harnesses.
"""
from __future__ import annotations

from urllib.parse import urlsplit

# Preference lists: first entry is the pick, rest are substitution ladder
# (RAM tight / model missing → next entry). --fast moves the GGUF 35B to the
# front of synthesize: 583 tok/s prefill eats a long finding list faster.
STAGE_PREFS: dict[str, list[str]] = {
    "select": ["nomic-embed-text"],
    "extract": ["ornith:1.5-9b-mlx", "gemma4:12b-mlx", "ornith:1.5-35b-a3b-gguf"],
    "synthesize": [
        "muse-glimmer:30b-mlx",
        "ornith:1.5-35b-a3b-gguf",
        "gemma4:12b-mlx",
    ],
}
FAST_PREFS: dict[str, list[str]] = {
    **STAGE_PREFS,
    "synthesize": [
        "ornith:1.5-35b-a3b-gguf",
        "muse-glimmer:30b-mlx",
        "gemma4:12b-mlx",
    ],
}

# model -> (prefill_tok_s, gen_tok_s, resident_gb) — measured, advisory but
# load-bearing: deadlines are derived from these.
RATES: dict[str, tuple[float, float, float]] = {
    "nomic-embed-text": (2000.0, 0.0, 0.3),
    "ornith:1.5-9b-mlx": (346.0, 27.7, 5.1),
    "gemma4:12b-mlx": (198.0, 25.7, 7.0),
    "ornith:1.5-35b-a3b-gguf": (583.0, 37.4, 22.0),
    "muse-glimmer:30b-mlx": (95.0, 13.5, 21.0),
    "qwen3.8:27b-mlx": (95.0, 14.1, 18.0),
}

OLLAMA_URL = "http://127.0.0.1:11434"


def ollama_base_url(raw: str) -> str:
    """Return a normalized loopback Ollama URL or fail before network access."""
    raw = raw.strip()
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Ollama URL must be a valid loopback HTTP(S) URL") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError(
            "Ollama URL must use HTTP(S) on 127.0.0.1, localhost, or ::1"
        )
    host = f"[{parsed.hostname}]" if parsed.hostname == "::1" else parsed.hostname
    return f"{parsed.scheme}://{host}{f':{port}' if port is not None else ''}"

# Budgets / engine constants
CHUNK_TOKENS = 1200          # target chunk size for SELECT→EXTRACT
EXTRACT_BUDGET_TOKENS = 64000  # default total conversation tokens sent to EXTRACT
MAX_EXTRACT_BUDGET_TOKENS = 72000  # public CLI/UI safety ceiling
SYNTH_MAX_FINDINGS = 60
KEEP_CLEAR_GB = 4.0          # RAM governor clearance before a big-model stage
SYNTH_OUT_MAX_CHARS = 3200   # capsule body ceiling before hard trim
PORT = 8799
DEADLINE_MARGIN = 1.5        # deadline = est_time * margin + 60s floor
MIN_DEADLINE_S = 60.0        # patchable in loopback stall tests

TARGETS = ("chatgpt", "claude", "gemini", "generic")


def deadline_s(model: str, prompt_chars: int, out_chars: int = 4000) -> float:
    """Rate-derived deadline: how long this call may take before we call it
    stalled. Prompt chars -> prefill time, out chars -> generation time."""
    pre, gen, _ = RATES.get(model, (150.0, 20.0, 8.0))
    est = (prompt_chars / 3.6) / max(pre, 1) + (out_chars / 3.6) / max(gen, 1)
    return max(est * DEADLINE_MARGIN, MIN_DEADLINE_S)
