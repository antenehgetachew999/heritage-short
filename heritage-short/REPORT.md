# Heritage Short — Project Report

## 1. What We Set Out to Make and For Whom

We built **Heritage Short**, a local-first, reproducible short-film studio in code, together with a 60-second historical short film: ***Adwa: The Victory That Defended Freedom*** (`storyboard.json`, built end to end with `make film`, narrated in Amharic with burned-in English subtitles and an AI-disclosure end card, exported in both `9:16` vertical and `16:9` horizontal MP4 formats).

- **Target audience:** Ethiopian families, diaspora youth, and international viewers interested in late-19th-century Ethiopian history, watching on mobile phones (`9:16`) and desktop/TV (`16:9`).
- **Creative intent:** Convey pride, unity, and historical dignity around the March 1, 1896 Battle of Adwa without graphic violence, anachronisms, or unverified likenesses of living people (see [DESIGN.md](DESIGN.md) and [ETHICS.md](ETHICS.md)).
- **Engineering intent:** Ensure any stranger can clone the repository, validate `storyboard.json` against `schema/storyboard.schema.json`, and regenerate the film—or change a single shot/music selection and regenerate only the affected DAG branch—with full logging in `runs.jsonl` and zero leaked secrets.

---

## 2. What We Learned From Our Audience

- **Early prototype / Radio cut (Muhammed, Nuhamin, Elyas):** Tested during Phase 1 with `mock` providers enabled to verify the workflow structure independently of model quality. All three reviewers rated the mock output poorly across every dimension (synthetic audio and placeholder visuals), confirming that mock outputs only validate pipeline mechanics and prompting the move to the full 6-shot Adwa storyboard (`storyboard.json`) with real local models.
- **Near-final cut (Muhammed, Nuhamin, Elyas):** Tested on the `storyboard.json` export rendered with real local models (`facebook/mms-tts-amh`, SD 1.5, FFmpeg cinematic motion, bundled CC0 music). All three reviewers loved the near-final cut overall (story arc, Amharic narration, subtitles, and music balance). Their main critique was that character faces in the video shots could be improved—an expected limitation of local 512×512 SD 1.5 that higher-tier/paid image and I2V models (e.g., `fal-ai/wan-i2v`) are expected to address.
- **Playback-driven improvements already verified in code:**
  - Watching the exported `Adwa` MP4s revealed that narration ended at `34.45s` while the 60s video continued silently; we implemented `_pad_wav_to_duration()` in `export_final.py` so each shot's narration and subtitle align to its 10s visual slot while background music swells in the gaps.
  - Subtitles initially covered most of the frame due to `libass` `PlayResY=288` scaling; rescaling `FontSize` (`9` for `9:16`, `12` for `16:9`) made captions clean and legible.
  - Raising default `HERITAGE_SHORT_MUSIC_VOLUME` from `0.15` to `0.35` and softening `sidechaincompress` (`ratio=4`, `release=350ms`) made the underscore audible both under voiceover and between shots.

---

## 3. The Hardest Problem and How We Solved It

The hardest challenge was **orchestrating heterogeneous local models and FFmpeg stages reliably around a single deterministic contract** (`storyboard.json`), where failures surfaced across language, vision, and media-filter boundaries rather than simple Python exceptions:

1. **Amharic TTS (`facebook/mms-tts-amh`) silent failures:** All 6 `generate_narration` tasks failed on Ethiopic script until we identified the missing `uroman` Romanizer dependency (`uroman>=1.3.1` added to `[project.optional-dependencies].local-tts`).
2. **SD 1.5 black keyframes (`safety_checker`) and 77-token CLIP truncation:** Long historical battle prompts (`216+` tokens) were truncated by CLIP and triggered false-positive NSFW black frames on 3 shots. Shortening `global_style`, `characters`, and `image_prompt` below 77 tokens and focusing on landscapes, imperial robes, banners, and the Adwa Memorial resolved both truncation and false positives.
3. **FFmpeg `zoompan` jitter & `libass` subtitle scaling:** Integer-pixel crop snapping in `zoompan` caused shimmer during slow zooms, fixed via `4×` Lanczos supersampling before `zoompan`; `libass` `PlayResY=288` virtual coordinates caused `FontSize=42` to render ~280 px tall, fixed by scaling style coordinates to `288`-space.
4. **Preventing wasted recomputation across failures:** Stage-scoped SHA-256 task fingerprinting (`WorkflowDagBuilder` + `WorkflowCacheStore`) meant that once keyframes, videos, music, or Amharic narrations succeeded, downstream fixes in `export-final` reused all `18`–`30` upstream cached artifacts in seconds without re-running SD 1.5 or TTS (documented in [FAILURES.md](FAILURES.md) and [EXPERIMENTS.md](EXPERIMENTS.md)).

---

## 4. Suggested Practices: What Beat Our Instinct vs. What Did Not

- **Practice that beat our instinct — Strict JSON contract + stage-scoped content-addressed caching (`storyboard.json` + `WorkflowCacheStore`):**
  - *Initial instinct:* Write a simpler linear script (`film.py`) that runs stages sequentially in a temp folder and overwrites outputs.
  - *Why the practice won:* Building the DAG with stage-scoped SHA-256 fingerprints (`prepare_reference_sheet`, `generate_keyframe`, `generate_motion_video`, `generate_narration`, `build_subtitle_timing`, `select_music_candidate`, `assemble_final`) saved hours during iteration—every time we adjusted subtitle wrapping, `libass` font sizing, audio ducking, or narration padding, `export-final` reused all cached SD 1.5 keyframes (~9.8 min cold) and Amharic TTS segments (~1 min) automatically.
- **Practice that did not fit directly without adaptation — Using raw pixel-height `FontSize` with FFmpeg `subtitles` + high `ratio=8` sidechain ducking as a one-size-fits-all recipe:**
  - *What happened:* Passing target pixel font sizes (`39`–`42`) to FFmpeg's `subtitles=...:force_style=...` without accounting for `libass`'s default `PlayResY=288` produced ~280 px subtitles, and `sidechaincompress` with `ratio=8` + `0.15` volume made our `-10.5 dBFS` bundled CC0 loops virtually silent. Both required empirical inspection of the rendered MP4 and tuning (`FontSize=9`/`12`, `music_volume=0.35`, `ratio=4`).

---

## 5. Raising the Ceiling (Work Beyond the Floor)

1. **Extra Language (Amharic):** Wired `facebook/mms-tts-amh` + `uroman` alongside English `hexgrad/Kokoro-82M` and validated an end-to-end 60s Amharic-narrated, English-subtitled export (`storyboard.json`).
2. **Blinded Comparative Benchmark (`Phase 4`):** Implemented `benchmark-run`, `benchmark-review`, and `benchmark-report` generating anonymized `option_A`/`option_B` review packs separated from `blind_key.json` and `operational_metrics.json`, enforcing a `>= 5` human reviewer gate.
3. **Tool for Others (`Phase 5` MCP Server):** Exposed `validate_storyboard`, `plan_film`, `generate_shot`, `run_film`, and `get_run_status` over local stdio MCP (`heritage-short mcp`) with workspace/symlink confinement, approval-gate enforcement, and secret redaction—verified against real `mcp-1.12.4` stdio handshakes while keeping core CLI isolated.
4. **Tool for Family (`Phase 6` Local Web Studio):** Built an optional FastAPI/Uvicorn studio (`heritage-short web`, `127.0.0.1:8000`) for non-technical story submission, storyboard review/editing, explicit draft approval, pre-run cost estimates, bounded background job execution, and MP4 preview.
5. **CPU-Only Offline Demo Providers:** Added `LocalCinematicVideoGenerator` (4× Lanczos supersampled FFmpeg camera motions) and `LocalBundledMusicGenerator` (4 CC0-1.0 loops + `LICENSE_MANIFEST.json`) plus `LocalProceduralMusicGenerator` (pure-Python synth + Standard MIDI) so the entire pipeline runs locally at `$0.00` without GPU or API keys, while preserving `fal-ai/wan-i2v` and `fal-ai/ace-step` adapters.

---

## 6. Measured Costs & Validation

- **Local cold run (`storyboard.json`, 6 shots / 60s):** `32` `model_call` events logged in `runs.jsonl` (`run_ceaa9647b79441bb838cd721c61d91d7`, `$0.00` cash cost, `0` GPU minutes, mastered at `-14.22 LUFS` / `-3.0 dBTP`); warm-cache re-exports complete in seconds (see [COSTS.md](COSTS.md)).
- **Hosted list-price equivalent (`fal.ai`):** `~$1.24` (`480p` Wan 2.1 + ACE-Step) to `~$3.04` (`720p >81f` Wan 2.1 + ACE-Step).
- **Automated quality checks:** `216 passed` (`pytest`), `ruff check src tests` clean, `mypy src` clean across `87` source files.

---

## 7. What We Would Build Next

1. **Real LLM storyboard drafting adapter:** Replace `MockStoryboardGenerator` behind `StoryboardGeneratorPort` with a structured-output LLM adapter (with bounded repair and existing `approve-draft` human gate).
2. **Per-shot dynamic pacing option:** Allow `export-final` to optionally trim or extend shot video duration to `narration_duration + breath_sec` when tight pacing is preferred over fixed `intended_duration_sec` slots.
3. **Live multi-provider benchmark & human review session:** Execute `benchmark-run` comparing local SD 1.5 / FFmpeg / bundled music against hosted `fal-ai/wan-i2v` and `fal-ai/ace-step` and collect `>= 5` blinded human reviews.
