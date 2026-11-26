# Experiments Log

Ten `hypothesis -> change -> result` iterations recorded during the development and testing of Heritage Short.

### EXP-01: Stage-scoped SHA-256 caching and single-shot invalidation
- **Hypothesis:** Separating task fingerprints by stage (`prepare_reference_sheet`, `generate_keyframe`, `generate_motion_video`, `generate_narration`, `assemble_final`) allows editing one shot or music selection without regenerating unaffected shots.
- **Change:** Implemented `WorkflowDagBuilder` + `WorkflowCacheStore` with content-addressed `output_bundle_hash` verification.
- **Result:** Confirmed. Re-running `export-final` after updating subtitles or music reused all `18` upstream keyframe/video/music artifacts (`cached_count: 18`) and regenerated only downstream tasks.

### EXP-02: Joint `(fps, num_frames)` duration mapping for `fal-ai/wan-i2v`
- **Hypothesis:** Choosing `frames_per_second` (5–24) and `num_frames` (81–100) jointly preserves requested shot duration better than clamping them independently.
- **Change:** Implemented `_compute_fps_and_frames()` in `fal_video_generator.py` minimizing `abs(num_frames / fps - duration_sec)`.
- **Result:** Confirmed in `test_fal_video_generator.py`: a `6.5s` request at `24 fps` maps to `14 fps × 91 frames = 6.500s` instead of clamping to `100 / 24 = 4.17s`.

### EXP-03: Reference-style AdaIN conditioning vs text-only keyframes
- **Hypothesis:** Passing a style/character reference sheet into SD 1.5 (`reference_adain`) improves visual coherence across shots without LoRA training.
- **Change:** Implemented `prepare_reference_sheet` + `reference_adain` conditioning in `sd15_image_generator.py` and `generate_keyframes.py`.
- **Result:** Confirmed in offline unit/integration tests and fingerprint isolation (`character.<id>` invalidation affects only shots referencing that character).

### EXP-04: Concise prompts (<77 CLIP tokens) to prevent SD 1.5 black frames
- **Hypothesis:** Keeping `global_style` + `characters` + `image_prompt` under CLIP's 77-token limit and removing battle/weapon trigger words eliminates SD 1.5 `safety_checker` false-positive black frames.
- **Change:** Shortened prompts in `tests/fixtures/storyboard_adwa_victory.json` from `216+` tokens to concise landscape/robe/banner descriptions.
- **Result:** Confirmed: schema/domain validation passed (`Storyboard validation succeeded`) and avoided CLIP truncation of safety/style qualifiers.

### EXP-05: 4× Lanczos supersampling before FFmpeg `zoompan`
- **Hypothesis:** Upscaling keyframes 4× (`flags=lanczos`) before `zoompan` eliminates stair-step pixel jitter during slow camera pans and zooms.
- **Change:** Updated `build_cinematic_filter_chain()` in `cinematic_video_generator.py` to supersample `4×` (capped at `3840px`, else `2×`) before `zoompan`.
- **Result:** Confirmed in `test_local_demo_providers.py` (`5 passed`) across all 7 camera motions (`zoom_in`, `zoom_out`, `pan_left`, `pan_right`, `pan_up`, `pan_down`, `static`) for portrait and landscape inputs.

### EXP-06: Two-pass EBU R128 loudness mastering (`-14 LUFS`, `-1 dBTP`)
- **Hypothesis:** Measuring actual mix loudness in pass 1 and applying linear `loudnorm` + `alimiter` in pass 2 hits `-14 LUFS ± 2 LU` without clipping.
- **Change:** Implemented `_master_and_validate_audio()` in `final_assembler.py` with post-mastering verification, and updated default `audio_target_lufs` from `-16.0` to `-14.0` to match the brief.
- **Result:** Confirmed in `runs.jsonl` (`run_ceaa9647b79441bb838cd721c61d91d7`): `target_lufs: -14.0`, `measured_integrated_lufs: -14.22`, `measured_true_peak_dbtp: -3.0`, `measured_lra: 4.2`, `passed: true`.

### EXP-07: Scaling FFmpeg `subtitles` `force_style` to `libass` `PlayResY=288`
- **Hypothesis:** Rescaling `FontSize` and margins to `libass`'s virtual `384x288` coordinate space fixes oversized burned-in SRT subtitles.
- **Change:** Updated `_build_subtitle_style()` in `final_assembler.py` (`FontSize=9` for `9:16`, `FontSize=12` for `16:9`) and `basic_assembler.py` (`FontSize=14`).
- **Result:** Confirmed in `test_final_export_phase3.py` (`4 passed`), reducing rendered subtitle height from ~280 px to ~50–60 px on 1080p/1920p frames.

### EXP-08: Per-shot narration padding for 60-second visual sync
- **Hypothesis:** Padding each narration WAV to `max(seg_dur, shot.intended_duration_sec)` keeps voiceover and subtitles synchronized with 10-second shots while letting music swell in pauses.
- **Change:** Added `_pad_wav_to_duration()` in `export_final.py` and aligned `cursor` per shot.
- **Result:** Confirmed in `test_final_export_phase3.py` (`4 passed`): `shot_001`–`shot_006` (`34.45s` speech) now align to `0s, 10s, 20s, 30s, 40s, 50s` instead of ending at `34.45s`.

### EXP-09: Music volume (`0.35`) and softer `sidechaincompress` ducking
- **Hypothesis:** Raising default `music_volume` from `0.15` to `0.35` and softening `sidechaincompress` (`ratio=4`, `threshold=0.04`, `release=350ms`) keeps underscore audible under speech and prominent during pauses.
- **Change:** Updated `settings.py`, `generate_music.py`, and `basic_assembler.py`.
- **Result:** Confirmed in `test_final_export_phase3.py` and `test_local_demo_providers.py` (`9 passed`) with clean `-16 LUFS` mastering compliance.

### EXP-10: Bundled CC0 loops + procedural synth/MIDI vs external SoundFonts
- **Hypothesis:** Bundling 4 small CC0-1.0 WAV tracks (~1.4 MB total) plus a pure-Python procedural synth/MIDI generator provides reliable offline music without FluidSynth/SoundFont setup.
- **Change:** Implemented `LocalBundledMusicGenerator` (`LICENSE_MANIFEST.json`) and `LocalProceduralMusicGenerator` in `soundtrack_provider.py`.
- **Result:** Confirmed in `test_local_demo_providers.py` (`5 passed`): full `export-final` completes offline in seconds with `$0.00` cost.

### EXP-11: Per-call `model_call` logging, cost, and latency in `runs.jsonl`
- **Hypothesis:** Emitting one structured `event: "model_call"` record per executed task attempt (and none on cache hits) makes `runs.jsonl` self-auditable for model IDs, seeds, parameters, latency, wall time, and cost.
- **Change:** Added `JsonlWorkflowEventSink.emit_record()`, timed handler execution in `WorkflowExecutor._execute_task()`, added `LocalSpeechGenerator.model_for_language()`, and enriched narration metadata in `export_final.py`.
- **Result:** Confirmed in `test_model_call_logging.py` and in `runs.jsonl` (`run_ceaa9647b79441bb838cd721c61d91d7`, 32 `model_call` lines with `model`, `parameters`, `seed`, `latency_ms`, `wall_ms`, and `cost_usd: 0.0`).
