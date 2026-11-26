# Heritage Short — CLI Demo Guide (Local Offline Providers)

This short walkthrough demonstrates Heritage Short end-to-end using the **local offline providers** (`local` FFmpeg cinematic motion and `local` bundled CC0 soundtracks — zero API calls, no GPU, and no model downloads) and an **isolated demo directory** so existing project data is preserved.

## Isolated Demo Setup

From the `heritage-short` repository root, activate `.venv` and export the isolated runtime paths and local providers (or set the provider values in `.env`):

```bash
cd heritage-short          # if you are in the parent directory
source .venv/bin/activate
mkdir -p /tmp/heritage_demo
export HERITAGE_SHORT_RUNTIME_DIR=/tmp/heritage_demo/pipeline-data
export HERITAGE_SHORT_RUNS_JSONL=/tmp/heritage_demo/runs.jsonl
export HERITAGE_SHORT_VIDEO_PROVIDER=local
export HERITAGE_SHORT_MUSIC_PROVIDER=local   # or "procedural" for CPU synth + MIDI
```

---

## 1. Create and Approve a Story

Generate a storyboard draft from a plain-text memory, then explicitly approve it (required before film generation or final export):

```bash
heritage-short generate-draft "Grandmother baked warm bread in Addis Ababa as morning rain fell."
heritage-short approve-draft /tmp/heritage_demo/pipeline-data/drafts/<draft_id>/storyboard.json
```

- **What happens:** `generate-draft` creates a schema-valid draft storyboard and `draft_state.json` (`approved: false`). `approve-draft` records human approval (`approved: true`) so downstream generation is permitted.
- **Expected output:** `storyboard.json` and `draft_state.json` under `/tmp/heritage_demo/pipeline-data/drafts/<draft_id>/`, with `"approved": true` printed by `approve-draft`.

---

## 2. Plan the Film

Build a deterministic DAG execution plan without calling any media providers:

```bash
heritage-short plan /tmp/heritage_demo/pipeline-data/drafts/<draft_id>/storyboard.json
```

- **What happens:** Validates the storyboard, constructs the stage/shot DAG, computes content-addressed fingerprints, and reports cache hits vs. misses with zero provider calls (`"provider_calls": 0`).
- **Expected output:** JSON plan summary plus `manifest.json` and `planned_artifacts.json` under `/tmp/heritage_demo/pipeline-data/runs/<plan_id>/`.

---

## 3. Generate the Required Assets

Generate still keyframes, FFmpeg cinematic motion videos (`zoom_in`, `pan_right`, etc.), and bundled CC0 instrumental soundtrack candidates:

```bash
STORY=/tmp/heritage_demo/pipeline-data/drafts/<draft_id>/storyboard.json

heritage-short generate-keyframes "$STORY"
heritage-short generate-videos "$STORY"
heritage-short generate-music "$STORY"
```

- **What happens:** `generate-keyframes` creates still keyframes, `generate-videos` renders smooth 2D FFmpeg camera motion (`local-ffmpeg`), and `generate-music` selects and prepares duration-matched CC0-1.0 tracks (`local-bundled`, or `local-procedural` if `HERITAGE_SHORT_MUSIC_PROVIDER=procedural`). Narration audio (`.wav`) and English subtitles (`english.srt`) are generated automatically during assembly/export in Stage 4.
- **Expected output:**
  - Keyframes & reference sheet: `.png` files in `/tmp/heritage_demo/pipeline-data/cache/artifacts/`
  - Motion clips: `.mp4` files in `/tmp/heritage_demo/pipeline-data/cache/artifacts/`
  - Music candidates & default selection (`cand_01`): `.wav` files in `/tmp/heritage_demo/pipeline-data/cache/artifacts/` and `candidates.json` under `/tmp/heritage_demo/pipeline-data/music/<project_id>/`

---

## 4. Assemble the Film and Produce Final Exports

Assemble a playable radio-cut preview using the generated assets, then produce mastered dual-aspect (`16:9` and `9:16`) final exports:

```bash
# Playable preview assembly using generated keyframes, videos, and music
heritage-short film "$STORY" --with-keyframes --with-videos --with-music

# Mastered dual-aspect final release (enforces <= 42 chars/line, <= 20 CPS subtitles)
heritage-short export-final tests/fixtures/storyboard_valid.json
```

*(Note: `export-final` enforces strict broadcast subtitle linting (`max 42 chars/line`, `max 20 CPS`), so the example above uses the export-ready fixture `tests/fixtures/storyboard_valid.json` unless you shorten/wrap `narration_text` in your draft.)*

- **What happens:** `film` synthesizes mock narration, writes `english.srt`, mixes ducked background music, and renders `radio_cut.mp4`. `export-final` runs the full DAG through two-pass loudness mastering (`-14 LUFS` target, `-1 dBTP` ceiling), subtitle linting, and dual-format MP4 encoding.
- **Expected output:**
  - Preview: `radio_cut.mp4`, `english.srt`, `manifest.json`, and `run_summary.json` under `/tmp/heritage_demo/pipeline-data/runs/<run_id>/`
  - Final release: `final_16_9.mp4`, `final_9_16.mp4`, `narration_music_mastered.wav`, and `release_manifest.json` under `/tmp/heritage_demo/pipeline-data/cache/artifacts/global.assemble_final/<fingerprint>/`

---

## 5. Inspect Outputs and Demonstrate Cache Reuse

Verify persisted music state, re-plan to observe cache hits, and rerun `export-final` to see cached task reuse:

```bash
heritage-short list-music "$STORY"
heritage-short plan tests/fixtures/storyboard_valid.json
heritage-short export-final tests/fixtures/storyboard_valid.json
```

- **What happens:** `list-music` displays persisted candidates and the active selection. Re-running `plan` reports `"action": "reuse_cache"` (`"cache_status": "hit"`), and re-running `export-final` reuses cached upstream artifacts instead of regenerating them.
- **Expected output:** `plan` prints `"cache_hits": 13` (and `"cache_misses": 1` for the uncached `validate_storyboard` root task); `export-final` completes immediately with cached counts rather than re-running media generation.
