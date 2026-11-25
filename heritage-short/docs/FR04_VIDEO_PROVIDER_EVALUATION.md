# Heritage Short — FR-04 Image-to-Video Provider Evaluation

- **Date:** 2026-11-25
- **Scope:** Consolidated provider evaluation and ADR-014 recommendation for **FR-04 — Real AI Image-to-Video Generation** (evaluation only; no implementation, model downloads, inference, or API spending performed)
- **Authoritative References:** `SPEC.md` (FR-04), `DECISIONS.md` (ADR-012, ADR-013, ADR-014), `ARCHITECTURE.md`, `IMPLEMENTATION_PLAN.md`

---

## 1. FR-04 Requirements and Existing Architecture

### FR-04 Requirements (`SPEC.md` lines 276–290)
1. Generate short video clips from `keyframe + motion prompt` via a provider-neutral adapter.
2. Record resolution, frame rate, duration, seed (if supported), generation parameters, latency, GPU time (where measurable), and failure details.
3. Support lower-resolution draft generation to conserve quota.
4. Persist each successful clip immediately and support per-shot retry and regeneration.
5. Provide a documented FFmpeg Ken Burns fallback when AI video generation is unavailable, marking fallback outputs clearly in logs and documentation.

### Existing Implementation Assessment
- **Port (`src/heritage_short/ports/video_generator.py`):** **No breaking changes required.** `VideoGeneratorPort` (`generate_video`, `release`), `VideoGenerationRequest` (`shot_id`, `prompt`, `output_path`, `negative_prompt`, `keyframe_image`, `motion_prompt`, `duration_sec`, `fps`, `width`, `height`, `seed`, `draft_mode`), and `VideoGenerationResult` (`video_path`, `width`, `height`, `seed`, `provider`, `model`, `revision`, `device`, `latency_ms`, `parameters`, `cost_basis`, `limitations`, `fps`, `duration_sec`) already cover all FR-04 inputs and outputs.
- **Fallback Adapter (`src/heritage_short/adapters/mock/video_generator.py`):** `MockVideoGenerator` runs deterministic FFmpeg Ken Burns (`zoompan`) over `request.keyframe_image` and records `limitations=("ken_burns_deterministic_animation_not_ai_video",)`.
- **Workflow & Retry (`src/heritage_short/application/generate_keyframes.py`, `src/heritage_short/workflow/`):** `WorkflowDagBuilder`, `GenerateMotionVideoTaskHandler`, `WorkflowExecutor`, and `RetryPolicy` already provide per-shot DAG tasks, atomic publication, bounded concurrency (`default=2`), exponential backoff with jitter, `Retry-After` handling, and HTTP `408/429/500/502/503/504` transient classification.
- **Surrounding Gaps (Outside `VideoGeneratorPort`):**
  1. `Settings` (`src/heritage_short/infrastructure/settings.py`) lacks `video_provider`, `video_model_id`, `video_api_key`, `video_poll_interval_sec`, and `video_timeout_sec`.
  2. `build_services` (`src/heritage_short/bootstrap/wiring.py`) omits `"generate_motion_video"` from `stage_provider_configs` and `stage_parameters` (causing `WorkflowFingerprintBuilder` to record `{"provider": "unconfigured", "model": "unconfigured"}`) and instantiates `MockVideoGenerator()` unconditionally.
  3. `GenerateMotionVideoTaskHandler` currently validates only `exists()`, `is_file()`, and `st_size > 0`; downloaded hosted MP4 clips should also pass an FFmpeg decode check before cache publication.

---

## 2. fal.ai Wan 2.1 Endpoint Verification

- **Exact Endpoint Slug:** `fal-ai/wan-i2v` (queue URL: `https://queue.fal.run/fal-ai/wan-i2v`).
- **Request Schema & Conditioning:**
  - `image_url` *(string, required)*: Accepts HTTPS URLs or inline Base64 Data URIs (`data:image/png;base64,...`, PNG/JPEG/WebP). Non-matching aspect ratios are resized/center-cropped.
  - `prompt` *(string, required)*: Motion and scene conditioning prompt.
  - `negative_prompt` *(string, optional)*: Negative guidance text.
  - `resolution` *(enum, optional)*: `"480p"` or `"720p"`.
  - `num_frames` *(integer, optional)*: Total frames (typically `17`–`161`; `81` frames ≈ 5.06s at default 16 fps).
  - `frames_per_second` *(integer, optional)*: Playback FPS (`4`–`60`; default `16`).
  - `aspect_ratio` *(enum, optional)*: `"16:9"`, `"9:16"`, `"1:1"`, `"auto"` (variant-dependent).
  - `seed` *(integer, optional)*: Supported for reproducibility; random if omitted.
- **Queue Submission, Polling, and Output Schema:**
  - `POST https://queue.fal.run/fal-ai/wan-i2v` returns `request_id`, `status` (`IN_QUEUE`), `status_url`, and `response_url`.
  - Poll `GET <status_url>` until `COMPLETED` (or error status); then `GET <response_url>` returns `{"video": {"url": "...", "file_name": "...", "file_size": ..., "content_type": "video/mp4"}}`.
- **Billing Unit and Confirmed Pricing:** Billed **per generated video** (not per second) by resolution tier:
  - **`480p`:** **$0.20 per video**
  - **`720p`:** **$0.40 per video**
- **Concurrency and Rate Limits:** fal.ai enforces **concurrency limits** rather than RPM caps: new accounts start at **2 concurrent requests** and scale up to **40** with prepaid credits. Excess requests queue automatically rather than dropping.
- **Model-Weight License vs. Hosted API Terms:**
  - **Model Weights:** Alibaba **Wan 2.1** weights are licensed under **Apache 2.0** (permissive commercial use, no revenue cap).
  - **Hosted API & Outputs:** fal.ai operates as compute infrastructure and does not claim IP ownership over user outputs; use remains subject to fal.ai's Terms of Service / Acceptable Use Policy and the underlying Apache 2.0 license.

---

## 3. LTX-Video and LTX-2.3 Verification

- **Endpoints & Versions:**
  - Older endpoint: `fal-ai/ltx-video/image-to-video` (LTX-Video 0.9.x family).
  - Current endpoints: `fal-ai/ltx-2.3/image-to-video` (Pro) and `fal-ai/ltx-2.3/image-to-video/fast` (Fast).
- **Model License vs. Code License:**
  - Only Lightricks' inference **source code** is Apache 2.0.
  - The **model weights** (`Lightricks/LTX-Video`, `Lightricks/LTX-2.3`) are governed by the **LTX-2 Community License Agreement** (or RAIL-style community terms on older versions)—**not** Apache 2.0 or MIT.
  - **Commercial Restrictions:** Free commercial use is permitted **only** for entities under **$10,000,000 ARR**; >=$10M ARR requires a paid Commercial Use Agreement. Attachment A also prohibits using the model or its outputs to train competing AI models or build competing Lightricks-replacement products.
- **LTX-2.3 Schema, Limits, and Pricing (Per-Second Billing):**
  - Inputs: `image_url` (URL or Base64 Data URI), `prompt`, optional `end_image_url`, `duration` (`"6"`–`"20"` seconds; **minimum 6s**), `resolution` (`"1080p"`, `"1440p"`, `"2160p"`), `aspect_ratio` (`"auto"`, `"16:9"`, `"9:16"`), `fps` (`24`, `25`, `48`, `50`).
  - **Pro Pricing:** `$0.06/s` (`1080p`), `$0.12/s` (`1440p`), `$0.24–$0.32/s` (`2160p`).
  - **Fast Pricing:** `$0.04/s` (`1080p`), `$0.08/s` (`1440p`), `$0.16/s` (`2160p`).
  - **Draft-Mode Limitation:** Because `1080p` is the lowest resolution tier on LTX-2.3 Pro/Fast (no 480p or 720p tier), `draft_mode=True` cannot reduce cost via lower resolution (only switching Pro -> Fast reduces `$0.06/s` to `$0.04/s`), and minimum clip length is `6s` rather than `5s`.
- **Assessment:** Remains a comparison candidate only—less suitable than `fal-ai/wan-i2v` due to the **$10M ARR / Attachment A community license restrictions**, 6s minimum duration, and absence of a 480p draft tier.

---

## 4. Runway Developer API Verification

- **Current Model & Endpoint:** `POST https://api.dev.runwayml.com/v1/image_to_video` with `model="gen4_turbo"` (or `"gen4.5"`). *(`gen3a_turbo` / Gen-3 Alpha were retired in July 2026.)*
- **Request Schema:** `model`, `promptImage` (HTTPS URL or `data:image/*;base64,...` with **<=5 MB Data URI payload / <=3.3 MB raw image**), `promptText` (optional), `duration` (**fixed `5` or `10` seconds**), `ratio` (`"1280:720"`, `"720:1280"`, `"1104:832"`, `"832:1104"`, `"960:960"`, `"1584:672"`), `seed` (optional integer).
- **Polling:** `GET /v1/tasks/{id}` returns `status` (`SUCCEEDED`, `FAILED`, etc.) and `output` asset URLs.
- **Pricing (Credit-Based):** `gen4_turbo` costs **5 credits/second** (~**$0.05/s** at $0.01/credit): **$0.25** for 5s and **$0.50** for 10s. (`gen4.5` costs 12 credits/s ≈ $0.60/5s.)
- **Concurrency and Tier Limits:** Tier 1 starting accounts are capped at **1 concurrent video job**, **50 generations / 24h**, and **$100/month** spend; no free API tier.
- **Output Rights:** Runway claims no ownership of inputs/outputs and permits commercial use on paid API tiers subject to its Acceptable Use Policy.
- **Assessment:** Strong commercial alternative, but less suitable as primary than `fal-ai/wan-i2v` due to stricter Tier 1 concurrency (1 vs 2), no 480p draft tier ($0.20 on Wan), proprietary lock-in, and fixed 5s/10s duration presets.

---

## 5. Corrected Provider Comparison and Cost Calculations

**Benchmark Scenario:** **4 shots × ~5 seconds each** (1 full 4-shot run + 1 single-shot retry).

| Candidate | Exact Billing Unit | Verified Unit Rate | 4-Shot Full Run (~5s/shot) | 1-Shot Retry | Draft-Mode Cost Lever | License / Commercial Terms | Evidence Status |
|---|---|---|---|---|---|---|---|
| **`fal.ai`: `fal-ai/wan-i2v`** *(Recommended)* | **Per generated video** | **480p:** $0.20/video<br>**720p:** $0.40/video | **480p:** **$0.80**<br>**720p:** **$1.60** | **480p:** **$0.20**<br>**720p:** **$0.40** | Yes (`480p` vs `720p`) | **Apache 2.0** weights; fal.ai ToS/AUP permits commercial outputs | **Confirmed** |
| **`fal.ai`: `ltx-2.3/image-to-video`** (Pro / Fast) | **Per output second** (min 6s) | **1080p Fast:** $0.04/s<br>**1080p Pro:** $0.06/s | **At 6s min:**<br>Fast: **$0.96**<br>Pro: **$1.44** | **At 6s min:**<br>Fast: **$0.24**<br>Pro: **$0.36** | Fast vs Pro only (no <1080p tier) | **LTX-2 Community License** (<$10M ARR cap; Attachment A restrictions) | **Confirmed** |
| **Runway API (`gen4_turbo`)** | **Credits/second** (fixed 5s/10s) | 5 credits/s (~$0.05/s) | **5s @ 720p:** **$1.00** (100 credits) | **5s:** **$0.25** (25 credits) | None (no <720p tier on `gen4_turbo`) | User owns outputs; commercial use allowed on paid API (AUP) | **Confirmed** |
| **Replicate (Wan 2.1 480p)** | **Per output second** (or GPU-sec) | ~$0.09/s (480p official; **variable**) | **~$1.80** (estimated) | **~$0.45** (estimated) | Model/version dependent | Model-dependent (Apache 2.0 for Wan 2.1 weights) | **Estimated / Variable** |
| **Luma API (Ray 2 / Ray 3.2)** | **Credits/generation** | ~$1.12–$1.60 per 5s 720p (**variable**) | **~$4.48–$6.40** (estimated) | **~$1.12–$1.60** (estimated) | 360p/540p tiers exist (API rate **unverified**) | Commercial rights require active paid tier | **Estimated / Unverified** |
| **Local Open-Weight (`Wan 2.1`, `LTX-2B`, `CogVideoX`)** | Local GPU compute ($0 API fee) | $0.00 | $0.00 | $0.00 | Lower res/steps | Wan 2.1 / CogVideoX-2B: **Apache 2.0**; LTX: **Community**; SVD: **Revenue-capped** | **Confirmed** (8–32+ GB VRAM; **unportable** for CPU/low-RAM Macs) |

---

## 6. Final Provider Recommendation

- **Recommended Platform & Endpoint:** **fal.ai Queue REST API using `fal-ai/wan-i2v`** (Wan 2.1 Image-to-Video).
- **Pricing Summary:**
  - **Draft (`480p`):** **$0.20 per video** (**$0.80** per 4-shot run; **$0.20** per 1-shot retry).
  - **Final (`720p`):** **$0.40 per video** (**$1.60** per 4-shot run; **$0.40** per 1-shot retry).
- **Commercial Use:** Permitted under the **Apache 2.0** Wan 2.1 weights license and fal.ai's Terms of Service / Acceptable Use Policy for paid API outputs (fal.ai claims no IP ownership over generated outputs).
- **Portability & Fallback:** Requires 0 GB local VRAM and zero new Python dependencies (`urllib.request` + Base64 Data URIs), while `MockVideoGenerator` (FFmpeg Ken Burns) remains the default offline/zero-cost fallback.

---

## 7. Proposed Adapter Architecture and Configuration

*(Pending ADR-014 approval; `VideoGeneratorPort` remains unchanged)*

1. **Adapter (`src/heritage_short/adapters/hosted/fal_video_generator.py`):**
   - `FalVideoGenerator(VideoGeneratorPort)` using Python stdlib `urllib.request`, `json`, and `base64`.
   - Encodes `request.keyframe_image` as `data:image/png;base64,...` (with a pre-flight size check), maps `request.draft_mode` to `"480p"` vs `"720p"`, passes `prompt` (derived from `motion_prompt` / `prompt`), `negative_prompt`, `num_frames`, `frames_per_second`, `aspect_ratio`, and `seed`.
   - Submits to `https://queue.fal.run/fal-ai/wan-i2v`, polls `status_url` every `video_poll_interval_sec` up to `video_timeout_sec`, downloads the MP4 from `response_url`, and validates decodability via FFmpeg before returning `VideoGenerationResult`.
   - Maps HTTP `408/429/500/502/503/504` and network timeouts to `TransientTaskError` (preserving `Retry-After`) and `400/401/403/404/422` to `PermanentTaskError` without leaking API keys.
2. **Configuration (`Settings` in `src/heritage_short/infrastructure/settings.py`):**
   - `video_provider: Literal["mock", "fal"] = "mock"`
   - `video_model_id: str = "fal-ai/wan-i2v"`
   - `video_api_key: str | None = None` (from `HERITAGE_SHORT_VIDEO_API_KEY` or `FAL_KEY` env; never logged)
   - `video_poll_interval_sec: float = 3.0`
   - `video_timeout_sec: float = 300.0`
3. **Fingerprinting & Wiring (`src/heritage_short/bootstrap/wiring.py`):**
   - Register `"generate_motion_video"` in `dag_builder.stage_provider_configs` (`provider`, `model`, `revision`) and `stage_parameters` (`draft_mode`, resolution/fps defaults) so provider/model switches invalidate cached clips deterministically.

---

## 8. Risks and Limitations

1. **Clip Duration Alignment:** Default `81` frames at `16` fps yields ~5.06s; shots with `intended_duration_sec > 5s` (e.g., 6.5s–8.0s) rely on `BasicFfmpegRadioCutAssembler` trim/pad rules or explicit `num_frames` configuration (up to `161` frames).
2. **No Free API Tier:** Requires prepaid fal.ai credits; `video_provider="mock"` must remain the default to prevent unintended API spend.
3. **Base64 Payload Overhead:** Inline Data URIs expand binary size by ~33%; keyframes at 512x512/720p are typically <1 MB, but a pre-flight size guard is required.
4. **Live Schema Drift:** Exact optional field names (`frames_per_second`, `aspect_ratio`) should be confirmed against the live `fal-ai/wan-i2v` schema at implementation time before the first paid smoke call.

---

## 9. Implementation Steps and Test Strategy

*(Blocked until ADR-014 approval)*

1. Add `video_*` fields to `Settings` and register `"generate_motion_video"` in `wiring.py` (`stage_provider_configs`, `stage_parameters`, and `video_generator` factory).
2. Implement `FalVideoGenerator` in `src/heritage_short/adapters/hosted/fal_video_generator.py` with FFmpeg MP4 decode validation.
3. **Offline Mocked Tests (`pytest`):**
   - Mock `urllib.request.urlopen` for `IN_QUEUE` -> `IN_PROGRESS` -> `COMPLETED` -> MP4 download -> FFmpeg validation.
   - Verify `429` (`Retry-After`) / `503` -> `TransientTaskError` retry and `401` / `422` -> `PermanentTaskError` without secret leakage.
   - Verify fingerprint invalidation when switching `video_provider` (`mock` <-> `fal`) or `video_model_id`.
   - Verify `MockVideoGenerator` fallback continues passing all existing tests.
4. **Optional Budget-Capped Smoke Test:** Single-shot (`--shot shot_001`) run in `480p` draft mode ($0.20) to confirm live schema compatibility and record actual latency/cost.

---

## 10. ADR-014 Recommendation and Approval Status

- **Proposed Decision:** Approve **fal.ai Queue REST API using `fal-ai/wan-i2v`** as the Phase 2 FR-04 real image-to-video provider under **ADR-014**, while keeping `MockVideoGenerator` (FFmpeg Ken Burns) as the default offline fallback.
- **Why Selected:** Apache 2.0 model weights, predictable per-video pricing with true `480p` draft ($0.20) vs `720p` final ($0.40) cost control, zero local GPU/VRAM requirements, zero new dependencies, and `2`-job starting concurrency matching `workflow_max_concurrency=2`.
- **Remaining Trade-Offs:** Requires prepaid fal.ai credits (no free tier), ~5s default clip length requires `num_frames` tuning or assembler pad/trim for longer shots, and live endpoint schema should be verified at implementation time.
- **Approval Status:** **Requires explicit user / ADR-014 approval before implementation.** No approval has been granted automatically, and `DECISIONS.md` has not been modified.

---

## 11. Official Sources

- **fal.ai `fal-ai/wan-i2v` Endpoint Schema & Pricing:** [https://fal.ai/models/fal-ai/wan-i2v](https://fal.ai/models/fal-ai/wan-i2v)
- **fal.ai Queue REST API & Base64 Data URIs:** [https://fal.ai/models](https://fal.ai/models) (Queue endpoint pattern `https://queue.fal.run/fal-ai/wan-i2v`)
- **fal.ai Terms of Service & Acceptable Use Policy:** [https://fal.ai/terms](https://fal.ai/terms)
- **Wan 2.1 Open-Weight Repository & Apache 2.0 License:** [https://huggingface.co/Wan-Video](https://huggingface.co/Wan-Video)
- **LTX-2.3 & LTX-Video Model Weights & Community License:** [https://huggingface.co/Lightricks/LTX-2.3](https://huggingface.co/Lightricks/LTX-2.3) and [https://huggingface.co/Lightricks/LTX-Video](https://huggingface.co/Lightricks/LTX-Video)
- **LTX-2.3 fal.ai Endpoints:** [https://fal.ai/models/fal-ai/ltx-2.3/image-to-video](https://fal.ai/models/fal-ai/ltx-2.3/image-to-video)
- **Runway Developer API Docs (`POST /v1/image_to_video`, `GET /v1/tasks/{id}`, `gen4_turbo`, pricing & tiers):** [https://docs.dev.runwayml.com](https://docs.dev.runwayml.com)
