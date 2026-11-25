# Measured Costs, Latency, and Resource Equivalents

## 1. Measured Local Execution (`storyboard_adwa_victory.json`, 6 shots, 60s)

Measured from `pipeline-data-local-test/workflow_state/run_5c6e21d9f20c46f59a7df542b1567bd8/state.json` on macOS (local CPU/MPS, cold cache):

| Stage | Provider / Model | Tasks | Measured Wall Time | Local Cash Cost |
|---|---|---|---|---|
| `validate_storyboard` | JSON Schema + Pydantic | 1 | `< 0.1 s` | `$0.00` |
| `prepare_reference_sheet` | `local-sd15` (`stable-diffusion-v1-5`) | 4 (`global` + 3 characters) | `~241 s` (~4.0 min) | `$0.00` |
| `generate_music_candidates` | `local-bundled` (CC0 WAV + FFmpeg) | 1 (3 × 60s candidates) | `~0.8 s` | `$0.00` |
| `generate_narration` | `facebook/mms-tts-amh` + `uroman` | 6 (Amharic segments) | `~61 s` (~1.0 min) | `$0.00` |
| `generate_keyframe` | `local-sd15` (`stable-diffusion-v1-5`) | 6 | `~347 s` (~5.8 min) | `$0.00` |
| `generate_motion_video` | `local-ffmpeg` (`ffmpeg-cinematic-v1`) | 6 (10s MP4 clips) | `~7 s` | `$0.00` |
| `build_subtitle_timing` + `select_music_candidate` | Deterministic Python | 7 | `< 0.5 s` | `$0.00` |
| `assemble_final` | FFmpeg (two-pass `-16 LUFS`, `16:9` + `9:16` MP4 + end card) | 1 | `~35 s` | `$0.00` |
| **Total cold run** | **All local** | **32 tasks** | **~11.5 min** | **`$0.00`** |

- **Warm cache re-run (e.g., changing 1 shot or music selection):** Unchanged keyframes/narrations/videos are reused from `cache/artifacts/`, reducing re-export time to seconds (for `assemble_final`) or ~1 minute (if regenerating 1 SD 1.5 keyframe).
- **Offline CPU-only demo (`mock` image/speech + `local` video/music):** Completes a full `export-final` in `< 15 s` at `$0.00`.

---

## 2. Hosted List-Price Equivalent (Reference Comparison)

If the same 6-shot, 60-second film were executed using the wired hosted `fal.ai` adapters instead of local providers:

| Stage | Hosted Endpoint | Published Unit Basis | Estimated Equivalent (6 shots / 60s) |
|---|---|---|---|
| Motion Video (`FR-04`) | `fal-ai/wan-i2v` | `$0.20`/video (`480p`, 81f) or `$0.40`/video (`720p`, 81f); `1.25×` for `> 81` frames | `$1.20` (`480p`) – `$3.00` (`720p`, `>81f`) |
| Music (`FR-05`) | `fal-ai/ace-step` | `$0.0002 / sec` × 3 candidates × 60s | `~$0.036` (3 × 60s candidates) |
| Narration / Keyframes | Local / Mock | `$0.00` (local Kokoro/MMS-TTS + SD 1.5) | `$0.00` |

*Notes:* Hosted prices reflect published fal.ai rates documented in `docs/FR04_VIDEO_PROVIDER_EVALUATION.md` and `docs/FR_05_MUSIC_PROVIDER_EVALUATION.md` and are estimates rather than live invoices; no paid fal.ai inference was executed in this repository.
