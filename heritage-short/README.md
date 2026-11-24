# Heritage Short (Phase 1A + Phase 1B local TTS)

This repository implements:
- **Phase 1A** — Offline radio cut with mocked providers
- **Phase 1B** — Optional local TTS providers (no cloud APIs, no API keys)

## Requirements

- Python 3.12+
- pip + virtual environment

## Setup (development)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e .
pip install -r requirements-dev.txt
```

Optional local TTS dependencies:

```bash
pip install -e '.[local-tts]'
```

## Dependency reproducibility

- `pyproject.toml` is the canonical dependency declaration.
- `requirements.txt` and `requirements-dev.txt` are fully pinned (including transitive dependencies).
- These requirement files are synchronized from `pyproject.toml` using a resolver step and committed for reproducible installs.

## CLI usage

Validate storyboard:

```bash
heritage-short validate storyboard.json
```

Build deterministic provider-free plan:

```bash
heritage-short plan storyboard.json
```

Generate offline radio cut (no external API calls):

```bash
heritage-short film storyboard.json
```

Generate film with local language-routed TTS (model download on first use only):

```bash
HERITAGE_SHORT_SPEECH_PROVIDER=local heritage-short film storyboard.json
```

Generate and approve an offline storyboard draft:

```bash
heritage-short generate-draft "A short family memory"
heritage-short approve-draft pipeline-data/drafts/<draft_id>/storyboard.json
heritage-short film pipeline-data/drafts/<draft_id>/storyboard.json
```

Note: film generation enforces approval for generated drafts before execution.

## Validation contract (Phase 0)

- JSON Schema (`schema/storyboard.schema.json`) validates structural and type constraints.
- Domain validation enforces cross-item invariants, including duplicate `shot_id` rejection.

Note: standard JSON Schema cannot enforce uniqueness of a selected object property
across array items (for example `shots[*].shot_id`) without non-standard extensions.

## Verification

```bash
python -m pytest tests/unit -q
python -m pytest tests/integration -q
python -m pytest -q
ruff check .
mypy src
```

## Local TTS configuration

- `HERITAGE_SHORT_SPEECH_PROVIDER=mock|local` (default: `mock`)
- `HERITAGE_SHORT_LOCAL_TTS_AMHARIC_MODEL_ID` (default: `facebook/mms-tts-amh`)
- `HERITAGE_SHORT_LOCAL_TTS_ENGLISH_MODEL_ID` (default: `hexgrad/Kokoro-82M`)
- `HERITAGE_SHORT_LOCAL_TTS_CACHE_DIR` (default: `pipeline-data/model-cache`)
- `HERITAGE_SHORT_LOCAL_TTS_DEVICE=auto|cpu|mps` (default: `auto`, macOS-safe)

Behavior:
- No model download at startup, `validate`, or `plan`.
- Models download lazily on first `film` synthesis request in local mode.
- Downloaded files are cached under the configured cache dir.
- No narration text is written to logs by the TTS adapters.

## Model licensing notes (important)

- `facebook/mms-tts-amh`: **CC-BY-NC 4.0** (non-commercial). Use is limited to non-commercial experimentation unless you obtain separate rights.
- `hexgrad/Kokoro-82M`: check the model card/repository license before distribution; do not assume unrestricted commercial rights.
- This project does not grant model redistribution or commercial rights.
- Full notes: `docs/LOCAL_TTS_MODELS.md`.

## Hardware and storage notes

- Target platform: macOS.
- Local TTS supports CPU execution and optional Apple MPS acceleration when available.
- Do not preload both models unnecessarily; each model loads only when its language is synthesized.
- Ensure sufficient disk space for model cache and memory for inference workloads.

## Current scope

Included:
- packaging and dependency setup
- storyboard schema + representative storyboard
- domain models and validation
- configuration and secret-safe handling
- CLI commands (`validate`, `plan`, `film`)
- CLI commands for draft generation and approval (`generate-draft`, `approve-draft`)
- basic filesystem persistence for run manifests and planned artifacts
- structured JSONL logging
- offline mocked narration generation
- deterministic mocked storyboard draft generation
- English SRT subtitle generation
- placeholder visual and placeholder music generation
- FFmpeg-based offline radio-cut assembly
- unit/integration tests

Excluded:
- cloud TTS integrations (Azure/ElevenLabs/etc.)
- DAG execution/caching/invalidation/retries/resume
- Phase 2 visual generation pipeline
- MCP and web implementation
