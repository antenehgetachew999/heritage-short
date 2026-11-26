# Walkthrough video: how to record it

**What graders want (30 points):** at most **5 minutes**, showing:

1. the architecture
2. **one hard decision**, explained clearly
3. **one line changed in `storyboard.json`**, the pipeline re-run, and proof on screen that **only that shot regenerated**

Pausing the recording while a job runs is allowed, and showing the logs counts as proof.

---

## Before you hit record (10 minutes)

1. Apply the changes zip, then run the full film **once** so everything is cached:
   ```bash
   make setup-local   # only if not done yet
   make film
   ```
2. Check that the cache is warm. Run `make film` again, then `make last-run`. You should see "Regenerated (model calls): 1" (just validation) and everything else as cache hits. If that's what you see, you're ready.
3. Get the screen ready:
   - Terminal font large (Cmd + a few times).
   - Close notifications (Focus mode).
   - Have these open in VS Code/editor tabs: `storyboard.json`, `ARCHITECTURE.md` (or a diagram), `runs.jsonl`.
   - Have the final 9:16 MP4 ready to play. Its path is printed at the end of `make film` (`exports` → `9:16`).
4. Decide **which line you'll change**. The easiest is `narration_text` of **shot_003**. Narration regenerates in seconds, so no pause is needed. Keep the change small and still correct Amharic, for example a different verb or word order that you'd actually accept in the film. Write the new line down beforehand.

**Recording tool (Mac):** press `Cmd + Shift + 5`, then "Record Entire Screen" (or a window), Options → Microphone: built-in. Or use QuickTime → File → New Screen Recording. On Windows/Linux, use OBS. Loom also works and gives you a link directly.

---

## Script (about 4.5 minutes)

### 0:00–0:20  Hook
> "This is *Adwa: The Victory That Defended Freedom*, a 60-second Amharic short with English subtitles, made entirely by a pipeline in code. Here are the first few seconds."

Play 5–10 seconds of the vertical film, then stop.

### 0:20–1:40  Architecture
Show `storyboard.json`, then the folder tree / ARCHITECTURE.md. Say roughly:
> "One file, `storyboard.json`, is the contract. It holds every shot's image prompt, motion, narration line, music cue and seed. Before every run it's validated against `schema/storyboard.schema.json` and Pydantic rules.
> The pipeline turns it into a DAG of tasks: reference sheet, keyframe per shot, motion clip per shot, music candidates, narration per shot, subtitle timing, and final assembly, which does ducking, −14 LUFS mastering, burned-in subtitles, the end card, and both 9:16 and 16:9.
> Each task has a SHA-256 fingerprint of exactly its inputs. If the fingerprint hasn't changed, the output comes from cache. That's why changing one line only regenerates that shot.
> Every real model call is logged to `runs.jsonl` with model, parameters, seed, latency and cost."

Optionally `grep model_call runs.jsonl | head -1` to show what a log line looks like.

### 1:40–2:40  One hard decision (Local-first at $0 vs. paid cloud models)
Show `Makefile` (`SPEECH=local`, `IMAGE=local`, `VIDEO=local`, `MUSIC=local`), then `runs.jsonl` (`cost_usd: 0.0`, `-14.22 LUFS`), then `DESIGN.md` §4. Say roughly:

> **Problem:** "The hardest decision was how to generate 60 seconds of consistent historical video and Amharic audio without relying on paid APIs or cloud GPUs that would break a clean-clone `make film` run."
>
> **Options:** "We already wired adapters for paid cloud video and music models, which cost roughly $1 to $3 per run and require API keys and internet access. The alternative was going 100% local."
>
> **What we chose & built:** "We chose local-first: `facebook/mms-tts-amh` with `uroman` for Amharic narration, `stable-diffusion-v1-5` on Apple MPS for character reference sheets and keyframes, 4× Lanczos-supersampled FFmpeg `zoompan` for smooth camera motion, bundled CC0 tracks for music, and two-pass FFmpeg mastering to hit −14 LUFS."
>
> **Evidence & trade-off:** "In `runs.jsonl`, all 32 `model_call` events ran at **$0.00** and **0 GPU minutes**, mastering at **−14.22 LUFS**. The trade-off is cold-run time—about 31 minutes for the 6 keyframes—and softer facial detail in SD 1.5, which our reviewers Muhammed, Nuhamin, and Elyas noticed in User Test 2. Because everything sits behind clean ports, we can swap in paid models with one environment variable anytime—without changing `storyboard.json`."

*(Other fallback options if needed: SD 1.5 black frames / 77-token CLIP limit in `FAILURES.md` #2, or caching DAG vs linear script.)*

### 2:40–4:20  Live regeneration (the most important part)
1. Open `storyboard.json`, go to **shot_003**, and change `narration_text` to your prepared line. Save. Say:
   > "Now I'll change just one line—`shot_003`'s `narration_text` in `storyboard.json`—save the file, and re-run `make film`."
2. In the terminal:
   ```bash
   make film
   ```
   You can pause the recording while it runs, or let it run. Narration-only changes take well under a minute.
3. Then:
   ```bash
   make last-run
   ```
   Expected output (shape):
   ```
   Cache hits (reused, no model call): 29
   Regenerated (model calls):          3

   stage                      shot       model
   generate_narration         shot_003   facebook/mms-tts-amh
   build_subtitle_timing      shot_003   -
   assemble_final             -          -
   ```
   Say:
   > "As `make last-run` shows, 29 tasks were reused from cache—including all keyframes, motion clips, and the other five narrations. Only shot 3's narration, its subtitle timing, and the final assembly ran again, and here is the new `model_call` with its latency logged in `runs.jsonl`."
4. Play shot 3 in the new export (around 0:20–0:30) and say:
   > "And here is shot 3 in the updated export with the new Amharic line."

**Alternative (if you'd rather change a keyframe prompt):** edit `image_prompt` of one shot. Then that shot's keyframe, its motion clip and the assembly regenerate. That takes about a minute with SD 1.5, so pause the recording.

### 4:20–4:45  Close
> "Everything ran locally at $0. Costs and timings are in COSTS.md, what broke is in FAILURES.md, and anyone can rebuild the film with `make film`."

---

## After recording

- Trim the start and end (QuickTime: Edit → Trim). Check it's **≤ 5:00**.
- Upload as **Unlisted** on YouTube, or Google Drive with "Anyone with the link can view". The link **must open without login**.
- Submit it as an attachment on Assignment 2, next to the 16:9 MP4 and the post link.
- If you changed the narration line in the video, either keep it (and mention it in DESIGN.md / EXPERIMENTS.md) or change it back and run `make film` again before exporting the final film.

## Tips

- Practise once without recording. Most people run over 5 minutes the first time.
- Talk about *why*, not just *what*. Graders score the clarity of the decision.
- Don't scroll through code line by line. Show the storyboard, the log line, and the result.
- If something fails live, keep recording and show the error in `runs.jsonl`. Recovering from it is good evidence of persistence.
