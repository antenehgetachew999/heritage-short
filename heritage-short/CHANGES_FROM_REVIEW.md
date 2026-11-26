# Changes from the review

This bundle holds **only the files that changed**. Copy them over your repo, keeping the folder structure (unzip at the repo root). Then run `make test` and `make film`, and commit.

## Code

| File | Change |
|---|---|
| `src/heritage_short/workflow/executor.py` | Every handler invocation now writes one `event: "model_call"` line to `runs.jsonl` with `stage`, `shot_id`, `model`, `parameters`, `seed`, `latency_ms`, `wall_ms`, `cost_usd`, `status` and `error`. Failed attempts are logged too. Cache hits write none, so the log shows exactly which calls really ran. |
| `src/heritage_short/adapters/filesystem/jsonl_event_sink.py` | New `emit_record()` used for the `model_call` lines. |
| `src/heritage_short/application/export_final.py` | Narration metadata now includes the TTS model id, voice, style instruction and measured latency. The default loudness target is now **−14 LUFS**, which matches the brief. |
| `src/heritage_short/adapters/local/speech_generator.py` | New `model_for_language()` so the log names the real TTS model (`facebook/mms-tts-amh` for Amharic). |
| `src/heritage_short/infrastructure/settings.py` | `audio_target_lufs` default changed from −16 to **−14** (still overridable via `HERITAGE_SHORT_AUDIO_TARGET_LUFS`). |
| `tests/unit/test_model_call_logging.py` | New tests: one `model_call` per executed task with model/seed/latency/cost, and none on cache hits. |
| `tests/integration/test_final_export_phase3.py` | Expects the new −14 LUFS default. |

## Pipeline entry point

| File | Change |
|---|---|
| `storyboard.json` | Now the **Adwa film** (same content as `tests/fixtures/storyboard_adwa_victory.json`). The old 2-shot demo is gone from the root. |
| `Makefile` | `make setup-local && make film` builds the real film end to end with local providers and logs to `runs.jsonl`. Also adds `make radio-cut`, `make demo` (fast, mock) and `make plan`. |
| `scripts/last_run.py` + `make last-run` | Prints which tasks the last run regenerated (model calls) and how many were cache hits. Used in the walkthrough. |
| `WALKTHROUGH_GUIDE.md` | Step-by-step script for the ≤5-minute walkthrough video. |
| `.gitignore` | Ignores the stray `uns*.jsonl` / `run-*.jsonl` logs and `pipeline-data*/`. |

## Verified

- `pytest`: **214 passed**, 2 skipped. The 2 failures (`test_music_workflow.py`) also fail on the unchanged code on the reviewer's Mac, whose ffmpeg has no `subtitles` filter. They should pass on your machine as before.
- `ruff check src tests` and `mypy src`: clean.
- `make demo` on the Adwa `storyboard.json`: 32 tasks succeeded, 32 `model_call` lines, mastered at −14 LUFS. After changing **one** `narration_text` (shot_003) and re-running, only 3 new `model_call` lines appeared: `generate_narration shot_003`, `build_subtitle_timing shot_003` and `assemble_final`. That is the exact demo the walkthrough asks for.
- `make film` with the real local models (SD 1.5, MMS-TTS) was **not** run by the reviewer. Run it once yourself.

## Docs

- `README.md`: new **Quick start** at the top with the one command, cost, incremental re-runs and how to read `model_call` lines. The loudness figure is updated to −14.
- `COSTS.md`: states GPU minutes = 0 (all local) and gives a one-liner to compute per-stage time from `runs.jsonl`.
- `ETHICS.md`: Kokoro is **Apache-2.0**. MMS-TTS (Amharic) is **CC-BY-NC**, with a clear plan (personal, non-monetised post with credit). Paths now point to `storyboard.json`.
- `FAILURES.md`: new entry #10 on the missing model-call logging and the scattered log files, plus the fix.
- `EXPERIMENTS.md`: EXP-06 gets a follow-up noting the −14 LUFS change, to be re-measured on the next run.
- `DESIGN.md`, `REPORT.md`: paths now point to `storyboard.json`.

## Still to do (only you can do these)

1. **Delete** these files from the repo: `uns.jsonl`, `uns-local-test.jsonl`, `.DS_Store`, `tests/**/__pycache__/`. Fix your own `.env`: set `HERITAGE_SHORT_RUNS_JSONL=runs.jsonl` with no trailing space. Then run `git rm --cached` on anything already committed.
2. **Re-run `make film`** so `runs.jsonl` fills with real `model_call` lines. Then update the numbers in COSTS.md and EXP-06 (new LUFS/true peak).
3. **User tests (10 points):** do the radio cut and the near-final cut with **3+ real people each**. Fill in DESIGN.md §3–4 and REPORT.md §2 with real quotes and the storyboard edits they caused.
4. **8–12 shots + family angle:** add 2–4 shots, for example a family member telling the Adwa story at home on Yekatit 23, and a line in DESIGN.md on why the story matters to *you*.
5. **Original score:** generate 3 ACE-Step candidates (`make film MUSIC=fal` with `FAL_KEY`, or Kaggle) and write the choice and its reason in EXPERIMENTS.md.
6. **Walkthrough:** follow `WALKTHROUGH_GUIDE.md`. Change one `narration_text` in `storyboard.json`, run `make film`, then `make last-run` to show only that shot regenerated.
