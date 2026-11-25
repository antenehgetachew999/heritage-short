# Heritage Short — Implementation Plan

## 1. Scope and planning constraints

This plan implements [SPEC.md](SPEC.md) without changing requirements. It follows the approved delivery order:
- Phase 0 Foundation
- Phase 1 Radio cut
- Phase 2 Visual generation
- Phase 3 Final release hardening
- Phase 4 Benchmark
- Phase 5 MCP integration
- Phase 6 Family-facing web app

Core constraint: deliver a playable film early (Phase 1) before full workflow-engine complexity.

## 2. Tooling and packaging baseline

- Python >= 3.12
- `pyproject.toml`: canonical project/dependency configuration (including optional extras)
- `requirements.txt`: pinned core runtime installation file synchronized from canonical config
- `requirements-dev.txt`: pinned development/testing installation file synchronized from canonical config
- MCP and web dependencies optional
- Core CLI + pipeline must run without MCP/FastAPI installed

## 2.1 Composition and orchestration boundary

- Application defines a workflow execution abstraction/interface.
- Workflow module implements that abstraction.
- Application use cases call the abstraction, not concrete workflow modules.
- A bootstrap/composition root wires application use cases, workflow implementation,
  and adapter implementations together at startup.
- No dependency-injection framework is required; explicit wiring is sufficient.

## 3. Phase roadmap

## Phase 0 — Foundation

### Objectives
- Establish reproducible project skeleton and environment.
- Define storyboard contract and validation path.
- Build CLI foundation and baseline persistence.

### Features/components
- project structure and packaging
- schema + domain models
- settings/config loader and secret-safe conventions
- CLI commands for validate/plan foundations
- basic artifact + run-manifest persistence
- JSONL run/event logging skeleton

### Dependencies
- none

### Concrete tasks
1. Add project metadata and pinned dependency files.
2. Create domain models for storyboard/shots/artifacts/runs.
3. Implement storyboard JSON Schema and validation use case.
4. Implement typed settings with environment loading.
5. Implement CLI shell commands (`validate`, `plan`, command stubs for `film`, `assemble`, `smoke-test`).
6. Implement run manifest + artifact path conventions.
7. Implement append-only JSONL logger with safe serialization.

### Expected modules/files
- `pyproject.toml`, `requirements.txt`, `requirements-dev.txt`
- `schema/storyboard.schema.json`
- `src/heritage_short/domain/*`
- `src/heritage_short/application/validate_storyboard.py`
- `src/heritage_short/application/build_plan.py`
- `src/heritage_short/infrastructure/settings.py`
- `src/heritage_short/infrastructure/logging_config.py`
- `src/heritage_short/adapters/filesystem/*`
- `src/heritage_short/interfaces/cli/*`

### Tests
- Unit: schema validation, duplicate shot IDs, duration/order checks, CLI arg parsing, JSONL formatting
- Integration: validate command over fixtures

### Acceptance criteria
- clean clone can install and run validation locally
- invalid storyboard fails before generation
- plan mode performs no paid provider calls

### Definition of done
- all Phase 0 tests pass offline
- setup/usage documented

---

## Phase 1 — Radio cut (first playable output)

Phase 1 is intentionally split to preserve the provider approval gate.

### Phase 1A — Offline radio-cut validation (no external API calls)

### Objectives
- Deliver first playable film version early using mocked providers and fixtures.
- Prove complete end-to-end radio-cut pipeline behavior without external API dependency.

### Features/components
- provider ports and mocked adapters for LLM/TTS behavior
- storyboard review/approval state
- narration generation path using mocked provider outputs
- subtitle generation + English SRT validation
- placeholder visuals + placeholder/background music where needed
- FFmpeg basic assembly into playable artifact

Important clarification:
- fixture/mock-produced narration in Phase 1A validates pipeline behavior
	only; it is not evidence of real TTS provider quality or integration readiness.

### Dependencies
- Phase 0

### Concrete tasks
1. Define `StoryboardGeneratorPort` and `SpeechGeneratorPort` contracts.
2. Implement `generate_storyboard_draft` and `approve_storyboard` use cases with mocked providers.
3. Implement subtitle creation pipeline (English SRT + validation basics).
4. Provide placeholder visuals and placeholder/background music path.
5. Implement basic FFmpeg assembly for radio cut.
6. Add one documented CLI command for offline radio-cut generation.
7. Produce playable output artifact + run manifest + run summary.

### Expected modules/files
- `src/heritage_short/ports/storyboard_generator.py`
- `src/heritage_short/ports/speech_generator.py`
- `src/heritage_short/application/generate_storyboard_draft.py`
- `src/heritage_short/application/approve_storyboard.py`
- `src/heritage_short/application/run_film.py` (Phase 1 scope)
- `src/heritage_short/adapters/ffmpeg/basic_assembler.py`
- `src/heritage_short/adapters/subtitles/*`
- `src/heritage_short/interfaces/cli/commands_film.py`

### Tests
- Unit: storyboard draft parsing/validation, approval state transitions, subtitle rule checks
- Integration: mocked LLM/TTS provider adapters, FFmpeg assembly using fixture assets
- End-to-end (required): one CLI command executes validated storyboard → narration + English SRT subtitles + placeholder visuals/music → playable assembled video artifact

### Strengthened acceptance criteria (required)
Phase 1A output must include:
- validated storyboard
- generated narration
- English SRT subtitles
- background music or suitable placeholder track
- placeholder visuals
- FFmpeg-assembled video
- correct output duration
- persisted output artifact and run manifest

### Definition of done
- one documented CLI command produces a playable radio cut with mocked providers/fixtures
- required e2e fixture test passes and verifies all required radio-cut artifacts

### Phase 1B — Real Phase 1 provider execution (approval-gated)

### Objectives
- Execute Phase 1 with real providers only after required selections are verified and approved.

### Dependencies
- Phase 1A complete
- provider shortlist verification and explicit approval for required LLM/TTS providers

### Concrete tasks
1. Implement approved LLM/TTS adapters only.
2. Run minimal smoke tests for approved providers.
3. Execute real-provider radio cut command and record run evidence.

### Acceptance criteria
- provider approval gate remains enforced (no unapproved provider adapters)
- real-provider Phase 1 run evidence captured in logs/docs

### Definition of done
- approved-provider radio cut run succeeds or failures are documented with remediation plan

---

## Phase 2 — Visual generation

### Current Increment Status
- **Increment 1 (Completed):** `WorkflowEnginePort` (`application/ports/workflow_engine.py`) and `WorkflowDagBuilder` (`workflow/dag_builder.py`) wired into `PlanBuilder`.
- **Increment 2 (Completed):** Task-scoped SHA-256 fingerprinting (`workflow/fingerprint.py`), immutable `WorkflowCacheStore` (`workflow/cache.py`), and dry-run cache explanations in `plan`.
- **Increment 3 (Completed & Aligned):** `WorkflowExecutor` (`workflow/executor.py`) with bounded concurrency (`default=2`, configurable via `Settings.workflow_max_concurrency`), retry/backoff/`Retry-After` (`workflow/retry.py`), isolated staging, atomic publication, cache self-healing, `prepare_reference_sheet` DAG alignment, reference-asset content hashing, and `RunRepositoryPort` boundary cleanup.
- **Increment 4 (Completed):** Persistent `FilesystemWorkflowStateStore`, `JsonlWorkflowEventSink`, resume/recovery preserving `run_id`, stage/shot targeting, target expansion on resume, `--force`, global cache invalidation, and targeted/resumed dry-run explanations.
- **Still Image Generation (Completed):** `ImageGeneratorPort`, `MockImageGenerator`, `StableDiffusion15ImageGenerator` (`stable-diffusion-v1-5/stable-diffusion-v1-5` @ `451f4fe16113bff5a5d2269ed5ad43b0592e9a14`), `GenerateKeyframesUseCase`, `generate-keyframes` CLI, and `film --with-keyframes` integration.
- **Reference-Sheet Generation & Conditioning (Completed):** `global.prepare_reference_sheet` (style sheet) and per-character `character.<id>.prepare_reference_sheet` tasks, `PrepareReferenceSheetTaskHandler`, `domain/references.py` shot-character resolution, selective invalidation per character/style, `--stage prepare_reference_sheet` / `--character` / `--style-reference` CLI options, optional Reference-AdaIN conditioning in `StableDiffusion15ImageGenerator` (disabled by default via `image_conditioning_mode="none"`; `reference_adain` mode with `text_only`/`fail` fallback), and honest per-shot conditioning reporting in keyframe metadata.
- **Deterministic Video Animation Baseline & fal.ai I2V Adapter (Implemented; Live Run Pending):** `VideoGeneratorPort`, `MockVideoGenerator` (default offline FFmpeg Ken Burns zoom/pan fallback; `motion_prompt` carried in metadata only), `FalVideoGenerator` (`fal-ai/wan-i2v` Queue REST API via `HERITAGE_SHORT_VIDEO_PROVIDER=fal` and `HERITAGE_SHORT_VIDEO_API_KEY`/`FAL_KEY`; `480p` draft `$0.20/video`, `720p` final `$0.40/video`, requires prepaid fal.ai credits), `validate_video_file` FFmpeg/ffprobe validation before publication, `GenerateMotionVideoTaskHandler`, `GenerateVideosUseCase`, `generate-videos` CLI, and mixed-input assembly fallback (`video -> keyframe -> black placeholder`). Tested with mocked HTTP; live fal.ai generation has not yet been executed.
- **Music Generation & Candidate Selection Baseline & fal.ai ACE-Step Adapter (Implemented; Live Run Pending):** `MusicGeneratorPort`, `MockMusicGenerator` (default offline stdlib PCM WAV synthesizer), `FalMusicGenerator` (`fal-ai/ace-step` Queue REST API via `HERITAGE_SHORT_MUSIC_PROVIDER=fal` and `HERITAGE_SHORT_MUSIC_API_KEY`/`FAL_KEY`; published price `$0.0002/sec`, incurs fal.ai charges when run), FFmpeg/ffprobe audio validation (`validate_audio_file_ffmpeg`), `MusicSelectionStorePort` / `FilesystemMusicSelectionStore`, `GenerateMusicUseCase` (`generate_music_candidates`, `select_music_candidate`), `generate-music` / `list-music` / `select-music` CLI commands (e.g., `HERITAGE_SHORT_MUSIC_PROVIDER=fal FAL_KEY=... heritage-short generate-music <storyboard>` followed by `list-music` and `select-music`), `film --with-music` FFmpeg mixing (trim/loop, volume, fade-in/out, sidechain ducking), and selection-aware fingerprinting. Tested with mocked HTTP; live fal.ai generation remains unverified, and optional song mode (`CE-02`) remains unimplemented.
- **Remaining Phase 2:** Real AI image-to-video generation, real AI music provider evaluation/approval (ACE-Step), and full Phase 3 multi-aspect assembly.

### Objectives
- Generate real visual and music assets and integrate them into the film.

### Features/components
- character/style reference workflow
- keyframe generation
- video generation
- music generation with multi-candidate selection
- integration of generated media into film assembly
- complete workflow-engine capabilities required by SPEC:
	- DAG execution and dependency management
	- task-level fingerprints
	- cache + selective invalidation
	- bounded concurrency
	- retry and failure handling
	- resume and recovery
	- per-shot selective regeneration
	- dry-run planning that explains cache hits/misses/invalidation

### Dependencies
- Phase 1 playable path complete

### Concrete tasks
1. Define image/video/music provider ports (if not already present) and request/response contracts.
2. Implement reference-sheet artifact handling and conditioning inputs.
3. Implement keyframe generation for single shot then all shots.
4. Implement moving-shot generation for single shot then all shots.
5. Add documented deterministic fallback when video generation unavailable.
6. Implement multi-candidate music generation + selection mechanism.
7. Integrate generated media into assembly flow replacing placeholders.
8. Implement DAG builder/executor with bounded concurrency.
9. Implement task fingerprinting with relevant-input scoping.
10. Implement cache + invalidation engine with SPEC invalidation examples.
11. Implement retry/backoff and `Retry-After` handling.
12. Implement resume/recovery and idempotent task persistence.
13. Implement per-shot selective regeneration and dry-run reason output.

### Expected modules/files
- `src/heritage_short/ports/image_generator.py`
- `src/heritage_short/ports/video_generator.py`
- `src/heritage_short/ports/music_generator.py`
- `src/heritage_short/adapters/providers/*` (only approved providers)
- `src/heritage_short/application/generate_shot.py`
- `src/heritage_short/application/select_music_candidate.py`
- `src/heritage_short/workflow/dag_builder.py`
- `src/heritage_short/workflow/executor.py`
- `src/heritage_short/workflow/fingerprint.py`
- `src/heritage_short/workflow/cache.py`
- `src/heritage_short/workflow/retry.py`
- `src/heritage_short/workflow/state_store.py`

### Tests
- Unit: prompt/parameter mapping, fallback selection logic
- Integration: mocked image/video/music adapters, artifact persistence
- Unit: fingerprint correctness, invalidation matrix, retry classification/bounds
- Integration: simulated interruption + resume, selective regeneration
- E2E: complete rough cut with generated media + cache/rerun behavior + one-shot edit invalidation

### Acceptance criteria
- visual output exists for all shots
- selected music integrated beneath narration
- fallback path documented and test-covered where needed
- DAG dependency execution works with bounded concurrency
- dry-run explains cache hit/miss/invalidation decisions
- selective regeneration invalidates only dependent tasks/artifacts
- resume/recovery preserves successful artifacts

### Definition of done
- rough cut includes generated visuals + selected score and workflow-engine reliability behavior required by SPEC

---

## Phase 3 — Final edit and reproducible release

### Objectives
- Complete final production-quality outputs and release evidence on top of Phase 2 workflow engine.

### Features/components
- final audio processing and subtitle finishing
- final 9:16 and 16:9 exports
- reproducibility hardening and clean-clone evidence

### Dependencies
- Phase 2 generated-media + workflow-engine pipeline

### Concrete tasks
1. Finalize subtitle policy controls (line limits/CPS/safe areas).
2. Finalize audio normalization defaults: -16 LUFS, -1 dBTP (configurable) with measured reporting.
3. Finalize FFmpeg assembly manifest and dual-aspect exports.
4. Complete release documentation and reproducible clean-clone run evidence.

### Expected modules/files
- `src/heritage_short/adapters/ffmpeg/final_assembler.py`

### Tests
- Integration: final assembly compliance (subtitles/audio/end card)
- E2E: dual exports generated, release reproducibility checks

### Acceptance criteria
- final outputs satisfy format, subtitle, and audio requirements
- release evidence demonstrates clean-clone reproducibility path

### Definition of done
- final production outputs (9:16 and 16:9) produced with required metadata/log evidence

---

## Phase 4 — Benchmark

### Objectives
- Run human-only blinded comparative benchmark.

### Features/components
- benchmark scenario matrix with comparable settings
- blind review packaging
- review capture (preferences + qualitative comments)
- separate operational metrics reporting

### Dependencies
- Phase 3 complete

### Concrete tasks
1. Define benchmark cases and comparability constraints.
2. Run equivalent open vs frontier model cases where possible.
3. Hide model/provider identities in review packs.
4. Collect responses from at least five human reviewers.
5. Produce report with preference counts + comments.
6. Record cost/latency/failure separately from subjective quality.

### Tests
- validation of benchmark config and anonymization
- report generation completeness checks

### Acceptance criteria
- no AI/automated subjective scoring used
- comparability gaps explicitly documented

### Definition of done
- benchmark report ready for review and linked to decisions

---

## Phase 5 — MCP integration (optional; Implemented & Offline-Verified)

### Objectives
- Expose safe MCP tools over existing use cases via stdio transport.

### Dependencies
- Phase 3 complete (or later); optional `mcp` extra (`pip install -e '.[mcp]'`). Core CLI remains usable without `mcp` installed.

### Implemented components
- `src/heritage_short/interfaces/mcp/server.py` (`HeritageShortMcpToolkit`, `MCP_TOOL_SCHEMAS`, `create_mcp_server`, `run_stdio_server`, `resolve_workspace_path`)
- `heritage-short mcp` guarded CLI command
- Exposed tools: `validate_storyboard`, `plan_film`, `generate_shot`, `run_film`, `get_run_status`
- Tests in `tests/unit/test_phase5_mcp.py` verifying tool schemas, workspace confinement, secret redaction, optional dependency isolation, and mocked SDK startup. Live external MCP client testing with `mcp` installed remains pending `pip install -e '.[mcp]'`.

---

## Phase 6 — Family-facing web application (optional)

### Objectives
- Provide lightweight local web UX over existing use cases.

### Dependencies
- Phase 3 complete (or later)

### Features/components
- simple story submission
- storyboard preview/edit/approval
- progress and preview pages
- pre-run resource estimate display
- responsive, accessible, warm heritage-inspired design

### Concrete tasks
1. Add web optional dependency group and guarded startup.
2. Implement local-only FastAPI routes/pages tied to use cases.
3. Enforce approval gate before expensive generation.
4. Add upload constraints and privacy-safe handling.
5. Keep UI minimal; avoid admin dashboard expansion.

### Tests
- route/use-case integration tests
- tests for operation without FastAPI installed
- accessibility and responsive checks (basic)

### Acceptance criteria
- non-technical user can submit, review/approve, run, and inspect outputs locally
- CLI remains fully functional with web disabled

### Definition of done
- optional local web interface documented and stable

### Implementation status
- Implemented as an optional `.[web]` interface (`src/heritage_short/interfaces/web/`) launched via `heritage-short web` (default `127.0.0.1:8000`), delegating to existing application use cases (`draft_generator`, `draft_approver`, `validator`, `planner`, `film_runner`, `export_runner`), enforcing CSRF, workspace/runtime path confinement, input size limits, secret redaction, and the human approval gate, with offline verification in `tests/unit/test_phase6_web.py`.

## 4. Provider selection gate (must precede adapter implementation)

Provider candidates remain candidates only. No provider adapter implementation proceeds until explicit shortlist approval after verification.

Required verification fields per modality:
1. API availability/accessibility (verified/unverified)
2. hosted API vs local execution
3. open-source vs proprietary status
4. pricing + free-tier details
5. quotas/rate limits
6. output quality/capabilities
7. reference-image and character-consistency support where relevant
8. licensing restrictions for personal/commercial use
9. local execution requirements and GPU requirements

ACE-Step remains preserved as a music-generation candidate.

Additional gating clarification:
- Phase 1A allows mocked-provider validation only.
- Real provider adapter implementation/execution begins only after explicit shortlist approval for the relevant modality.
- Approval is required only for providers actually used by the selected execution path.
	- Example: manual storyboard path does not require LLM provider approval.
	- Example: real narration generation requires approval of the selected TTS provider.

## 5. Requirements traceability matrix (SPEC FR mapping)

| SPEC FR | Requirement summary | Phase | Acceptance test evidence |
|---|---|---|---|
| FR-01 | Versioned storyboard schema and validation | Phase 0 | Unit schema tests + validate CLI integration |
| FR-02 | Optional script/storyboard generation via LLM adapter, validation, bounded repair, human approval, invocation logging | Phase 1A/1B | Unit/integration tests for parse/validation/approval + mocked e2e (1A) + approved-provider run evidence (1B) |
| FR-03 | Reference sheet generation/ingest, conditioned keyframe generation, per-shot regeneration, deterministic artifact paths | Phase 2 | Integration tests for reference/keyframe generation and deterministic per-shot artifact persistence |
| FR-04 | Moving-shot generation via adapter, metadata logging, per-shot retry/regeneration, deterministic fallback if unavailable | Phase 2 | Integration tests for video generation metadata + fallback behavior tests |
| FR-05 | Original instrumental score, multi-candidate generation, selection mechanism, optional song mode support | Phase 2 (instrumental baseline), optional extension for song mode | Candidate generation/selection integration tests + documented selection evidence |
| FR-06 | Narration generation, duration measurement, English subtitles/translation review path, manual subtitle correction support | Phase 1A/1B (baseline), Phase 3 (final timing/styling) | Phase 1 e2e radio cut tests + subtitle edit/validation tests |
| FR-07 | FFmpeg assembly: ordering, trim/pad rules, timing sync, ducking, fades, subtitle burn-in, loudness normalization/reporting, end card, dual exports, assembly manifest | Phase 1A (basic assembly), Phase 2 (workflow-integrated rough cut), Phase 3 (final assembly) | FFmpeg integration tests + dual-aspect e2e + assembly-manifest checks |
| FR-08 | Selective regeneration and precise invalidation | Phase 2 | Invalidation matrix unit/integration tests + dry-run reason output |
| FR-09 | Retry/resume/recovery/idempotent persistence | Phase 2 | Failure simulation + resume integration tests |
| FR-10 | JSONL model-invocation logging fields + run summaries with cost/latency/cache/failure context | Phase 0 (logging skeleton), Phase 2 (workflow coverage), Phase 3 (release reporting) | JSONL field/schema tests + run-summary integration checks |
| FR-11 | CLI operations equivalent to required commands and one-command full pipeline execution | Phase 0 (foundation), Phase 1A (documented radio-cut command), Phase 3 (final full pipeline) | CLI parsing/behavior tests + e2e command tests + clean-clone run checklist |
| FR-12 (optional) | Optional showcase page/space with safe disclosure and no secret/data leakage | Optional post-core (Phase 6 or later) | Optional acceptance checklist and security/content checks |

### NFR, deliverable, and acceptance-trace additions

| Spec group | Requirement summary | Phase mapping | Evidence |
|---|---|---|---|
| NFR-01 | Maintainability: cohesive modules, typed models, provider isolation | Phase 0–3 | Module boundaries + typed models + adapter-only provider imports |
| NFR-02 | Reproducibility: pinned deps, versioned prompts/cache logic, tool versions | Phase 0,2,3 | Pinned requirements + version capture + rerun/cache tests |
| NFR-03 | Portability: local + explicit artifact handoff for remote GPU workflows | Phase 0–3 | Documented artifact paths/manifests and no hidden notebook state |
| NFR-04 | Security/privacy: env secrets, no secret logging/commit | Phase 0–3 | `.env.example`, `.gitignore`, redaction tests/log checks |
| NFR-05 | Cost/quota awareness: draft modes, explicit expensive stages, measured latency/cost basis | Phase 0,1,2,3 | Run logs and summary fields + dry-run/no paid call behavior |
| NFR-06 | Quality: continuity/intelligibility/subtitle correctness/no broken outputs | Phase 1,2,3 | Audience-test evidence + media validation and e2e output checks |
| Deliverable 4.1 | Final film requirements (duration, narration, subtitles, music, disclosure, dual aspect) | Phase 3 | Final output verification checklist + e2e tests |
| Deliverable 4.2 | Pipeline acceptance (contracts, cache reuse, selective invalidation, retries, logging, one-command) | Phase 0–3 | Integration/e2e tests + run logs + clean-clone checklist |
| Deliverable 4.3 | Repository/doc evidence set | Phase 0–3 (+4–6 optional) | Required files and documentation completion checklist |

Notes:
- FR-12 remains optional and must not delay Phases 0–3.
- All FRs remain in scope; none are dropped.

## 6. Cross-phase quality gates

- no secrets committed
- provider SDK imports confined to adapters
- dry-run never calls paid/quota-limited providers
- successful artifacts preserved on downstream failure
- documentation updated with each phase

## 6.1 Development conventions

- Naming and typing:
	- `snake_case` modules/functions, `PascalCase` classes, explicit type hints
		on public APIs and ports.
	- prefer typed models for task inputs/outputs and manifests.
- Error handling boundaries:
	- domain exceptions for invariants/validation,
	- application exceptions for orchestration decisions,
	- normalized adapter exceptions for provider/tool failures.
- Config/secrets:
	- typed settings via `pydantic-settings`; secrets from env or ignored local `.env` only.
	- never persist secrets in manifests or logs.
- Structured logging:
	- JSONL records with stable schemas and run/task correlation identifiers.
	- redact or omit sensitive payloads/headers.
- Provider adapter conventions:
	- keep provider SDK imports inside adapters,
	- map provider-specific payloads to provider-neutral contracts,
	- record provider/model/params/latency/cost-basis metadata.
- Testing strategy:
	- unit (domain/workflow logic),
	- integration (mocked adapters + fixture media),
	- contract (port-adapter conformance),
	- e2e (artifact outputs, manifests, rerun behavior).
- Documentation/versioning:
	- update planning and evidence docs per phase,
	- version prompts and schema/contract changes,
	- keep FR traceability and test evidence current.

## 7. Remaining unresolved decisions

1. Final provider/model selection per modality after live verification
2. Web rendering implementation detail (minimal server-rendered vs lightweight client enhancement)
3. Practical video-generation route for constrained GPU/budget environments
4. Benchmark scenario breadth under timeline limits
