# Heritage Short — Phase 2 End-to-End Acceptance Report

- **Acceptance Date:** 2026-11-25
- **Storyboard:** `storyboards/family_history_local_tts.json` (`project_id="family_history_local_tts_001"`, 4 shots, 1 character `sara`)
- **Acceptance Workspace:** `pipeline-data/acceptance/`
- **Primary Film Run ID:** `run_23b26f7c68a84a87a46066e7c4d26e55`
- **Final Rough-Cut Video:** `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/outputs/radio_cut.mp4`

## 1. Acceptance Decision

**PHASE 2 PARTIALLY ACCEPTED**

The deterministic/offline Phase 2 execution path succeeded end-to-end—covering workflow DAG orchestration, reference-sheet generation, keyframe generation, deterministic FFmpeg Ken Burns motion-video animation, standard-library PCM music candidate synthesis and selection, narration, English SRT subtitles, and rough-cut assembly—and produced a decodable rough-cut MP4. However, this offline acceptance run does **not** establish completion of the real AI provider requirements: real AI image-to-video generation (FR-04), real AI instrumental music generation (FR-05), and live hardware verification of `Reference-AdaIN` conditioning were not executed or remain unimplemented.

## 2. Verification Scope and Evidence Classification

1. **Executed and verified in the acceptance run:** CLI workflow execution in `pipeline-data/acceptance/` using configured offline/deterministic providers (`MockImageGenerator`, `MockVideoGenerator`, `MockMusicGenerator`, `MockSpeechGenerator`, and `BasicFfmpegRadioCutAssembler`), along with cache reuse, selective invalidation, music-selection switching, and `--force` per-shot regeneration.
2. **Verified only through automated tests:** Capabilities verified in `pytest` rather than a live CLI interruption or hardware exercise: interruption-and-resume recovery via `resume_run_id`, transient retry/backoff, stale music-selection rejection, mocked `Reference-AdaIN` UNet/VAE hook cleanup, and PCM RMS/peak/fade assertions.
3. **Implemented but not exercised with real providers:** `StableDiffusion15ImageGenerator` (including `Reference-AdaIN` conditioning mode) and `LocalSpeechGenerator`.
4. **Not implemented:** Real AI image-to-video generation (FR-04), real AI instrumental music generation (FR-05; e.g., `ACE-Step` remains an unevaluated/pending candidate under ADR-013/ADR-014), optional song mode (CE-02: lyrics/vocals/timed captions), and Phase 3 release features.

## 3. Environment and Provider Configuration

- **Python / OS:** Python `3.12.16`, macOS (portable offline/FFmpeg path; no GPU/MPS required for this acceptance run)
- **Image / Reference Sheets:** `MockImageGenerator` (`provider="mock"`, `model="mock-image-v1"`, `revision="offline"`)
- **Motion Video:** `MockVideoGenerator` (`provider="mock"`, `model="ffmpeg-ken-burns-v1"`), deterministic FFmpeg Ken Burns pan/zoom animation over still keyframes (**not** AI image-to-video generation)
- **Music:** `MockMusicGenerator` (`provider="mock"`, `model="mock-instrumental-synth-v1"`), standard-library PCM WAV synthesis (**not** AI instrumental music generation)
- **Narration:** `MockSpeechGenerator` (`provider="mock"`)
- **Assembly:** `BasicFfmpegRadioCutAssembler` (FFmpeg 7.1 via `imageio-ffmpeg`)

## 4. Acceptance Execution

```bash
export HERITAGE_SHORT_RUNTIME_DIR=pipeline-data/acceptance
export HERITAGE_SHORT_RUNS_JSONL=pipeline-data/acceptance/runs.jsonl

.venv/bin/heritage-short validate storyboards/family_history_local_tts.json
.venv/bin/heritage-short plan storyboards/family_history_local_tts.json
.venv/bin/heritage-short generate-keyframes storyboards/family_history_local_tts.json --stage prepare_reference_sheet
.venv/bin/heritage-short generate-keyframes storyboards/family_history_local_tts.json
.venv/bin/heritage-short generate-videos storyboards/family_history_local_tts.json
.venv/bin/heritage-short generate-music storyboards/family_history_local_tts.json
.venv/bin/heritage-short list-music storyboards/family_history_local_tts.json
.venv/bin/heritage-short select-music storyboards/family_history_local_tts.json cand_02 --reason "Phase 2 acceptance selection"
.venv/bin/heritage-short film storyboards/family_history_local_tts.json --with-videos --with-music
```

## 5. Artifact Inventory

- **Logs and manifests:**
  - `pipeline-data/acceptance/runs.jsonl`
  - `pipeline-data/acceptance/runs/plan_a043f89896ee4472bab1ce180970ee98/manifest.json`
  - `pipeline-data/acceptance/runs/plan_a043f89896ee4472bab1ce180970ee98/planned_artifacts.json`
  - `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/manifest.json`
  - `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/artifacts.json`
  - `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/run_summary.json`
- **Reference sheets:**
  - `pipeline-data/acceptance/cache/artifacts/global.prepare_reference_sheet/4cc9572c01d59ae0d97ff1029958941b631b658031e1ecf9d4f270da3b0abf55/style_reference_sheet.png`
  - `pipeline-data/acceptance/cache/artifacts/character.sara.prepare_reference_sheet/09cd458e78eebfb645405a03f9dc1c2ba74dd47a49fed4c6a9eac46bed2a32bf/character_sara_reference_sheet.png`
- **Keyframes:**
  - `pipeline-data/acceptance/cache/artifacts/shot.shot_001.generate_keyframe/344301f03a47705409fbb441d0ab3f93ccfc74d069ed24d907240a3b29bf082f/shot_001_keyframe.png`
  - `pipeline-data/acceptance/cache/artifacts/shot.shot_002.generate_keyframe/0f47764e08bf1faf7e26c3645918f8bd9c47fee156ea2b82bd5e2e0c11fbffb3/shot_002_keyframe.png`
  - `pipeline-data/acceptance/cache/artifacts/shot.shot_003.generate_keyframe/0a86c6efb728ff61f515c86fbedc73efdc2af66c5959236cd3aaab2eeb9c5079/shot_003_keyframe.png`
  - `pipeline-data/acceptance/cache/artifacts/shot.shot_004.generate_keyframe/a45df474f284f725c72ecc8c0cd668e0f12440b3a7442593d31ef70041d5ed38/shot_004_keyframe.png`
- **Motion-video clips:**
  - `pipeline-data/acceptance/cache/artifacts/shot.shot_001.generate_motion_video/676c883f19e32e12c3528b86d546d0ccc71bdaac34d28c87c6ecb91367915fdb/shot_001_keyframe_video.mp4`
  - `pipeline-data/acceptance/cache/artifacts/shot.shot_002.generate_motion_video/6cbf4b0f3e2d5232d09a1a179f72484e1d958b629cf5f52f0d4f009a2dea8033/shot_002_keyframe_video.mp4`
  - `pipeline-data/acceptance/cache/artifacts/shot.shot_003.generate_motion_video/21667f374c93ffb4a665cbfa58735651fc8d3f87914f2bf6a06698824902c164/shot_003_keyframe_video.mp4`
  - `pipeline-data/acceptance/cache/artifacts/shot.shot_004.generate_motion_video/55ed86e96fa9f78e1c3a8942876d355cbe47933251a04ad0db778000e6702982/shot_004_keyframe_video.mp4`
- **Narration and subtitles:**
  - `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/narration/001_shot_001.wav` (`6.48s`)
  - `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/narration/002_shot_002.wav` (`7.56s`)
  - `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/narration/003_shot_003.wav` (`6.84s`)
  - `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/narration/004_shot_004.wav` (`7.92s`)
  - `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/subtitles/english.srt`
- **Music candidates and selection:**
  - `pipeline-data/acceptance/cache/artifacts/global.generate_music_candidates/2608c423bb8755c4a590200267ac6ef4accef89ad4a2d5f4b971de18b321b406/candidates/cand_01.wav`
  - `pipeline-data/acceptance/cache/artifacts/global.generate_music_candidates/2608c423bb8755c4a590200267ac6ef4accef89ad4a2d5f4b971de18b321b406/candidates/cand_02.wav`
  - `pipeline-data/acceptance/cache/artifacts/global.generate_music_candidates/2608c423bb8755c4a590200267ac6ef4accef89ad4a2d5f4b971de18b321b406/candidates/cand_03.wav`
  - `pipeline-data/acceptance/cache/artifacts/global.select_music_candidate/1f175bbca097834db84d8fc01cf2129d7f25e4d78670b150e3eeb64d7836f266/selected_music.wav`
  - `pipeline-data/acceptance/music/family_history_local_tts_001/candidates.json`
  - `pipeline-data/acceptance/music/family_history_local_tts_001/selection.json`
  - `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/music/selected_music.wav`
- **Assembled visual, rough cut, and inspection frames:**
  - `pipeline-data/acceptance/runs/run_23b26f7c68a84a87a46066e7c4d26e55/visuals/assembled_visual.mp4`
  - Rough cut: `outputs/radio_cut.mp4` under the primary run directory (exact path listed once in header metadata above)
  - `pipeline-data/acceptance/frames/frame_2s.png` (`153,465` bytes)
  - `pipeline-data/acceptance/frames/frame_15s.png` (`162,658` bytes)

## 6. Media Validation

- **Reference Sheets and Keyframes:** All PNGs validated at `512x512` with distinct keyframe SHA-256 digests (`395a5e29d275`, `4ec62c230223`, `002ac2bc4ac9`, `e4042792baed`); keyframe metadata recorded `resolved_characters` (`['sara']` for `shot_001`, `shot_002`, `shot_004`; `[]` for `shot_003`) and `conditioning_mode="mock_reference_conditioning"`. Visual quality and character consistency were not evaluated (mock solid-color PNGs).
- **Motion Videos:** All 4 MP4 clips (`8324`–`10320` bytes) decoded cleanly via FFmpeg (`exit=0`) and recorded `model="ffmpeg-ken-burns-v1"` and their respective `motion_prompt`.
- **Subtitles:** `english.srt` contains 4 valid sequential cues from `00:00:00,000 --> 00:00:06,480` through `00:00:20,880 --> 00:00:28,800`.
- **Music:** Three `42.0s` WAV candidates generated; `cand_02` selected (`selection_mode="explicit_cli"`) and recorded in `artifacts.json`.
- **Final Rough Cut:** `radio_cut.mp4` (`950,734` bytes) decoded via FFmpeg (`exit=0`) with `Duration: 00:00:29.63` (expected `29.60s`), Video `h264 (High), yuv420p, 1280x720, 24 fps`, Audio `aac (LC), 48000 Hz, stereo`.
- **Inspection Limitations:** Only two extracted frames (`frame_2s.png` and `frame_15s.png`) were inspected; continuous visual inspection, listening evaluation of narration/music balance, and subtitle-legibility review were not performed.

## 7. Workflow Reliability

- **Executed in Acceptance Run:**
  - **Cache Reuse:** Re-running `generate-videos` yielded `cached_count=11, succeeded_count=0` (`run_6f8d1af35fc04ad88508453fe14d5714`).
  - **Selective Invalidation:** Modifying `shot_002.visual_description` in `pipeline-data/acceptance/sb_mod.json` caused `plan` to mark `shot.shot_002.generate_keyframe`, `shot.shot_002.generate_motion_video`, and `global.assemble_final` as `miss`, while `shot_001`/`shot_003` keyframes and `global.generate_music_candidates` remained `hit`.
  - **Music-Selection Change:** Switching selection to `cand_03` kept `global.generate_music_candidates` as `hit` and marked `global.select_music_candidate` and `global.assemble_final` as `miss`.
  - **Force Regeneration:** `generate-videos ... --shot shot_001 --force` (`run_a1d7929ba6434a009414b9fd6802db07`) regenerated `shot_001` (`succeeded_count=1, cached_count=4, excluded_count=17`).
- **Verified Only Through Automated Tests:**
  - **Resume/Recovery:** `resume_run_id` preservation of `run_id` and reuse of completed tasks after transient failure (`test_workflow_resume_and_selective.py`, `test_video_workflow.py`, `test_music_workflow.py`).

## 8. Automated Quality Checks

- `.venv/bin/pytest -q`: `166 passed, 2 warnings` (`exit code 0`)
- `.venv/bin/ruff check src tests`: `All checks passed!` (`exit code 0`)
- `.venv/bin/mypy src`: `Success: no issues found in 63 source files` (`exit code 0`)

## 9. Outstanding Phase 2 Work

1. **Real AI Image-to-Video Generation (FR-04):** Required where an image-to-video provider is available (`SPEC.md` FR-04; subject to `ADR-014` provider approval). The existing FFmpeg Ken Burns generator (`MockVideoGenerator`) is a deterministic fallback, not a substitute for real AI image-to-video generation.
2. **Real AI Instrumental Music Generation (FR-05):** Required to generate an original instrumental score (`SPEC.md` FR-05). The existing standard-library PCM synthesizer (`MockMusicGenerator`) is offline fallback/test infrastructure, not a substitute for real AI instrumental music generation. `ACE-Step` is recorded only as an unevaluated/pending provider candidate in `ADR-013` (Proposed) and is neither approved under `ADR-014` nor implemented. Optional song mode (`CE-02`: lyrics, vocals, timed captions) remains a separate unimplemented extension.
3. **Live `Reference-AdaIN` Conditioning Verification:** End-to-end hardware verification of `Reference-AdaIN` conditioning on `StableDiffusion15ImageGenerator` remains unexecuted.

## 10. Deferred Phase 3 Work

- Dual-aspect `9:16` vertical and `16:9` horizontal final exports (FR-07).
- Visible AI-disclosure end card rendering (FR-07).
- Production loudness/true-peak mastering and reporting.
- Release packaging.
