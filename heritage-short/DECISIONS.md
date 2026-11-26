# Heritage Short — Decisions Log (ADR)

This file records architecture and planning decisions aligned with [SPEC.md](SPEC.md).

## ADR-001 — Architecture baseline

- **Status:** Accepted
- **Decision:** Use a modular monolith with hexagonal boundaries and DAG-based workflow orchestration.
- **Rationale:** Maintains local-first simplicity while supporting selective regeneration, testability, and provider replaceability.
- **Alternatives considered:** Distributed microservices/workflow infrastructure (rejected for baseline complexity).

## ADR-002 — Dependency ownership rules

- **Status:** Accepted
- **Decision:**
  1. Domain owns business concepts and invariants.
  2. Application owns use cases and application-facing ports.
  3. Adapters implement ports.
  4. Workflow orchestrates tasks and remains provider-independent.
  5. CLI/MCP/web are inbound adapters calling application use cases.
- **Constraint:** Domain and application must not import provider SDKs, Typer, FastAPI, or MCP SDKs.
- **Additional constraints:**
  - Application depends on domain + port abstractions.
  - Application defines workflow execution abstraction(s).
  - Workflow implements application-defined abstraction(s) and remains provider-independent.
  - Adapters depend on and implement application-facing ports.
  - Runtime bootstrap wiring connects ports to adapter implementations and binds workflow abstraction to concrete workflow implementation.
  - Application/workflow import graph must avoid circular dependencies.
  - **Port layout clarification:** `src/heritage_short/application/ports/` owns application-facing orchestration and persistence contracts (`WorkflowEnginePort`, `RunRepositoryPort`, `ArtifactRepositoryPort`), while `src/heritage_short/ports/` owns external provider and media-tool capability contracts (`SpeechGeneratorPort`, `StoryboardGeneratorPort`, `RadioCutAssemblerPort`, `SubtitleWriterPort`). Both port packages must remain provider-neutral and free of filesystem/adapter implementation details.

## ADR-003 — Python and packaging policy

- **Status:** Accepted
- **Decision:** Python >= 3.12.
- **Decision:**
  - `pyproject.toml` is canonical for project/dependency configuration + optional extras
  - `requirements.txt` is the pinned core runtime installation file synchronized from canonical config
  - `requirements-dev.txt` is the pinned development/testing installation file synchronized from canonical config
- **Rationale:** Reproducible setup and clean separation of runtime vs development dependencies.

## ADR-004 — Core technology stack

- **Status:** Accepted
- **Decision:**
  - CLI: Typer
  - Data models/validation: Pydantic
  - Configuration: pydantic-settings
  - Workflow ordering: stdlib `graphlib.TopologicalSorter` + custom executor
  - Logging: stdlib logging with structured JSONL output
  - Testing: pytest
  - MCP: official Python SDK (optional)
  - Web: FastAPI (optional)
  - Media assembly: FFmpeg via dedicated subprocess adapter

## ADR-005 — Optional dependency policy

- **Status:** Accepted
- **Decision:** MCP and web dependencies remain optional.
- **Constraint:** Core CLI and generation pipeline must work without MCP/FastAPI installed.
- **Consequence:** Optional import guards and install groups are required.

## ADR-006 — Delivery order and phase strategy

- **Status:** Accepted (revised)
- **Decision:** Prioritize playable output before full workflow reliability implementation.
- **Phase sequence:**
  - Phase 0 Foundation
  - Phase 1 Radio cut
  - Phase 2 Visual generation + workflow engine
  - Phase 3 Final edit + reproducible release
  - Phase 4 Benchmark
  - Phase 5 MCP
  - Phase 6 Family-facing web app
- **Rationale:** Product delivery priority is first playable film, then reliability hardening.
- **Clarification:**
  - Phase 1A: offline radio-cut validation with mocked providers + fixtures (no external API calls)
  - Phase 1B: real provider execution after required provider verification and explicit approval
  - Phase 2 includes complete workflow-engine capabilities required by SPEC:
    DAG/dependency execution, fingerprints, cache+invalidation, bounded concurrency,
    retry/failure handling, resume/recovery, selective regeneration, dry-run cache explanations.
  - Phase 3 focuses on final edit quality, release hardening, and reproducible evidence.

## ADR-007 — Cache and invalidation policy

- **Status:** Accepted
- **Decision:** Strict task-level fingerprinting with only relevant inputs; invalidation behavior must match SPEC examples.
- **Required fingerprint elements:** implementation version, prompt/template version, provider/model IDs, params, seeds where supported, relevant upstream artifact hashes, relevant tool versions.
- **Constraint:** shot-level changes must not invalidate unrelated shots, narration, or music.
- **Consequence:** `--plan` must explain cache hits/misses and invalidation reasons.

## ADR-008 — Audio standards

- **Status:** Accepted
- **Decision:** Default targets are -14 LUFS integrated (updated from -16 LUFS to match brief) and -1 dBTP max true peak.
- **Constraint:** Targets remain configurable and measured values must be reported.

## ADR-009 — Subtitle standards

- **Status:** Accepted
- **Decision:** SRT is editable source format; English subtitles burned into final exports.
- **Defaults (configurable):** max two lines, ~42 chars/line, 15–20 cps, safe areas for 9:16 and 16:9.

## ADR-010 — Benchmark scoring policy

- **Status:** Accepted
- **Decision:** Human-only subjective quality evaluation.
- **Required rules:**
  - open vs frontier comparisons where possible
  - consistent prompts/references/settings where possible
  - blinded identity
  - at least five reviewers
  - collect preference votes + qualitative comments
  - report preference counts and reviewer comments
  - document non-equivalent comparisons explicitly
- **Constraint:** operational metrics (cost, latency, failure, technical execution) reported separately.
- **Not allowed for subjective score:** AI judge/LLM judge/CLIP-like automated metrics.

## ADR-011 — Web UX scope

- **Status:** Accepted
- **Decision:** Minimal, responsive, warm heritage-inspired, family-friendly local interface.
- **Primary scope:** story submission, storyboard preview/edit/approval, progress, media previews, resource estimate before generation.
- **Constraint:** avoid elaborate administrative dashboard.

## ADR-012 — Provider selection governance

- **Status:** Accepted
- **Decision:** Provider choices remain candidates until explicit approval gate is passed.
- **Constraint:** Do not treat OpenAI, Stability AI, Runway, Suno, or ElevenLabs as approved implementation choices yet.
- **Required distinction in shortlist:**
  - verified API availability vs unverified
  - hosted API vs local execution
  - pricing and quota information
  - licensing/usage restrictions
- **Special requirement:** preserve ACE-Step as music-generation candidate.

## ADR-013 — Provisional provider candidate shortlist (planning only)

- **Status:** Proposed (planning only; not implementation-approved)

### LLM/storyboard candidates
- OpenAI GPT family (hosted, proprietary, API historically available; verification pending)
- Anthropic Claude family (hosted, proprietary, API historically available; verification pending)
- Local OSS instruct models via local runtime (local, open-weight, hardware-dependent)

### Image generation candidates
- Stability AI API family (hosted, mixed ecosystem, verification pending)
- Midjourney API-class access (hosted/proprietary; API availability verification required)
- Local SDXL/FLUX-class runtimes (local/open-weight, GPU-dependent)

### Video generation candidates
- Runway API-class offerings (hosted/proprietary; API verification required)
- Luma API-class offerings (hosted/proprietary; API verification required)
- Local open video runtimes (local/open-weight, heavy GPU requirements)

### Music generation candidates
- Suno-class API candidate (hosted/proprietary; API/rights verification required)
- Udio-class API candidate (hosted/proprietary; API/rights verification required)
- ACE-Step (required candidate; availability/capability/licensing verification required)

### TTS/narration candidates
- ElevenLabs (hosted/proprietary; API/rights verification required)
- Azure AI Speech (hosted/proprietary; API/region/quota verification required)
- Local OSS TTS runtimes (local/open-weight, quality/hardware dependent)

## ADR-014 — Provider approval gate checklist (mandatory)

- **Status:** Accepted
- **Decision:** No provider adapter implementation until per-modality verification is documented and approved.
- **Clarification:** Offline mocked-provider validation is allowed before approval, but real provider adapter implementation and execution are blocked until approval.
- **Scope clarification:** approval is required only for providers used by the selected execution path (for example, manual storyboard path does not require LLM approval; real TTS run requires selected TTS approval).
- **Checklist fields:**
  1. API availability/accessibility
  2. open vs proprietary status
  3. free-tier/pricing
  4. quotas/rate limits
  5. output quality/capability fit
  6. reference-image/character consistency support where relevant
  7. licensing and personal/commercial usage restrictions
  8. local execution and GPU requirements

## ADR-015 — Persistence and observability baseline

- **Status:** Accepted
- **Decision:** Filesystem artifacts/manifests + append-only `runs.jsonl`.
- **Constraint:** preserve successful artifacts after downstream failures; resumability required.
- **Consequence:** atomic writes + safe append semantics + failure context logging.

## ADR-016 — Development conventions baseline

- **Status:** Accepted
- **Decision:** Use practical conventions for naming, typing, error boundaries,
  config/secrets, structured logging, adapter implementation, testing layers,
  and documentation/versioning.
- **Rationale:** Keeps implementation consistent without introducing extra infrastructure.
- **Consequence:** conventions are enforced through review and tests, not new frameworks.

## Explicit unresolved decisions

1. Live execution verification of the ADR-014 approved hosted providers (`fal-ai/wan-i2v` for FR-04 video; `fal-ai/ace-step` for FR-05 instrumental music) and final approval for any additional modalities (LLM/image-conditioning beyond SD 1.5).
2. Final web rendering implementation detail (minimal server-rendered vs lightweight client enhancement).
3. Final constrained-environment video-generation path (hosted API vs local GPU vs remote notebook).
4. Final benchmark scenario breadth under timeline and budget.

## ADR-014 Approved Hosted Providers (Implementation Baseline; Live Run Pending)

- **FR-04 (Image-to-Video):** Approved `fal.ai` Queue REST API (`fal-ai/wan-i2v`) behind `VideoGeneratorPort` (`FalVideoGenerator`), retaining `MockVideoGenerator` as default offline fallback.
- **FR-05 (Instrumental Music):** Approved `fal.ai` Queue REST API (`fal-ai/ace-step`) behind `MusicGeneratorPort` (`FalMusicGenerator`), retaining `MockMusicGenerator` as default offline fallback (`music_provider="mock"`). Live fal.ai execution remains unverified.
