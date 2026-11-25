# Heritage Short — FR-05 Real AI Music Generation Provider Evaluation

- **Date:** 2026-11-25
- **Scope:** Provider evaluation and ADR-014 recommendation for **FR-05 — Real AI Music Generation** (evaluation only; no implementation, model downloads, inference, or API account creation performed)
- **Authoritative References:** `SPEC.md` (FR-05, CE-02), `DECISIONS.md` (ADR-012, ADR-013, ADR-014), `ARCHITECTURE.md`, `IMPLEMENTATION_PLAN.md`

---

## 1. FR-05 Requirements and Existing Implementation

### FR-05 Requirements (`SPEC.md` lines 291–305, `CE-02` lines 924–927)
1. Generate an **original instrumental score by default** from storyboard/project musical context.
2. Support **multiple candidates** (three by default, configurable) and persist all candidates and metadata until selection.
3. Provide a simple selection mechanism (CLI or config) and record selection rationale in `EXPERIMENTS.md` or `COSTS.md`.
4. Keep **optional song mode** (`CE-02`: lyrics, language, timed captions, pronunciation evaluation) separate from the mandatory instrumental-score baseline.

### Existing Implementation Assessment
The Phase 2 music infrastructure is **already complete and tested** (`generate_music.py`, `wiring.py`, `basic_assembler.py`):
- **Port (`src/heritage_short/ports/music_generator.py`):** `MusicGeneratorPort` (`generate_candidates`, `release`), `MusicGenerationRequest` (`project_id`, `mode`, `mood`, `style`, `target_duration_sec`, `output_dir`, `instruments`, `tempo_bpm`, `key`, `lyrics`, `shot_music_cues`, `candidate_count`, `seed`), `MusicCandidateResult`, and `MusicGenerationResult` already express every input and output field needed for FR-05. **No breaking changes to `MusicGeneratorPort` are required.**
- **Mock Baseline (`src/heritage_short/adapters/mock/music_generator.py`):** `MockMusicGenerator` synthesizes deterministic 22.05 kHz mono PCM WAV triads using Python stdlib (`wave`, `math`, `struct`) and rejects `mode != "instrumental"` with `PermanentTaskError`.
- **Workflow, Selection, & Assembly:** `GenerateMusicCandidatesTaskHandler`, `FilesystemMusicSelectionStore`, `GenerateMusicUseCase` (`generate-music`, `list-music`, `select-music`), selection-aware fingerprinting, and `BasicFfmpegRadioCutAssembler` (trim/loop, volume, fade-in/out, sidechain ducking) are already operational.
- **What a Real Provider Must Add:**
  1. Extend `Settings` (`music_provider`, `music_model_id`, `music_api_key`, `music_poll_interval_sec`, `music_timeout_sec`) while keeping `music_provider="mock"` as default.
  2. Implement a real `MusicGeneratorPort` adapter and wire it in `wiring.py` (updating `stage_provider_configs["generate_music_candidates"]` dynamically for fingerprinting).
  3. Strengthen `validate_audio_file` in `generate_music.py` (currently WAV-header-only via `wave`) if non-WAV formats are ever returned, or enforce WAV output validation via FFmpeg.

---

## 2. Provider Candidates and Verified Capabilities

| Candidate | Version / Endpoint | Instrumental Support | Musical Controls & Prompting | Multi-Candidate & Seed | Duration & Audio Format | Inference Mode |
|---|---|---|---|---|---|---|
| **ACE-Step (Hosted via fal.ai)** | `fal-ai/ace-step` (exact hosted checkpoint version unconfirmed in public schema) | **Yes** (`lyrics="[inst]"` or `"[Instrumental]"`) | `tags` (genre, mood, instruments, tempo/style), `lyrics` (structure tags) | `seed` supported; call per candidate (`base_seed + i`) | `duration` (`float`, default `60s`; min/max undocumented in schema); example returns `.wav` (`audio.url`), actual format/rate/channels must be validated | Hosted Queue REST (`queue.fal.run`) |
| **ACE-Step (Local Open-Weight)** | `ACE-Step` (v1.0) / `ACE-Step-1.5` | **Yes** (`lyrics="[Instrumental]"`) | Tags, lyrics/structure markers, steps (`number_of_steps`), guidance | Deterministic `seed` per candidate | Up to 240s–600s (version-dependent); 48 kHz stereo | Local PyTorch / Diffusers-style runtime |
| **Stable Audio 2.5 (Hosted via fal.ai)** | `fal-ai/stable-audio-25` | **Yes** (text-to-audio / instrumentals) | Text prompt, duration | Supported via repeated calls / seed | Variable up to a few minutes | Hosted Queue REST |
| **Stable Audio Open 1.0 (Local)** | `stabilityai/stable-audio-open-1.0` | **Yes** | Text prompt, timing conditioning | Seed supported | **Max 47s**; **44.1 kHz stereo** | Local PyTorch |
| **ElevenLabs Music API** | ElevenLabs Music API | **Yes** (forced instrumental option) | Text prompt + section composition plans (intro/verse/outro) | Multiple API calls | **Up to 5 min/track** | Hosted REST API |
| **Meta MusicGen (Local)** | `facebook/musicgen-small/medium/large` | **Yes** | Text prompt (+ melody conditioning on `melody`) | Seed supported | **~30s native** (requires chaining for longer) | **32 kHz mono/stereo**; Local PyTorch |
| **Suno / Udio** | Web/mobile consumer apps only | Yes (in web UI) | Web UI prompts/lyrics | Web UI | Web UI | **No official public developer API** |

---

## 3. Licensing and Commercial-Use Assessment

- **Original ACE-Step Repository (`ace-step/ACE-Step`):** Licensed under **Apache 2.0** (permissive, commercial use allowed; trained on legally compliant licensed, public-domain/royalty-free, and synthetic MIDI-to-audio data).
- **ACE-Step 1.5 Repository (`ace-step/ACE-Step-1.5`):** Licensed under **MIT** (permissive, commercial use allowed).
- **fal.ai Hosted Service (`fal-ai/ace-step`):** Governed by **fal.ai's Terms of Service and Acceptable Use Policy** (fal.ai operates as compute infrastructure and does not claim IP ownership over user outputs, subject to its ToS/AUP and any underlying model terms). *Uncertainty:* fal.ai's public endpoint page does not explicitly confirm whether `fal-ai/ace-step` serves the original Apache 2.0 ACE-Step weights or the MIT ACE-Step 1.5 weights; both upstream licenses are permissive, but exact hosted checkpoint attribution remains unverified.
- **Stable Audio Open 1.0:** **Stability AI Community License**—commercial use is restricted to entities with **<$1M annual revenue** (enterprise license required above $1M).
- **ElevenLabs Music API:** Free tier ($0/mo) is **non-commercial**; commercial use is permitted on paid plans starting at Starter ($6/mo) and above.
- **Meta MusicGen:** **CC BY-NC 4.0**—**strictly non-commercial** (prohibited for commercial projects).
- **Suno / Udio:** No official public developer API exists; consumer commercial rights apply only to paid web subscriptions, and third-party API wrappers carry ToS/legal compliance risks.

---

## 4. Local Deployment and Hardware Requirements

- **ACE-Step (Local):**
  - Base model: runs locally in **<4 GB to 8 GB VRAM** (consumer GPUs); `ACE-Step 1.5 XL (4B DiT)` requires **>=12 GB VRAM** (with offload) or **>=20 GB recommended**.
  - Requires multi-GB weight downloads, PyTorch/CUDA (or MPS/CPU with significantly slower latency), and ACE-Step runtime dependencies—making local execution non-portable for CPU-only or low-RAM developer machines.
- **Stable Audio Open 1.0:** Requires **~12 GB VRAM** (FP16) and `torch` / `stable-audio-tools` dependencies; capped at 47s.
- **Meta MusicGen:** Requires **~8–12 GB VRAM** (FP16) and `transformers` / `audiocraft`; capped at 30s native and non-commercial.
- **Hosted REST (`fal-ai/ace-step`):** **0 GB local VRAM**, **0 model downloads**, **0 new Python dependencies** (uses stdlib `urllib.request` via the same `queue.fal.run` protocol already implemented for FR-04).

---

## 5. Hosted Pricing and Quota Comparison

**Benchmark Scenario:** **3 candidates × 45 seconds** each (`135s` total audio, matching a typical 30–45s Heritage Short rough cut).

| Provider / Model | Billing Unit | Verified Rate | 3-Candidate Run (3 × 45s) | Free Tier / Quotas & Privacy Notes |
|---|---|---|---|---|
| **fal.ai: `fal-ai/ace-step`** *(Recommended)* | **Per second of generated audio** | **$0.0002 / second** *(current published pricing, subject to change)* | **~$0.027** (~$0.009/cand; ~$0.036 for 3 × 60s) | No permanent free tier; queue-based concurrency under account tier. Prompts/outputs processed under fal.ai ToS/Privacy Policy. |
| **fal.ai: `fal-ai/stable-audio-25`** | **Per audio generation** | **$0.20 / audio** *(current published pricing, subject to change)* | **$0.60** | Queue-based concurrency under account tier. ~22× more expensive per run than `fal-ai/ace-step`. |
| **ElevenLabs Music API** | **Per minute / credits** | **~$0.15–$0.30 / min** (direct API; higher on aggregators) | **~$0.34–$0.68** (estimated, 2.25 min) | Free plan ($0) is non-commercial; paid Starter ($6/mo+) required for commercial use. |
| **Suno / Udio** | N/A | N/A (no official API) | N/A | Unofficial wrappers violate/risk ToS; excluded. |

---

## 6. Candidate Comparison Against Project Requirements

1. **Instrumental Score Generation:** `fal-ai/ace-step` supports clean instrumental output via `lyrics="[inst]"` and comma-separated `tags` mapped from `mood`, `style`, `instruments`, `tempo_bpm`, `key`, and `shot_music_cues`.
2. **Multi-Candidate & Metadata:** Generating `candidate_count` (default `3`) sequential/bounded requests with deterministic per-candidate seeds (`base_seed + idx - 1`) preserves full candidate metadata, seeds, and validated audio files compatible with `GenerateMusicCandidatesTaskHandler`. The adapter must inspect each downloaded file's actual codec, sample rate, channels, duration, and decodability rather than assuming 48 kHz stereo WAV.
3. **Duration & FFmpeg Assembly:** `fal-ai/ace-step` accepts a `duration` float parameter (default `60s`; min/max bounds undocumented in the public endpoint schema and require verification), integrating with `BasicFfmpegRadioCutAssembler` trimming/looping, fades, and sidechain ducking.
4. **Portability & Offline Default:** `MockMusicGenerator` remains the default (`music_provider="mock"`), while `fal-ai/ace-step` runs on any OS/CPU with no local GPU or extra dependencies.
5. **Song Mode Separation (`CE-02`):** `FalMusicGenerator` can enforce `mode == "instrumental"` initially (raising `PermanentTaskError` for `"song"` mode, matching `MockMusicGenerator`), keeping optional song mode cleanly deferred/separate.

---

## 7. Recommended Provider and Implementation Approach

- **Recommended Primary Implementation Path:** **Hosted `fal.ai` Queue REST API using `fal-ai/ace-step`** (`FalMusicGenerator` implementing `MusicGeneratorPort`), retaining `MockMusicGenerator` as the default offline fallback (`music_provider="mock"`).
- **Why Hosted `fal-ai/ace-step` Over Local-First or Other Hosted APIs:**
  1. **Reuses Proven FR-04 Pattern:** Uses the exact same `queue.fal.run` REST protocol, `FAL_KEY` / `HERITAGE_SHORT_*` secret handling, `TransientTaskError` / `PermanentTaskError` mapping, and stdlib `urllib.request` approach already implemented in `FalVideoGenerator`.
  2. **Negligible Cost & Permissive Upstream Ecosystem:** Current published pricing is `$0.0002/s` (~`$0.027` per 3 × 45s run, subject to change), and upstream ACE-Step weights are permissively licensed (Apache 2.0 / MIT depending on version).
  3. **Zero Hardware Lock-In:** Works identically on macOS, Linux, and Windows without 4–20 GB VRAM GPUs or multi-GB downloads.
  4. **Optional Future Local Extension:** If local GPU music generation is desired later, a `LocalAceStepMusicGenerator` can be added as an optional `music_provider="local"` adapter behind `MusicGeneratorPort` without changing the port or workflow.

---

## 8. Proposed Adapter and Configuration Changes

*(Not implemented yet; pending ADR-014 approval)*

1. **Adapter (`src/heritage_short/adapters/hosted/fal_music_generator.py`):**
   - `FalMusicGenerator(MusicGeneratorPort)` submitting `POST https://queue.fal.run/fal-ai/ace-step` per candidate (`cand_01`..`cand_0N`) with `tags` (built from `mood`, `style`, `instruments`, `tempo_bpm`, `key`, `shot_music_cues`), `lyrics="[inst]"`, `duration` (`float`, subject to verified endpoint limits), and `seed = base_seed + idx - 1`.
   - Polls `status_url`, checks `response_url` for provider errors even on `COMPLETED`, downloads `audio.url` to `output_dir`, and inspects/validates the downloaded audio's actual codec, sample rate, channels, duration, and decodability via FFmpeg/ffprobe (never assuming 48 kHz stereo WAV).
   - Records `cost_basis` (`estimated-per-second-0.0002-usd-ace-step`), `estimated_cost_usd` (labeled as an estimate from published pricing), and the measured `sample_rate`, `channels`, `duration_sec`, and `audio_format`.
2. **Configuration (`Settings` in `src/heritage_short/infrastructure/settings.py`):**
   - `music_provider: Literal["mock", "fal"] = "mock"`
   - `music_model_id: str = "fal-ai/ace-step"`
   - `music_api_key: str | None = None` — resolved from `HERITAGE_SHORT_MUSIC_API_KEY`, falling back only to the shared-provider `FAL_KEY` environment variable (never silently using `HERITAGE_SHORT_VIDEO_API_KEY`).
   - `music_poll_interval_sec: float = 2.0`, `music_timeout_sec: float = 180.0`
3. **Wiring & Fingerprinting (`src/heritage_short/bootstrap/wiring.py`):**
   - Populate `stage_provider_configs["generate_music_candidates"]` dynamically (`provider`, `model`, `revision`) and instantiate `FalMusicGenerator` when `music_provider == "fal"` (failing clearly if credentials are missing).

---

## 9. Risks, Limitations, and Unresolved Questions

1. **Hosted Model Version & Duration Bounds:** `fal-ai/ace-step` public docs list `duration` as a `float` (default `60s`) without explicit min/max bounds or confirmation of whether the hosted checkpoint is v1.0 or 1.5; both should be verified against the live endpoint schema before implementation/smoke testing.
2. **Instrumental Purity:** Generative audio models using `[inst]` tags can occasionally produce brief vocal-like artifacts depending on prompt tags; `tags` formatting should explicitly avoid vocal/singing descriptors and include `"instrumental"`.
3. **Per-Candidate Latency & Cost:** Generating 3 candidates sequentially (`candidate_count=3`) makes 3 queue requests; bounding `candidate_count` (already `1..10`, default `3`) and keeping `music_provider="mock"` as default prevents unintended API spend.
4. **Audio Validation & Format Verification:** `validate_audio_file` in `generate_music.py` only inspects `.wav` headers; the real adapter must probe and decode-validate downloaded audio (codec, sample rate, channels, duration, decodability) via FFmpeg/ffprobe rather than assuming WAV or 48 kHz stereo.

---

## 10. Decision Recommendation and Approval Status

- **Recommendation:** Approve **fal.ai Queue REST API using `fal-ai/ace-step`** as the Phase 2 FR-05 real instrumental music provider under **ADR-014**, while keeping `MockMusicGenerator` as the default offline fallback (`music_provider="mock"`).
- **Approval Status:** **Pending explicit user / ADR-014 approval.** No implementation, model downloads, API account creation, or `DECISIONS.md` edits have been performed.

---

## 11. Official Source Links

- **fal.ai `fal-ai/ace-step` Endpoint Schema & Pricing:** [https://fal.ai/models/fal-ai/ace-step](https://fal.ai/models/fal-ai/ace-step)
- **Original ACE-Step Repository & Apache 2.0 License:** [https://github.com/ace-step/ACE-Step](https://github.com/ace-step/ACE-Step)
- **ACE-Step 1.5 Repository & MIT License:** [https://github.com/ace-step/ACE-Step-1.5](https://github.com/ace-step/ACE-Step-1.5)
- **ACE-Step Hugging Face Organization:** [https://huggingface.co/ACE-Step](https://huggingface.co/ACE-Step)
- **fal.ai Terms of Service & Acceptable Use Policy:** [https://fal.ai/terms](https://fal.ai/terms)
- **Stable Audio Open 1.0 & Community License:** [https://huggingface.co/stabilityai/stable-audio-open-1.0](https://huggingface.co/stabilityai/stable-audio-open-1.0)
- **Meta MusicGen (CC BY-NC 4.0):** [https://huggingface.co/facebook/musicgen-medium](https://huggingface.co/facebook/musicgen-medium)
- **ElevenLabs Music API & Pricing:** [https://elevenlabs.io/pricing](https://elevenlabs.io/pricing)
- **Udio Help / Official API Status:** [https://www.udio.com](https://www.udio.com)
