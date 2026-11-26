# Heritage Short

Local-first, spec-driven AI short-film studio implementing a modular monolith with hexagonal (ports-and-adapters) boundaries and a dependency-aware DAG workflow engine.

## Quick start: one command builds the film

The film is defined entirely by [`storyboard.json`](storyboard.json) (*Adwa: The Victory That Defended Freedom*, Amharic narration with English subtitles), validated against [`schema/storyboard.schema.json`](schema/storyboard.schema.json) before every run.

```bash
git clone <this repo> && cd heritage-short
make setup-local   # Python 3.12 venv + local model support (MMS-TTS Amharic, SD 1.5); ffmpeg via imageio-ffmpeg
make film          # validate storyboard.json -> reference sheets -> keyframes -> motion -> music -> narration -> assemble 9:16 + 16:9
```

- **Output:** both MP4s plus `release_manifest.json` under `pipeline-data/` (paths are printed at the end of the run).
- **Cost:** `$0.00`. Everything runs locally; the first run downloads model weights (several GB) and the measured cold run took about 11.5 minutes on the author's Mac (see [COSTS.md](COSTS.md)).
- **Re-runs are incremental:** edit one shot's `image_prompt` or `narration_text` in `storyboard.json`, run `make film` again, and only that shot's tasks regenerate. Everything else is a cache hit.
- **Every model call is logged** to `runs.jsonl` as an `event: "model_call"` line (stage, shot, model, parameters, seed, latency, cost). Cache hits are logged as `workflow_task_cached` and produce no `model_call` line.
- **Quick check without model downloads:** `make setup && make demo` (mock speech/images, same DAG, seconds).
- **Radio cut (Phase 1 prototype):** `make radio-cut`.

Useful log queries:

```bash
grep '"model_call"' runs.jsonl | python3 -c "import sys,json; [print(d['stage'], d.get('shot_id'), d.get('model'), d.get('seed'), d['latency_ms']) for d in map(json.loads, sys.stdin)]"
```

## Current Implementation Status

### Implemented

- **Phase 0 — Foundation:** Packaging (`pyproject.toml`, pinned `requirements.txt` / `requirements-dev.txt`), JSON Schema (`schema/storyboard.schema.json`), Pydantic domain validation, `pydantic-settings` (`.env`) configuration, CLI foundation (`validate`, `plan`), filesystem run/artifact repositories, and append-only secret-redacting JSONL logging (`runs.jsonl`).
- **Phase 1A & 1B — Storyboard Drafting & Radio Cut:** Offline mocked storyboard draft generation (`generate-draft`), human approval gate (`approve-draft`), deterministic mock speech, optional local language-routed TTS (`facebook/mms-tts-amh` with `uroman` and `hexgrad/Kokoro-82M`), English SRT subtitle writer, and FFmpeg radio-cut assembly (`film`).
- **Phase 2 — DAG Workflow, Caching & Media Generation:** `WorkflowExecutor` (`graphlib.TopologicalSorter`) with SHA-256 task fingerprinting, immutable `WorkflowCacheStore`, bounded concurrency, exponential-backoff retries, resume (`--resume-run-id`), targeting (`--stage`, `--shot`, `--character`), `--force`, and invalidation. Includes SD 1.5 keyframes (`local`) with reference conditioning, motion video (`local` FFmpeg supersampled zoom/pan/static and `fal` `fal-ai/wan-i2v`), and instrumental music (`local` CC0 bundled tracks, `procedural` synth + MIDI, and `fal` `fal-ai/ace-step`) with candidate selection (`generate-music`, `list-music`, `select-music`).
- **Phase 3 — Mastering & Dual-Aspect Export (`export-final`):** Per-shot narration/subtitle alignment, two-pass `-14 LUFS` / `-1 dBTP` loudness mastering (configurable via `HERITAGE_SHORT_AUDIO_TARGET_LUFS`), broadcast subtitle linting, `16:9` + `9:16` MP4 rendering with end cards, and portable `release_manifest.json`.
- **Phase 4 — Benchmarking & Blinded Human Review:** `benchmark-run`, `benchmark-review`, and `benchmark-report` with anonymized review packs and separate operational metrics.
- **Phase 5 — Optional MCP Server (`heritage-short mcp`):** Local stdio Model Context Protocol server (`src/heritage_short/interfaces/mcp/server.py`) with workspace confinement and secret redaction.
- **Phase 6 — Optional Local Web Studio (`heritage-short web`):** Local-only FastAPI/Uvicorn UI (`http://127.0.0.1:8000`) for story intake, storyboard preview/editing, draft approval, planning/cost estimates, background runs, and media previews.

### Known Scope & Stubs

- **Storyboard drafting:** `generate-draft` uses `MockStoryboardGenerator` (no LLM adapter wired; author or edit `storyboard.json` directly for custom scripts).
- **Music `song` mode:** Only `instrumental` mode is supported.
- **Legacy CLI stubs:** `assemble` and `smoke-test` remain exit-code-2 stubs (use `film` and `export-final`).

## Requirements

- Python 3.12+
- `pip` + virtual environment

## Setup (development)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e .
pip install -r requirements-dev.txt
```

Optional feature extras (core CLI works without any of these installed):

```bash
pip install -e '.[local-tts]'    # Kokoro + MMS-TTS + uroman
pip install -e '.[local-image]'  # Stable Diffusion 1.5
pip install -e '.[mcp]'          # Optional stdio MCP server
pip install -e '.[web]'          # Optional local FastAPI/Uvicorn studio
```

Copy `.env.example` to `.env` (git-ignored) to configure providers, `FAL_KEY`, or runtime paths persistently:

```bash
cp .env.example .env
```

## Dependency reproducibility

- `pyproject.toml` is the canonical dependency declaration.
- `requirements.txt` and `requirements-dev.txt` are fully pinned (including transitive dependencies).

## CLI usage

For a quick 5-stage end-to-end walkthrough, see [CLI_DEMO_GUIDE.md](CLI_DEMO_GUIDE.md).

### All CLI Commands

| Command | Purpose |
|---|---|
| `heritage-short validate <storyboard>` | Validate storyboard JSON against schema and domain rules. |
| `heritage-short plan <storyboard> [--stage ...] [--shot ...] [--character ...] [--style-reference] [--force] [--resume-run-id <id>]` | Build deterministic DAG dry-run plan and cache hit/miss report. |
| `heritage-short generate-draft <story_input> [--language en]` | Generate an unapproved draft storyboard from a story prompt. |
| `heritage-short approve-draft <draft_storyboard_path>` | Mark a generated draft storyboard as human-approved. |
| `heritage-short generate-keyframes <storyboard> [--stage ...] [--shot ...] [--character ...] [--style-reference] [--force] [--resume-run-id <id>]` | Generate reference sheets and still keyframes. |
| `heritage-short generate-videos <storyboard> [--shot ...] [--force] [--resume-run-id <id>]` | Generate motion video clips from keyframes. |
| `heritage-short generate-music <storyboard> [--force] [--resume-run-id <id>]` | Generate instrumental music candidates and default selection. |
| `heritage-short list-music [storyboard]` | List persisted music candidates and active selection. |
| `heritage-short select-music <storyboard> <candidate_id> [--reason "..."]` | Persist an explicit music candidate selection. |
| `heritage-short film [storyboard] [--with-keyframes] [--with-videos] [--with-music] [--force-regen]` | Assemble playable `radio_cut.mp4` preview (enforces draft approval). |
| `heritage-short export-final [storyboard] [--force] [--resume-run-id <id>]` | Master audio (`-14 LUFS`) and export `16:9` + `9:16` MP4s (enforces draft approval). |
| `heritage-short benchmark-run [storyboard] [--stage ...] [--shot ...] [--seed 42]` | Run comparative benchmark and create blinded review pack. |
| `heritage-short benchmark-review <benchmark_id> --reviewer <id> --scenario <id> --prefer <option\|tie> --comment "..."` | Record a blinded human reviewer preference. |
| `heritage-short benchmark-report <benchmark_id> [--min-reviewers 5]` | Generate unblinded benchmark report and reviewer summary. |
| `heritage-short mcp` | Start the optional local stdio MCP server (`pip install -e '.[mcp]'`). |
| `heritage-short web [--host 127.0.0.1] [--port 8000]` | Start the optional local web studio (`pip install -e '.[web]'`). |
| `heritage-short assemble` | Legacy stub (exits `2`; use `film` or `export-final`). |
| `heritage-short smoke-test` | Legacy stub (exits `2`). |

Validate storyboard:

```bash
heritage-short validate storyboard.json
```

Build deterministic provider-free plan (with DAG cache hit/miss explanations):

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

Generate still-image keyframes (one shot, multiple shots, or all shots):

```bash
heritage-short generate-keyframes storyboard.json --shot shot_001
heritage-short generate-keyframes storyboard.json --shot shot_001 --shot shot_002
HERITAGE_SHORT_IMAGE_PROVIDER=local heritage-short generate-keyframes storyboard.json
```

Assemble a playable film using generated keyframes instead of black placeholder visuals:

```bash
heritage-short film storyboard.json --with-keyframes
```

Run the manual local SD 1.5 MPS smoke test (requires `pip install -e '.[local-image]'`):

```bash
HERITAGE_SHORT_IMAGE_PROVIDER=local .venv/bin/python scripts/smoke_test_local_image.py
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

## Verification

```bash
.venv/bin/pytest -q
.venv/bin/ruff check src tests
.venv/bin/mypy src
```

## Configuration

### Local TTS configuration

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

### Workflow execution configuration

- `HERITAGE_SHORT_WORKFLOW_MAX_CONCURRENCY` (default: `2`, must be `>= 1`)
- `HERITAGE_SHORT_WORKFLOW_RETRY_MAX_ATTEMPTS` (default: `3`, must be `>= 1`)
- `HERITAGE_SHORT_WORKFLOW_RETRY_BASE_DELAY_SEC` (default: `0.5`, must be `>= 0`)
- `HERITAGE_SHORT_WORKFLOW_RETRY_MAX_DELAY_SEC` (default: `30.0`, must be `>= 0`)

### Local image generation configuration

- `HERITAGE_SHORT_IMAGE_PROVIDER=mock|local` (default: `mock`)
- `HERITAGE_SHORT_IMAGE_MODEL_ID` (default: `stable-diffusion-v1-5/stable-diffusion-v1-5`)
- `HERITAGE_SHORT_IMAGE_MODEL_REVISION` (default: `451f4fe16113bff5a5d2269ed5ad43b0592e9a14`)
- `HERITAGE_SHORT_IMAGE_DEVICE=auto|mps|cpu` (default: `auto`, Apple Silicon M2 MPS with CPU fallback)
- `HERITAGE_SHORT_IMAGE_CACHE_DIR` (default: `pipeline-data/model-cache`)
- `HERITAGE_SHORT_IMAGE_WIDTH` (default: `512`, `>= 64` and multiple of `8`)
- `HERITAGE_SHORT_IMAGE_HEIGHT` (default: `512`, `>= 64` and multiple of `8`)
- `HERITAGE_SHORT_IMAGE_INFERENCE_STEPS` (default: `25`)
- `HERITAGE_SHORT_IMAGE_GUIDANCE_SCALE` (default: `7.5`)
- `HERITAGE_SHORT_IMAGE_DEFAULT_SEED` (default: `42`)
- `HERITAGE_SHORT_IMAGE_DEFAULT_NEGATIVE_PROMPT` (default: unset)

### Reference sheets and keyframe workflow

- `global.prepare_reference_sheet` generates a reusable style reference sheet (`style:global`) from `global_style.visual_style` and `global_style.continuity_notes`.
- Each character in `storyboard.characters` has an independent `character.<character_id>.prepare_reference_sheet` task (`character:<character_id>`).
- Shots resolve referenced characters via `shot.overrides.character_ids` (or `characters`) when specified, or whole-word matching of character `name`/`character_id` in shot descriptions/prompts.
- Changing one character invalidates only that character's reference sheet and shots referencing that character; changing `global_style` invalidates the style sheet and keyframes while keeping character sheets cached.
- **CLI commands:**
  - Generate reference sheets only: `heritage-short generate-keyframes storyboards/family_history_local_tts.json --stage prepare_reference_sheet`
  - Generate reference sheets and keyframes: `heritage-short generate-keyframes storyboards/family_history_local_tts.json`
  - Regenerate one character reference and affected shots: `heritage-short generate-keyframes storyboards/family_history_local_tts.json --character sara --force`
  - Inspect dry-run plan/cache decisions: `heritage-short plan storyboards/family_history_local_tts.json --character sara --force`
  - Resume interrupted run: `heritage-short generate-keyframes storyboards/family_history_local_tts.json --resume-run-id <run_id>`

### Music generation and candidate selection (mock instrumental baseline)

- `generate-music` runs `global.generate_music_candidates` (default `3` deterministic WAV candidates via `MockMusicGenerator`, configurable via `HERITAGE_SHORT_MUSIC_CANDIDATE_COUNT`) and `global.select_music_candidate` (defaults deterministically to the first valid candidate unless explicitly selected).
- `list-music` displays persisted candidates (`pipeline-data/music/<project_id>/candidates.json`) and the active selection.
- `select-music <storyboard> <candidate_id> [--reason "..."]` persists selection (`selection.json`) without regenerating candidate audio; downstream assembly invalidates automatically while candidates stay cached.
- `film <storyboard> --with-music` mixes the selected music beneath narration with trim/loop, volume (`HERITAGE_SHORT_MUSIC_VOLUME`, default `0.35`), fades (`HERITAGE_SHORT_MUSIC_FADE_IN_SEC`, `HERITAGE_SHORT_MUSIC_FADE_OUT_SEC`), and sidechain ducking.
- Supported `HERITAGE_SHORT_MUSIC_PROVIDER` values: `mock` (default synthetic WAV), `local` (bundled CC0-1.0 tracks), `procedural` (deterministic CPU synth + MIDI), or `fal` (`fal-ai/ace-step`). Only `instrumental` mode is supported.

### Final Dual-Aspect Export (Phase 3) & Benchmarking (Phase 4)

- **Mastered dual-aspect export (`16:9` + `9:16`):**
  ```bash
  heritage-short export-final tests/fixtures/storyboard_valid.json
  ```
- **Comparative benchmarking & blinded human review:**
  ```bash
  heritage-short benchmark-run tests/fixtures/storyboard_valid.json --stage generate_keyframe
  heritage-short benchmark-review <benchmark_id> --reviewer r1 --scenario <scenario_id> --prefer option_A --comment "Clear composition"
  heritage-short benchmark-report <benchmark_id>
  ```

### Optional MCP Server (Phase 5)

Heritage Short can optionally expose its core workflow over **Model Context Protocol (MCP)** using local **stdio** transport (`src/heritage_short/interfaces/mcp/server.py`). The core CLI and pipeline work without `mcp` installed.

- **Install optional MCP dependency:**
  ```bash
  pip install -e '.[mcp]'
  ```
- **Start MCP server (stdio):**
  ```bash
  heritage-short mcp
  # or:
  python -m heritage_short.interfaces.mcp.server
  ```
- **Exposed MCP tools:**
  1. `validate_storyboard` (`storyboard_path`) — schema + domain validation
  2. `plan_film` (`storyboard_path`) — deterministic workflow plan & cache dry-run
  3. `generate_shot` (`storyboard_path`, `shot_id`, `stage="generate_keyframe"|"generate_motion_video"`, `force=false`) — per-shot keyframe or motion video
  4. `run_film` (`storyboard_path`, `use_generated_keyframes=false`, `use_generated_videos=false`, `use_generated_music=false`, `final_export=false`) — radio cut or Phase 3 dual-aspect final export
  5. `get_run_status` (`run_id`) — read-only workflow/film run status
- **Example client configuration (stdio):**
  ```json
  {
    "mcpServers": {
      "heritage-short": {
        "command": ".venv/bin/heritage-short",
        "args": ["mcp"],
        "env": {
          "HERITAGE_SHORT_RUNTIME_DIR": "pipeline-data"
        }
      }
    }
  }
  ```
- **Security & limitations:** All file paths are confined to the workspace root (rejecting path traversal and null bytes), API keys (`FAL_KEY`, `HERITAGE_SHORT_VIDEO_API_KEY`, `HERITAGE_SHORT_MUSIC_API_KEY`) are redacted from tool responses and errors, and no arbitrary shell execution or network-listening server is exposed. Long-running tools execute off the asyncio event loop (`asyncio.to_thread`). Regular CLI usage (`heritage-short validate`, `plan`, `film`, `export-final`, etc.) requires no MCP installation.

### Optional Local Web Studio (Phase 6)

Heritage Short also includes an optional, local-only family-facing web studio (`src/heritage_short/interfaces/web/`) built on FastAPI and Uvicorn. The core CLI, pipeline, and MCP server continue working without web dependencies installed.

- **Install optional web dependencies:**
  ```bash
  pip install -e '.[web]'
  ```
- **Start the local web studio (binds to `127.0.0.1:8000` by default):**
  ```bash
  heritage-short web
  # or custom local port:
  heritage-short web --host 127.0.0.1 --port 8080
  ```
  Then open **http://127.0.0.1:8000** in your browser to submit a story draft, edit/validate/approve storyboards, preview the DAG plan and cost estimate, run `film` or `export-final` in the background, and play the exported MP4s.
- **Capabilities:** Submit a family story to generate a draft storyboard, browse/preview/edit/validate storyboards, explicitly approve drafts before generation, inspect the pre-run workflow plan and resource estimate, launch background film or Phase 3 dual-aspect final export runs, and preview generated media artifacts.
- **Security & guardrails:** Binds to `127.0.0.1` by default, enforces CSRF header verification (`X-Heritage-CSRF`) on mutating requests, limits story prompts (`10,000` chars) and storyboard payloads (`256 KB`), confines all reads/writes and media previews to permitted workspace/runtime directories, redacts API keys and host paths from error responses, and enforces the human draft-approval gate before generation. Regular CLI usage (`heritage-short validate`, `plan`, `film`, `export-final`, etc.) requires no web installation.

### Offline Cinematic Motion & Local Soundtrack Providers

Heritage Short includes CPU-only offline demo providers for **FR-04** and **FR-05** without GPU, model downloads, or API credentials (requires FFmpeg on `PATH`, `HERITAGE_SHORT_FFMPEG_BIN`, or the bundled `imageio-ffmpeg` binary):

- **Local Cinematic Video (`HERITAGE_SHORT_VIDEO_PROVIDER=local`):** Uses FFmpeg `zoompan`, aspect-preserving scale/crop, cosine easing, and optional fades (`HERITAGE_SHORT_VIDEO_FADE_DURATION_SEC`) supporting `zoom_in`, `zoom_out`, `pan_left`, `pan_right`, `pan_up`, `pan_down`, and `static` camera motions (`HERITAGE_SHORT_VIDEO_CAMERA_MOTION` optional override). Unlike AI image-to-video (`fal-ai/wan-i2v`), this produces deterministic 2D camera motion from still keyframes rather than synthesizing new object/character motion.
- **Local Bundled Soundtrack (`HERITAGE_SHORT_MUSIC_PROVIDER=local`):** Selects from four bundled **CC0-1.0** royalty-free instrumental loops (`cinematic_ambient`, `emotional_piano`, `documentary`, `calm_historical`) in `src/heritage_short/assets/music/` (documented in `LICENSE_MANIFEST.json`, no attribution required), matching duration via FFmpeg looping/trimming and fades.
- **Optional Procedural Soundtrack (`HERITAGE_SHORT_MUSIC_PROVIDER=procedural`):** Pure-Python deterministic synthesizer generating both Standard MIDI (`.mid`) and directly playable PCM `.wav` audio without requiring FluidSynth or a SoundFont.
- **Switch to hosted AI providers:** Set `HERITAGE_SHORT_VIDEO_PROVIDER=fal`, `HERITAGE_SHORT_MUSIC_PROVIDER=fal`, and `FAL_KEY=<your_key>`.
- **Run offline cinematic demo:**
  ```bash
  HERITAGE_SHORT_VIDEO_PROVIDER=local HERITAGE_SHORT_MUSIC_PROVIDER=local heritage-short export-final tests/fixtures/storyboard_valid.json
  ```

## Model licensing notes (important)

- `facebook/mms-tts-amh`: **CC-BY-NC 4.0** (non-commercial). Use is limited to non-commercial experimentation unless you obtain separate rights.
- `hexgrad/Kokoro-82M`: check the model card/repository license before distribution; do not assume unrestricted commercial rights.
- `stable-diffusion-v1-5/stable-diffusion-v1-5` (revision `451f4fe16113bff5a5d2269ed5ad43b0592e9a14`): **CreativeML OpenRAIL-M**. Review the license and its use-based restrictions before any commercial use; commercial licensing is not approved by this repository. Generated keyframes are AI-generated visual interpretations, not archival evidence.
- This project does not grant model redistribution or commercial rights.
- Full notes: [`docs/LOCAL_TTS_MODELS.md`](docs/LOCAL_TTS_MODELS.md) and [`docs/LOCAL_IMAGE_MODELS.md`](docs/LOCAL_IMAGE_MODELS.md).

## Hardware and storage notes

- Target platform: macOS.
- Local TTS supports CPU execution and optional Apple MPS acceleration when available.
- Do not preload both models unnecessarily; each model loads only when its language is synthesized.
- Ensure sufficient disk space for model cache and memory for inference workloads.
