# Failure Journal

Real blockers encountered while building and running Heritage Short, what we tried, and how each was fixed.

1. **Amharic local TTS failed across all 6 shots (`Amharic local TTS inference failed`)**
   - **Blocker:** Running `export-final tests/fixtures/storyboard_adwa_victory.json` failed all 6 `generate_narration` tasks because `facebook/mms-tts-amh` requires the `uroman` Romanizer for Ethiopic script, which was absent from `.venv`.
   - **Fix:** Added `uroman>=1.3.1` to `[project.optional-dependencies].local-tts` in `pyproject.toml` and installed it into `.venv`. All 6 Amharic segments then synthesized cleanly (`7.34s`, `4.90s`, `6.61s`, `4.75s`, `5.06s`, `5.79s`).

2. **SD 1.5 `safety_checker` produced black keyframes on historical battle prompts**
   - **Blocker:** Three shots in `storyboard_adwa_victory.json` triggered `Potential NSFW content was detected in one or more images. A black image will be returned instead.` Furthermore, prompts were `216+` tokens, causing CLIP to truncate everything past 77 tokens.
   - **Fix:** Shortened `global_style`, `characters`, and `image_prompt` fields under 77 tokens and replaced trigger words (`Battle`, `rifles`, `spears`, `blood`, `mutilation`) with landscape, royal robe, banner, and memorial descriptions.

3. **Burned-in subtitles covered most of the screen**
   - **Blocker:** `_build_subtitle_style()` in `final_assembler.py` set `FontSize=39` (`16:9`) and `FontSize=42` (`9:16`) assuming pixel units, but FFmpeg's `subtitles` filter converts `.srt` to ASS using a virtual `PlayResX=384, PlayResY=288` canvas — scaling text by `3.75×`–`6.67×` (~280 px tall on `9:16`).
   - **Fix:** Rescaled `FontSize`, `Outline`, `MarginV`, and `MarginL/R` into `288`-height ASS coordinates (`FontSize=9` for `9:16`, `FontSize=12` for `16:9`, `FontSize=14` in `basic_assembler.py`).

4. **FFmpeg `zoompan` produced stair-step flicker/jitter during slow zooms**
   - **Blocker:** Scaling keyframes down to `384x384` / `512x512` before `zoompan` forced `zoompan`'s integer-pixel crop window to jump by 1 whole pixel every ~10 frames.
   - **Fix:** Supersampled the input image `4×` (up to `3840px`, else `2×`) with `flags=lanczos` before `zoompan`, then downscaled to output resolution inside `zoompan`.

5. **Narration ended at 34.45s while the 60s video kept playing silently**
   - **Blocker:** `export_final.py` concatenated narration WAVs back-to-back (`34.45s` total) while rendering each shot video at `intended_duration_sec=10s` (`60s` total), desynchronizing voiceover and subtitles from visuals.
   - **Fix:** Added `_pad_wav_to_duration()` to pad each narration segment to `max(seg_dur, shot.intended_duration_sec)` and aligned subtitle `cursor` per shot; `sidechaincompress` ducks music during speech and swells it cleanly in the gaps.

6. **Background music was nearly inaudible under narration and in gaps**
   - **Blocker:** Default `HERITAGE_SHORT_MUSIC_VOLUME=0.15` on `0.30`-peak bundled WAVs plus `sidechaincompress` `ratio=8` dropped music to `-33` to `-40 dBFS`.
   - **Fix:** Raised default `music_volume` to `0.35` and softened `sidechaincompress` to `threshold=0.04:ratio=4:attack=20:release=350`.

7. **Subtitle policy linting rejected 3 cues on `storyboard_adwa_victory.json`**
   - **Blocker:** `global.assemble_final` failed with `max_line_length` errors on cues 2 (`50` chars), 3 (`43` chars), and 5 (`44` chars) against the `42`-char broadcast ceiling.
   - **Fix:** Wrapped those 3 `english_subtitles` entries across two balanced lines (`<= 25` chars each).

8. **FastAPI lazy-import forward-ref failure (`PydanticUndefinedAnnotation`)**
   - **Blocker:** Testing the real installed `fastapi-0.165.0` caught `name 'HTMLResponse' is not defined` because `from __future__ import annotations` deferred evaluation of locally imported FastAPI response classes.
   - **Fix:** Removed `from __future__ import annotations` in `interfaces/web/app.py` (Python 3.12 native syntax) and wired FastAPI `lifespan` for clean controller shutdown.

9. **Typer 0.12.5 + Click 8.5.1 `make_metavar` incompatibility**
   - **Blocker:** `typer.Option(...)` declarations raised `TypeError: Parameter.make_metavar() missing 1 required positional argument: 'ctx'`.
   - **Fix:** Parsed flags via `typer.Context` (`allow_extra_args=True, ignore_unknown_options=True`) across `plan`, `film`, `export-final`, `generate-*`, `benchmark-*`, and `web`.
