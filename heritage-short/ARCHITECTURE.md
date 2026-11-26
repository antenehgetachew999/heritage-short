# Heritage Short — Architecture

## 1. Purpose

This document translates [SPEC.md](SPEC.md) into implementation architecture. [SPEC.md](SPEC.md) is authoritative.

## 2. Confirmed architecture and constraints

- Modular Monolith
- Hexagonal Architecture (ports/adapters)
- Dependency-aware DAG workflow runner
- Local-first filesystem persistence
- Primary interface: Python CLI
- Optional interfaces: MCP and local web app
- No microservices, database, message broker, or distributed workflow infrastructure

## 3. Dependency ownership rules

1. Domain owns business concepts and invariants; it must not depend on `application`, `workflow`, `adapters`, `infrastructure`, `interfaces`, `bootstrap`, or external provider/UI SDKs.
2. Application owns use cases and application-facing ports/abstractions (`src/heritage_short/application/ports/`), and must not depend on `adapters`, `workflow`, `infrastructure`, `interfaces`, `bootstrap`, or external provider/UI SDKs.
3. Application defines workflow execution and repository abstractions (`WorkflowEnginePort`, `RunRepositoryPort`, `ArtifactRepositoryPort`).
4. Workflow implements application-defined workflow abstractions (`WorkflowDagBuilder`, `WorkflowExecutor`, `WorkflowFingerprintBuilder`, `WorkflowCacheStore`, `RetryPolicy`) and must not depend on `adapters`, `infrastructure`, `interfaces`, `bootstrap`, or external provider/UI SDKs.
5. Provider/media capability ports (`src/heritage_short/ports/`) and application ports (`src/heritage_short/application/ports/`) must remain provider-neutral and filesystem-implementation-free.
6. Adapters implement provider/tool/persistence ports.
7. CLI, MCP, and web are inbound adapters calling application use cases.
8. Bootstrap (`src/heritage_short/bootstrap/wiring.py`) performs explicit composition-root wiring across `application`, `workflow`, `adapters`, `infrastructure`, and `ports`, and must not import `interfaces`.
9. Application/workflow must avoid circular imports.

## 4. Layer boundaries

### Domain (`src/heritage_short/domain`)
- Storyboard, shot, task, artifact, run concepts and invariants.

### Application (`src/heritage_short/application`)
- Use cases (`validate`, `plan`, `run_film`, `generate_storyboard_draft`, `approve_storyboard`).
- Application-owned abstractions in `src/heritage_short/application/ports/`:
  - `workflow_engine.py`: `WorkflowEnginePort`, task/DAG/dry-run/execution contracts, and provider-neutral task errors.
  - `repositories.py`: `RunRepositoryPort` (including workspace preparation and atomic summary persistence) and `ArtifactRepositoryPort`.

### Workflow (`src/heritage_short/workflow`)
- Concrete implementation of workflow abstraction (`WorkflowDagBuilder`, `WorkflowExecutor`, `WorkflowFingerprintBuilder`, `WorkflowCacheStore`, `RetryPolicy`).
- DAG execution (`validate_storyboard` -> `global.prepare_reference_sheet` & per-character `character.<id>.prepare_reference_sheet` -> per-shot visual/narration branches + music branch -> `assemble_final`), bounded concurrency, content-hashed reference-asset and upstream-bundle-hash fingerprints, immutable cache with self-healing on corrupt/missing outputs, retry/backoff/`Retry-After`, isolated staging + atomic publication, and dry-run explanations.
- Persistent resume/recovery (`state_store.py`) and selective shot/stage invalidation CLI flags belong to Increment 4+.

### Ports (`src/heritage_short/ports` and `src/heritage_short/application/ports`)
- Split intentionally by ownership:
  - `src/heritage_short/application/ports/`: application-owned orchestration and persistence contracts (`WorkflowEnginePort`, `RunRepositoryPort`, `ArtifactRepositoryPort`).
  - `src/heritage_short/ports/`: provider/tool capability contracts (`SpeechGeneratorPort`, `StoryboardGeneratorPort`, `RadioCutAssemblerPort`, `SubtitleWriterPort`, and future Phase 2 image/video/music ports).

### Adapters (`src/heritage_short/adapters`)
- Provider adapters (mock + local TTS), FFmpeg radio-cut adapter, SRT subtitle writer, filesystem manifests/repositories (`RunRepository`, `ArtifactRepository`).

### Infrastructure (`src/heritage_short/infrastructure`)
- `Settings` (`pydantic-settings` env/`.env` config) and `JsonlLogger` (append-only `runs.jsonl` with key redaction).

### Interfaces (`src/heritage_short/interfaces`)
- `cli/` required, `mcp/` optional, `web/` optional.

### Bootstrap (`src/heritage_short/bootstrap`)
- Explicit composition-root wiring for use cases + workflow + adapters + settings.
- No DI framework required.

### Observability & Logging Boundaries (FR-10)
- **CLI adapter (`interfaces/cli/`):** logs command-level invocation/completion/failure summaries to `runs.jsonl`.
- **Workflow engine (`workflow/executor.py`):** emits provider-neutral `WorkflowTaskStateEvent` lifecycle notifications (`pending`, per-attempt `running`, `cached`, `succeeded`, `failed`, `skipped`) via `on_task_state_change` and returns `WorkflowTaskExecutionRecord`s without importing `infrastructure/logging_jsonl.py`.
- **Application `EventSink` bridge (Increment 4+):** once workflow-backed film/stage execution and persistent task state are wired into application use cases, an `EventSink` port will subscribe to `WorkflowTaskStateEvent` and provider invocation metadata to persist structured FR-10 task/retry/cache/cost records into `runs.jsonl`.

## 5. Dependency model

### 5.1 Compile-time dependency direction

```text
interfaces (cli/mcp/web) -> application
application -> domain + application/ports + ports
workflow -> application/ports + domain
adapters -> ports + application/ports + external SDKs/tools
bootstrap -> application + workflow + adapters + infrastructure + ports
domain -> (no dependency on outer layers or external provider/UI SDKs)
```

### 5.2 Runtime execution flow

```text
CLI/MCP/Web request
    |
    v
Application use case
    |
    v
Workflow abstraction call
    |
    v
Workflow implementation (bound in bootstrap)
    |
    v
Port calls (abstractions)
    |
    v
Injected adapters
    |
    v
Provider APIs / FFmpeg / Filesystem
```

## 6. Phase allocation (SPEC-aligned)

- Phase 0: Foundation.
- Phase 1: Radio cut and first playable film (Phase 1A offline fixtures/mocks, Phase 1B real approved providers).
- Phase 2: Visual generation **and full workflow-engine capabilities from SPEC**:
  - DAG execution/dependency management
  - task-level fingerprints
  - cache/selective invalidation
  - bounded concurrency
  - retry/failure handling
  - resume/recovery
  - per-shot selective regeneration
  - dry-run plan with cache hit/miss/invalidation reasoning
- Phase 3: Final edit, quality improvements, reproducible release.
- Phase 4: Benchmark.
- Phase 5: MCP integration.
- Phase 6: Family-facing web app.

## 7. Packaging and dependency policy

- `pyproject.toml` is canonical project/dependency config.
- `requirements.txt` and `requirements-dev.txt` are pinned install files synchronized from canonical dependency definitions.
- MCP and FastAPI remain optional extras.

## 8. Provider policy

- Provider shortlist is provisional.
- Real provider adapter implementation requires verification + explicit approval.
- Approval scope is execution-path specific (manual storyboard path does not require LLM approval; real narration requires approved TTS).

## 9. Standards and conventions

- Audio defaults (configurable): -14 LUFS integrated, -1 dBTP max true peak, measured/reported.
- Subtitles defaults (configurable): SRT source, English burn-in, max 2 lines, ~42 chars/line, 15–20 CPS, safe-area aware for 9:16 and 16:9.
- Human-only benchmark quality scoring with blinded reviewers (>=5); operational metrics reported separately.

## 10. Open decisions

1. Final provider/model choices after live verification.
2. Final web rendering detail.
3. Final constrained-environment video-generation route.
4. Final benchmark scenario scope.

<!-- Legacy content below is superseded by the canonical sections above and intentionally ignored.
# Heritage Short --- Agent Implementation Specification

> **Purpose:** This is the single source-of-truth implementation brief
> for GitHub Copilot (or another coding agent). Read this file before
> changing code. Implement the system incrementally, preserve the
> requirements, and do not silently invent provider capabilities or
> claim a feature works until it has been tested.
>
> **Project status:** Requirements consolidated from the supplied
> *AI-Content Generation: The Heritage Short* brief, with additional
> engineering ceilings selected as optional, explicitly scoped
> extensions.
>
> **Architecture status:** **Confirmed by the project owner.** Use a
> spec-driven modular monolith, hexagonal (ports-and-adapters) boundaries,
> and a dependency-aware DAG workflow runner. Run locally through a Python
> CLI using `pip` + `venv`. Add MCP, model benchmarking, and a local
> family-facing web application as interfaces/capabilities over the same
> application core. Do not split the first version into microservices.

------------------------------------------------------------------------

## 1. Product vision

Build a reproducible, code-driven AI content-generation studio that
turns one validated `storyboard.json` into a complete 60--90 second
short film about a meaningful person, place, or story.

The system must orchestrate multiple specialized generative models and
deterministic media-processing tools. The film is the user-facing
output; the pipeline, its engineering quality, its evidence, and its
documentation are equally important deliverables.

A stranger must be able to:

1.  Clone the public repository.
2.  Install the documented dependencies and configure required secrets.
3.  Run one documented command (preferably `make film`).
4.  Regenerate the film from the storyboard.
5.  Inspect intermediate artifacts, execution logs, costs, experiments,
    and failures.

The pipeline must support selective regeneration. Editing one shot must
not trigger expensive regeneration of unrelated shots or stages.

## 2. Goals and non-goals

### 2.1 Required goals

-   Produce a 60--90 second film.
-   Export both vertical 9:16 and horizontal 16:9 MP4 versions.
-   Generate narration in a language chosen for the film.
-   Include English subtitles.
-   Generate an original musical score.
-   Mix music under narration using audio ducking.
-   Include a visible end card disclosing AI generation.
-   Use `storyboard.json` as the shared contract for all pipeline
    stages.
-   Validate the storyboard against a versioned JSON Schema before
    execution.
-   Generate a character/style reference sheet and use it to condition
    shot keyframes.
-   Generate keyframes, moving shots, music, narration, and final
    assembly.
-   Cache generated outputs using hashes of all relevant inputs and
    parameters.
-   Retry transient failures safely and preserve successful stage
    outputs.
-   Record every model invocation in `runs.jsonl`.
-   Keep credentials and private information out of source control.
-   Document audience intent, user tests, experiments, failures, costs,
    architecture, ethics, and model/output licences.
-   Provide a clean-clone, one-command execution path.
-   Provide a walkthrough of no more than five minutes demonstrating
    architecture, a difficult decision, and selective regeneration of
    one shot.
-   Provide a separate written report and public post as described in
    the source brief.

### 2.2 Non-goals for the first release

-   Training a foundation model from scratch.
-   Building a distributed microservice fleet.
-   Requiring a database or message broker when local file-based state
    is sufficient.
-   Requiring a web UI to complete the core assignment.
-   Automatically publishing to social platforms.
-   Claiming deterministic output from providers that do not guarantee
    deterministic inference.
-   Treating every suggested ceiling feature as mandatory for the
    minimum viable submission.

## 3. Users and operating model

### Primary operator

A developer who supplies or edits a storyboard, configures providers,
runs the pipeline, reviews generated artifacts, and publishes the
finished film.

### Secondary audience

The intended viewers of the film: family, community, or another audience
identified in `DESIGN.md`.

### Operating modes

The implementation should support:

-   **Full run:** Execute all required stages, reusing valid cached
    artifacts.
-   **Stage run:** Execute one stage and its prerequisites if required.
-   **Shot run:** Execute or regenerate one selected shot and only its
    downstream dependants.
-   **Dry run / plan:** Validate inputs and show which tasks would run,
    be skipped from cache, or be blocked. Must not call paid or
    quota-limited providers.
-   **Resume:** Continue after interruption using persisted artifacts
    and execution state.
-   **Local assembly:** Assemble existing artifacts without calling
    generative providers.
-   **Smoke test:** Make a minimal test call to configured providers and
    record latency/status, where safe and affordable.

## 4. Deliverables and acceptance criteria

### 4.1 Film

The final film must:

-   Be 60--90 seconds in duration (the end card may be included in the
    total runtime).
-   Tell a coherent story about a person, place, or story meaningful to
    the creator/family.
-   Include narration in the selected language.
-   Include English subtitles.
-   Include an original score.
-   Duck the score beneath narration so speech remains intelligible.
-   Include a visible AI-generated-content disclosure end card.
-   Be exported as:
    -   Vertical 9:16 MP4.
    -   Horizontal 16:9 MP4.
-   Use appropriate safe areas so subtitles and important visual content
    are not hidden by platform UI or cropped.
-   Preserve provider provenance metadata/watermarks where applicable;
    do not remove or falsify provenance.
-   Be reviewed by the intended audience in two rounds.

### 4.2 Pipeline
This document translates the requirements in [SPEC.md](SPEC.md) into an implementation architecture. [SPEC.md](SPEC.md) remains authoritative.
Acceptance criteria:

## 2. Confirmed architecture and constraints
-   Schema validation occurs before any generation call.
## 3. Dependency ownership rules
-   A successful output is persisted before the next expensive operation
## 4. Layer boundaries
-   A rerun reuses outputs whose dependency fingerprints have not
## 5. Dependency model
-   A change to one shot only invalidates that shot's affected outputs
## 6. Phase-aligned capability allocation (SPEC-aligned)
-   Failed tasks can be retried without losing successful outputs.
## 7. Persistence and observability
    seed (if supported), latency, status, and cost or an explicit
## 8. Packaging and dependency management
-   No secrets are committed.
## 9. Provider policy
-   A clean clone can follow the README to reproduce the run, subject to
## 10. Media standards (configurable defaults)

## 11. Benchmark policy

## 12. Development conventions

## 13. Project structure
-   `storyboard.json`
## 14. Open decisions requiring approval
-   `pipeline/` stage implementations
-   `runs.jsonl`
-   `outputs/` generated artifacts (or documented artifact storage if
    repository size is impractical)
-   `DESIGN.md`
-   `ARCHITECTURE.md`
-   `EXPERIMENTS.md`
-   `FAILURES.md`
-   `COSTS.md`
-   `ETHICS.md`
-   `REPORT.md` or a separately submitted PDF/Word report

Also include tests, dependency lock/configuration, environment template,
and build/run commands.

## 5. Functional requirements

### FR-01 --- Storyboard contract

Create a versioned JSON Schema and a sample `storyboard.json`.

The storyboard must represent, at minimum:

-   Schema version.
-   Project metadata: project ID, title, language, intended audience,
    creative intent, target duration.
-   Global visual style and continuity notes.
-   Character definitions and reference asset locations/identifiers.
-   Ordered shots, each with:
    -   Stable shot ID.
    -   Sequence/order.
    -   Intended duration.
    -   Narrative purpose or beat.
    -   Visual description.
    -   Image/keyframe prompt.
    -   Motion/video prompt.
    -   Narration text.
    -   Music cue or mood information where relevant.
    -   Optional negative prompt only where the selected provider
        supports it.
    -   Optional per-shot generation overrides.
-   Music specification: instrumental/song mode, mood, genre/style
    descriptors, instruments, tempo/key if known, target duration, and
    lyrics when song mode is selected.
-   Narration settings: language, voice selection, delivery/style
    instructions, and pronunciation notes.
-   Subtitle settings and English subtitle text/translation strategy.
-   End-card disclosure text.
-   Output settings for vertical and horizontal formats.
-   Generation configuration that is safe to commit (no secrets).

The schema must reject invalid structures, missing required fields,
duplicate shot IDs, invalid durations, and unsupported enum values. Keep
provider-specific optional parameters in typed, documented extension
objects rather than scattering arbitrary fields.

The schema must be validated in code before every pipeline run and
whenever the storyboard is edited through project tooling.

### FR-02 --- Script and storyboard generation

Provide an optional LLM-assisted command to turn a human story brief
into a storyboard draft.

Requirements:

-   Use an LLM provider adapter; do not couple orchestration code
    directly to one vendor SDK.
-   Prompt for structured output (JSON/schema-constrained output where
    supported).
-   Parse and validate the returned JSON.
-   If invalid, produce a useful validation error and optionally perform
    a bounded repair attempt.
-   Never silently accept invalid or fabricated fields.
-   Preserve human review: generated storyboard is a draft until the
    operator approves it.
-   Record model, prompt/template version, parameters, latency, status,
    and cost when available.
-   Do not send sensitive family details to a provider unless the
    operator has assessed its data terms and chosen to do so.

### FR-03 --- Reference sheet and keyframe generation

-   Generate or accept a character/style reference sheet before shot
    keyframes.
-   Persist the reference sheet and its metadata.
-   Use reference conditioning for subsequent keyframes when supported
    by the selected provider.
-   Generate a keyframe for every shot.
-   Store prompts, seed, provider/model, dimensions, and artifact
    metadata.
-   Support per-shot regeneration.
-   Keep generated files in stable, deterministic paths based on project
    and shot IDs.
-   If reference conditioning is unsupported by a provider, record the
    limitation and use the best documented fallback; do not claim
    equivalent consistency.

### FR-04 --- Moving-shot generation

-   Use image-to-video generation where available: keyframe + motion
    prompt -\> short video clip.
-   Support the selected model/provider through an adapter.
-   Record resolution, frame rate, duration, seed (if supported),
    parameters, latency, GPU time where measurable, and failure details.
-   Allow lower-resolution draft generation to conserve GPU quota.
-   Persist each successful clip immediately.
-   Support per-shot retry and regeneration.
-   If video generation is unavailable, provide a documented fallback
    that animates still keyframes using deterministic pan/zoom (Ken
    Burns-style) and transitions through FFmpeg.
-   Mark fallback outputs clearly in logs and documentation.

### FR-05 --- Music generation

-   Generate an original instrumental score by default.
-   Support multiple candidates (three is a useful default,
    configurable).
-   Persist all candidates and their metadata until a selection is made.
-   Provide a simple review/selection mechanism (configuration file or
    CLI selection is sufficient).
-   Record why the selected candidate was chosen in `EXPERIMENTS.md` or
    `COSTS.md`.
-   Support optional song mode as a ceiling feature, with lyrics,
    language, timed captions, and pronunciation evaluation.
-   Do not assume every language is supported equally; evaluate and
    document quality.

### FR-06 --- Narration and translation

-   Generate narration audio from storyboard narration text.
-   Support the selected language and voice/style instructions.
-   Store per-shot narration segments or a well-defined combined
    narration artifact with timing metadata.
-   Measure actual TTS duration; do not rely only on estimated word
    counts.
-   Generate English subtitles. If translation is AI-assisted, retain
    source text and translation for review.
-   Allow manual correction of subtitle text and timing.
-   Listen to and review generated narration, especially for
    under-supported languages and names.
-   Voice cloning or replication of an identifiable real person requires
    that person's recorded, informed consent documented in `ETHICS.md`.

### FR-07 --- Assembly and export

Use FFmpeg as the default deterministic media assembly engine.

The assembly stage must:

-   Order clips according to storyboard sequence.
-   Trim/pad clips to the intended edit duration using documented rules.
-   Support transitions where configured.
-   Synchronize narration and visual timing.
-   Mix original music beneath narration.
-   Implement ducking (for example, FFmpeg sidechain compression) or a
    tested equivalent.
-   Apply fades where appropriate.
-   Generate and burn in English subtitles.
-   Respect safe areas for vertical and horizontal exports.
-   Normalize loudness using a documented target and measure/report the
    result.
-   Avoid clipping and preserve adequate true-peak headroom.
-   Add a visible AI disclosure end card.
-   Export H.264 MP4 (unless a justified alternative is documented).
-   Produce both 9:16 and 16:9 outputs from the same storyboard and
    source artifacts.
-   Save an assembly manifest containing input artifacts, settings, tool
    version, and output paths.

Assembly should be deterministic for the same inputs and tool versions
as far as FFmpeg and the chosen codecs permit.

### FR-08 --- Selective regeneration

Implement dependency-aware caching.

At minimum, fingerprint each task using:

-   Stage name and implementation/cache version.
-   Relevant storyboard fields only.
-   Prompt/template version.
-   Provider and model identifier.
-   Generation parameters.
-   Seed when supported.
-   Reference asset content hashes.
-   Relevant upstream artifact hashes.
-   Relevant tool versions where they affect output.

Expected invalidation examples:

  -----------------------------------------------------------------------
  Change                              Expected invalidation
  ----------------------------------- -----------------------------------
  Change narration text for shot 4    Shot 4 TTS/subtitle timing and
                                      final assembly; not its
                                      keyframe/video unless those
                                      explicitly depend on narration

  Change shot 4 image prompt          Shot 4 keyframe, shot 4 video, and
                                      final assembly

  Change shot 4 motion prompt         Shot 4 video and final assembly;
                                      not keyframe

  Change global character reference   All dependent keyframes and their
                                      video clips, then assembly

  Change music prompt                 Music candidates/selected score and
                                      final assembly; not images/videos

  Change subtitle translation         Subtitle artifact and final
                                      assembly only

  Change output aspect ratio settings Affected assembly export only

  Change FFmpeg assembly settings     Assembly only

  Change unrelated shot 4 metadata    Only tasks whose declared inputs
                                      include the changed field
  -----------------------------------------------------------------------

Do not hash the entire storyboard for every stage. That would invalidate
unrelated work. Define explicit task inputs/dependencies.

Provide a `--force` option to bypass cache for selected tasks, and a
`--plan` option to explain cache decisions.

### FR-09 --- Resilience and recovery

-   Use bounded retries for transient errors (network errors, 429/rate
    limits, 5xx, temporary provider/GPU unavailability).
-   Use exponential backoff with jitter where appropriate.
-   Respect provider `Retry-After` instructions.
-   Do not blindly retry permanent errors (invalid request, unsupported
    model, invalid credentials).
-   Make task execution idempotent where possible.
-   Persist task status and output metadata atomically.
-   Preserve completed artifacts when a later task fails.
-   Support resuming a run after process interruption.
-   Capture actionable failure context without logging secrets or
    private prompt content unnecessarily.
-   Record failures and remediation in `FAILURES.md`.

### FR-10 --- Run logging and cost measurement

Append one JSON object per model invocation to `runs.jsonl`.

Recommended fields:

-   `timestamp`
-   `run_id`
-   `task_id`
-   `stage`
-   `shot_id` (nullable for global tasks)
-   `provider`
-   `model`
-   `operation`
-   `parameters`
-   `seed` (nullable / unsupported where not available)
-   `input_fingerprint`
-   `latency_ms`
-   `status`
-   `attempt`
-   `cost_amount` (nullable)
-   `cost_currency` (nullable)
-   `cost_basis` (actual, published list price, free-tier, estimated,
    unknown)
-   `gpu_seconds` or `gpu_minutes` (nullable)
-   `output_artifacts`
-   `error_code` and safe error summary (nullable)

Use JSON Lines: one valid JSON object per line. Appending must not
corrupt prior records. Do not invent costs. If a provider is free or
usage is not metered, record the basis accurately rather than pretending
the cost is zero when it is unknown.

Also provide a run summary with total elapsed time, provider usage,
estimated/actual cost, GPU time, cache hits/misses, successes/failures,
and output locations.

### FR-11 --- CLI and one-command execution

Provide a documented CLI. Exact syntax may be chosen during
implementation, but support equivalent operations to:

``` bash
make setup
make validate
make plan
make film
make film SHOT=shot_004
make film STAGE=narration
make assemble
make smoke-test
```

The one-command full pipeline should be `make film` or a documented
equivalent.

The CLI must return non-zero exit codes for validation errors or
unrecoverable failures and clear messages for skipped/cached tasks.

### FR-12 --- Showcase (optional baseline extension)

A static project page or Hugging Face Space may show:

-   Film preview and download links.
-   Project/story summary.
-   Pipeline stages and selected models.
-   Selected experiment results.
-   AI disclosure.

The showcase must not expose API keys, private source data, consent
records, or internal file paths.

## 6. Non-functional requirements

### NFR-01 --- Maintainability

-   Small, cohesive modules.
-   Clear stage boundaries and typed data models.
-   Provider-specific code isolated behind adapters.
-   No giant script or god object.
-   Avoid unnecessary abstraction and premature framework-building.

### NFR-02 --- Reproducibility

-   Pin Python dependencies.
-   Record provider/model identifiers and relevant parameters.
-   Record seeds where supported.
-   Version prompt templates and cache logic.
-   Record tool versions (Python, FFmpeg, relevant model/runtime
    versions).
-   Explain nondeterministic provider behavior and quota dependencies.

### NFR-03 --- Portability

-   Primary local development on a developer workstation.
-   GPU-heavy model inference may run remotely in Kaggle or Colab.
-   Pipeline must support provider execution split across local and
    remote environments through explicit artifact transfer, not hidden
    notebook state.
-   No assumption that a Kaggle session remains alive.
-   Save outputs to durable storage before session termination.

### NFR-04 --- Security and privacy

-   Secrets from environment variables or an untracked `.env`.
-   Commit `.env.example` with placeholder names only.
-   `.gitignore` must exclude secrets, caches, temporary files, and
    large generated artifacts when appropriate.
-   Never log API keys or authorization headers.
-   Review provider data retention/training terms before sending private
    family information.
-   Minimize personal data sent to third-party models.
-   Consent records must be handled carefully; do not publish sensitive
    identity documents.

### NFR-05 --- Cost and quota awareness

-   Prefer free-tier/open-weight options specified in the source brief
    where currently available.
-   Check provider limits at implementation time; do not assume
    historical free quotas remain unchanged.
-   Provide draft/low-resolution modes.
-   Avoid duplicate calls through caching.
-   Make expensive stages explicit in the plan.
-   Record measured latency, GPU time, and cost basis.

### NFR-06 --- Quality

-   Visual continuity across shots.
-   Understandable narration and correct pronunciation.
-   English subtitle correctness and timing.
-   Speech intelligibility over music.
-   No unintended clipping, black frames, broken files, or missing
    shots.
-   Correct duration and both aspect ratios.
-   Audience feedback documented and reflected in iteration.

## 7. Confirmed architecture

### 7.1 Decisions

| Concern | Confirmed decision | Consequence |
|---|---|---|
| Application architecture | Modular monolith | One Python codebase and process boundary; modules have explicit ownership |
| Design boundaries | Hexagonal architecture | Domain/application code depends on ports, not provider SDKs or UI frameworks |
| Workflow execution | DAG runner | Stage dependencies, caching, retries, resume, and selective regeneration are first-class |
| Execution environment | Local | CLI is the primary entry point; artifacts and run state live in the project workspace |
| Python tooling | `pip` + `venv` | Use `pyproject.toml` for project metadata and a committed, pinned `requirements.txt` for reproducible installation |
| Extensions | MCP, benchmark, web app | All call the same application use cases; none owns business logic or pipeline state independently |
| Persistence | Filesystem + JSON manifests + JSONL | No database or distributed queue in the initial release |

### 7.2 Architectural rules

1. Keep one authoritative implementation of every use case. CLI, MCP, and web routes are thin inbound adapters.
2. Domain and application modules must not import FastAPI, an MCP SDK, provider SDKs, or FFmpeg wrappers.
3. Provider SDKs and external command-line tools are confined to outbound adapters.
4. The workflow runner orchestrates declared tasks; it does not contain story, prompt, or provider-specific business rules.
5. Every task declares its inputs, outputs, dependencies, version, and cache fingerprint.
6. Every expensive or externally billed operation is observable, resumable, and recorded in the run log.
7. Human approval is required at defined review gates, especially before expensive full-film generation and publication.
8. Local web access binds to loopback by default. Do not expose a public server, arbitrary file browser, shell execution, or unauthenticated remote control.

### 7.3 Component boundaries and ownership

#### A. Domain (`domain/`)
Owns stable concepts and rules: `Project`, `Storyboard`, `Shot`, `Task`, `Artifact`, `Run`, `TaskStatus`, validation errors, and state transitions. Defines what a valid task or artifact means. It must be deterministic and provider-neutral.

#### B. Application (`application/`)
Owns user-facing use cases and coordinates domain objects with ports. Initial use cases include `ValidateStoryboard`, `GenerateStoryboard`, `BuildFilmPlan`, `RunFilm`, `RunStage`, `GenerateShot`, `RegenerateFromChange`, `GetRunStatus`, `ApproveStoryboard`, and `RunBenchmark`. It decides *what operation* to perform, not *how a provider performs it*.

#### C. Workflow orchestration (`workflow/`)
Owns DAG construction/execution, dependency resolution, scheduling, bounded concurrency, retry/backoff, cancellation, resume, cache lookup, and invalidation. It receives task definitions and calls application task handlers. It must not know HTTP request objects or provider SDK details.

#### D. Ports (`ports/`)
Define typed interfaces for capabilities, not vendors: `StoryboardGenerator`, `ImageGenerator`, `VideoGenerator`, `MusicGenerator`, `SpeechGenerator`, `Translator`, `MediaAssembler`, `ArtifactRepository`, `RunRepository`, `EventSink`, and `Clock` where needed. Contracts include capability metadata and normalized errors. Avoid one universal `generate()` interface when modalities require different inputs.

#### E. Adapters (`adapters/`)
Implement ports. Provider adapters translate typed requests to provider APIs/CLIs, normalize outputs/errors, and report provider/model/version/parameters. Infrastructure adapters implement filesystem persistence, JSON manifests, JSONL events, and FFmpeg execution. Mock adapters and fixture adapters support tests without network calls or cost.

#### F. Inbound interfaces (`interfaces/`)
- `cli/`: primary interface; commands call application use cases.
- `mcp/`: optional local MCP server, preferably stdio transport for local agent use. Expose narrow, validated tools such as `validate_storyboard`, `plan_film`, `generate_shot`, `run_film`, and `get_run_status`. No arbitrary shell or unrestricted filesystem tools.
- `web/`: optional local web interface for story intake, storyboard review/approval, run progress, and artifact preview. It calls application use cases; it does not invoke providers or mutate manifests directly.

#### G. Benchmark (`benchmark/`)
Owns experiment definitions, comparable run configuration, evaluation metadata, blind-review packaging, and reports. It reuses the same provider ports, artifact store, run logger, and workflow runner as production generation. It must record non-comparable settings rather than imply a false apples-to-apples comparison.

#### H. Infrastructure/configuration (`infrastructure/`, `config/`)
Owns environment loading, secret handling, filesystem paths, manifests, event/run logs, structured logging, and process-level configuration. Secrets are read from environment or an ignored local `.env`; never persisted in manifests or logs.

### 7.4 Dependency direction

```text
                 CLI adapter       MCP adapter       Web adapter
                      \               |               /
                       +------ Application use cases ------+
                                      |
                              Domain model/rules
                                      |
                         Ports (capability contracts)
                                      |
             +------------------------+-----------------------+
             |                        |                       |
       Provider adapters       Filesystem adapters      FFmpeg adapter
             |                        |                       |
       External model APIs      Project workspace        FFmpeg process

                 Workflow DAG coordinates task execution
                 Benchmark reuses the same use cases/ports
```

The diagram is conceptual: application use cases depend on domain and ports; adapters implement ports and are wired at startup. The workflow engine is an application-supporting module, not a second business-logic layer.

### 7.5 Workflow DAG and invalidation

Build a graph from the validated storyboard and configuration. A typical graph is:

```text
validate storyboard
        |
character/style reference
        |
  +-----+---------------------------+
  |                 |               |
shot 1 keyframe   shot 2 keyframe  shot N keyframe
  |                 |               |
shot 1 video      shot 2 video     shot N video
  +-----------------+---------------+
                    |
        +-----------+-----------+
        |                       |
   narration/TTS            music score
        |                       |
        +-----------+-----------+
                    |
       subtitles, timing, audio mix
                    |
             final assembly
                /       \
           9:16 export  16:9 export
```

Independent tasks may run concurrently within configured limits. The exact graph must reflect real dependencies: for example, narration and music can run independently from shot video after storyboard approval.

A task fingerprint must include its task implementation/version, normalized parameters, relevant input content hashes, provider/model identity, and any output-affecting configuration. A changed shot prompt invalidates that shot's keyframe, its dependent video, and final assembly; it must not invalidate unrelated shots, narration, or music. A global style/reference change may invalidate all dependent shot images/videos. Provide a `--dry-run` or plan view that explains cache hits and invalidated tasks before execution.

### 7.6 Local runtime and persistence

- CLI is the canonical entry point and must work without MCP or the web app installed/enabled.
- Store project inputs and generated media under a configurable workspace.
- Use versioned JSON manifests for project/run/task state and append-only `runs.jsonl` for model calls and significant workflow events.
- Write artifacts to temporary paths and atomically promote them when complete; never mark a task successful before its output is validated and recorded.
- Use filesystem locks or equivalent single-writer protection for a project run. Initial scope is one local user/project execution at a time; bounded parallel tasks within that run are allowed.
- Do not add PostgreSQL, Redis, RabbitMQ, Celery, Kubernetes, or a distributed scheduler unless a demonstrated requirement justifies the operational cost.

### 7.7 Python packaging and tooling

Use a standard virtual environment and pip. Do not use Poetry or uv for this project.

```bash
python -m venv .venv
# macOS/Linux
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Maintain `pyproject.toml` for package metadata and tool configuration. Commit a pinned `requirements.txt` (including transitive versions) so a clean clone can reproduce the environment. If dependency groups become unwieldy, use separate pinned files such as `requirements-dev.txt`; do not introduce another package manager. Document the supported Python version and verify it in CI.

### 7.8 Suggested project structure

```text
heritage-short/
├── README.md
├── SPEC.md
├── ARCHITECTURE.md
├── DECISIONS.md
├── pyproject.toml
├── requirements.txt
├── requirements-dev.txt
├── Makefile
├── .env.example
├── .gitignore
├── storyboard.json
├── schema/storyboard.schema.json
├── src/heritage_short/
│   ├── __init__.py
│   ├── domain/                 # entities, value objects, rules, errors
│   ├── application/            # use cases and task handlers
│   ├── workflow/               # DAG, cache, scheduler, retry, resume
│   ├── ports/                  # provider and persistence protocols
│   ├── adapters/               # model, filesystem, FFmpeg implementations
│   ├── interfaces/
│   │   ├── cli/                # required primary interface
│   │   ├── mcp/                # optional local MCP adapter
│   │   └── web/                # optional local web adapter
│   ├── benchmark/              # experiment orchestration and evaluation
│   ├── infrastructure/        # config, manifests, logging, secrets
│   └── prompts/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contract/
│   └── fixtures/
├── pipeline-data/              # local state/cache; normally gitignored
├── outputs/                    # generated media; normally gitignored
├── runs.jsonl
├── DESIGN.md
├── EXPERIMENTS.md
├── FAILURES.md
├── COSTS.md
├── ETHICS.md
└── REPORT.md
```

Keep the first implementation small. Create a module when it has a clear responsibility; do not create empty abstractions merely to mirror the directory tree.

## 8. Spec-driven development workflow

Use SDD as the development process, not as a reason to over-document.

### Step 1 --- Establish the specification

-   Treat this `SPEC.md` as the top-level product requirement.
-   Record unresolved decisions in a short `DECISIONS.md` or an
    Architecture Decision Record (ADR).
-   Do not infer provider APIs or model availability from this document;
    verify current docs before implementation.

### Step 2 --- Break the specification into vertical slices

Recommended order:

1.  Repository skeleton, configuration, CLI, tests.
2.  Storyboard schema and validation.
3.  Run manifest, JSONL logging, artifact store, cache/fingerprints.
4.  LLM storyboard generation.
5.  One-shot image generation.
6.  One-shot video generation or documented fallback.
7.  TTS narration and radio cut.
8.  Music generation and candidate selection.
9.  FFmpeg assembly and both exports.
10. Multi-shot execution, resume, retry, and selective regeneration.
11. Documentation, audience testing, experiments, report, walkthrough.
12. Optional ceiling experiments.

### Step 3 --- For each feature, write a small spec first

Each feature spec should state:

-   User/business outcome.
-   Inputs and outputs.
-   Dependencies.
-   Acceptance criteria.
-   Failure cases.
-   Cache/invalidation behavior.
-   Tests.
-   Documentation/logging impact.

### Step 4 --- Ask Copilot to plan before coding

For each slice, Copilot should: 1. Read `SPEC.md` and relevant decision
records. 2. Inspect the existing code. 3. Propose a concise
implementation plan. 4. Identify affected files and tests. 5. Wait for
approval for architecture-changing work. 6. Implement the smallest
complete slice. 7. Run tests, lint/type checks, and relevant smoke
tests. 8. Summarize changed files, test results, assumptions, and
remaining risks.

### Step 5 --- Keep implementation traceable

-   Link requirements to tests where practical.
-   Update this spec only through deliberate human-approved changes.
-   Update ADRs when architectural decisions change.
-   Do not let generated code silently weaken acceptance criteria.
-   Keep `SPEC.md` authoritative; README explains how to use the
    implemented system.

## 9. Implementation phases and release gates

Implement vertical slices. The CLI and core pipeline must remain usable at every phase. MCP and web interfaces are added only after the underlying use cases are stable.

### Phase 0 --- Repository and local development foundation

**Build**
- Repository skeleton, supported Python version, `venv`, `pip`, `pyproject.toml`, pinned `requirements.txt`, and `requirements-dev.txt`.
- Configuration loader, `.env.example`, secret-safe logging, workspace layout, and `.gitignore`.
- CLI entry point and Makefile targets.
- Storyboard JSON Schema, representative fixture, and validation use case.
- Domain models, artifact repository, run manifest, JSONL event logger.
- Unit-test and lint/type-check setup.

**Exit gate**
- Clean clone can install with documented pip commands.
- `heritage-short validate storyboard.json` succeeds/fails with useful diagnostics.
- `heritage-short plan storyboard.json` prints a deterministic plan without provider calls.
- Tests run offline.

### Phase 1 --- Vertical-slice radio cut

**Build**
- LLM storyboard-generation port and one concrete adapter.
- Human review/approval checkpoint for the storyboard.
- TTS port and one concrete adapter.
- Placeholder visual track and placeholder/temporary music track.
- Minimal FFmpeg assembly for a narrated radio cut with timing/subtitles where feasible.
- Run records with provider/model, request fingerprint, latency, status, and known cost.

**Exit gate**
- One command produces a playable radio cut from an approved storyboard.
- Provider failures are normalized and logged; tests use mocks.
- Show the radio cut to at least three intended audience members and record feedback and changes in `DESIGN.md`.

### Phase 2 --- Visual generation and first real rough cut

**Build**
- Character/style reference generation.
- Image generation for one shot, then all shots.
- Video generation for one shot, then all shots; document a fallback if a chosen video runtime is unavailable.
- Music generation and candidate selection.
- DAG execution, fingerprints, cache, bounded concurrency, retry, resume, and per-shot regeneration.
- Plan output showing dependencies, cache hits, and invalidation reasons.

**Exit gate**
- A complete rough cut contains a visual for every shot and a selected score.
- Editing one shot regenerates only its dependent artifacts and final assembly, not unrelated shots/audio.
- A failed task can be retried/resumed without losing successful artifacts.
- Record provider/model experiments, costs, latency, failures, and quality observations.

### Phase 3 --- Final edit and reproducible release

**Build**
- Final FFmpeg assembly, subtitles, end card, audio ducking/normalization, and timing checks.
- Vertical 9:16 and horizontal 16:9 exports.
- Full integration and clean-clone smoke tests.
- Audience review with at least three intended viewers; document feedback and resulting edits.
- Complete `README.md`, `ARCHITECTURE.md`, `DESIGN.md`, `EXPERIMENTS.md`, `FAILURES.md`, `COSTS.md`, `ETHICS.md`, and report.
- Five-minute maximum walkthrough and publication checklist/AI disclosure.

**Exit gate**
- Required film formats and documentation are complete.
- One-command run from a clean clone is demonstrated, with provider secrets configured outside source control.
- Costs, model choices, failures, licences, consent, and audience feedback are evidenced rather than asserted.

### Phase 4 --- Model benchmark extension

**Build**
- Benchmark scenarios for equivalent shot-generation tasks.
- Run matrix across selected open and frontier models through existing ports/adapters.
- Capture model/version, prompt, parameters, reference inputs, latency, failure rate, estimated/actual cost, and artifact hashes.
- Produce anonymized/blinded review sets and a simple evaluation report.

**Exit gate**
- At least five reviewers complete a blind preference test.
- `EXPERIMENTS.md` explains comparability limitations and what the results changed in the design or model choice.

### Phase 5 --- MCP interface

**Build**
- Local MCP server (stdio transport by default) as a thin adapter over application use cases.
- Narrow tools: `validate_storyboard`, `plan_film`, `generate_shot`, `run_film`, and `get_run_status`.
- Input validation, workspace path confinement, structured responses, and clear long-running task status.
- No arbitrary shell execution, unrestricted path access, or secret-returning tools.

**Exit gate**
- MCP contract tests prove the tools call the same use cases as the CLI.
- MCP can be disabled without affecting CLI or web functionality.

### Phase 6 --- Local family-facing web application

**Build**
- Local web interface for story intake, storyboard preview/edit/review, explicit approval, run progress, and artifact preview.
- Web routes call application use cases; they never call providers or write manifests directly.
- Bind to `127.0.0.1` by default; add authentication and explicit deployment/security design before any network exposure.
- Add upload size/type limits, safe file handling, CSRF protection where applicable, and privacy/retention controls.

**Exit gate**
- A non-technical user can submit a story, review and approve the storyboard, start a run, and inspect progress/results.
- Expensive generation cannot start before required approval.
- CLI continues to work with the web application disabled.

### Delivery priority

The required film pipeline is the priority. The benchmark, MCP, and web application are separate extensions and must not delay Phase 3. Implement them in the order above after the core pipeline is stable. If time is constrained, complete the benchmark and MCP before the web app; keep the web app deliberately narrow.

## 10. Raising the ceiling --- optional extensions

The minimum assignment should be completed before optional work. Choose
one or two extensions and measure them carefully. Insight is more
valuable than adding many unmeasured features.

### CE-01 --- Multilingual versions

-   Create versions in Afaan Oromo, Tigrinya, or Somali where relevant.
-   Verify the current language support of the selected TTS and
    translation models.
-   Have fluent speakers review pronunciation, meaning, tone, names, and
    subtitle quality.
-   Record exact successes and failures; do not claim support based only
    on a provider language list.

### CE-02 --- Song instead of instrumental score

-   Add optional lyrics and song mode to the storyboard.
-   Generate a song using ACE-Step or a verified current alternative.
-   Generate timed lyric captions.
-   Evaluate pronunciation and language quality with fluent speakers.
-   Preserve instrumental score mode as the default.

### CE-03 --- Open model vs frontier model benchmark

-   Generate the same shot with an open model and a frontier model.
-   Keep prompt, reference, dimensions, and other comparable settings
    consistent.
-   Record model/version, cost, latency, failure rate, and parameters.
-   Conduct a blind preference test with at least five people.
-   Document limitations where settings are not directly comparable.
-   Summarize the evidence and what it changed in `EXPERIMENTS.md` and
    `REPORT.md`.

### CE-04 --- CLI or MCP tool

-   Make the pipeline usable by another developer or AI agent.
-   A CLI is the required baseline; an MCP server is optional.
-   If implementing MCP, expose narrow tools such as:
    -   `validate_storyboard`
    -   `plan_film`
    -   `generate_shot`
    -   `run_film`
    -   `get_run_status`
-   Validate all tool inputs and restrict filesystem access to the
    project workspace.
-   Do not expose secrets or arbitrary shell execution.
-   Return structured status and artifact references.

### CE-05 --- Family-facing web application

-   Optional interface for a non-technical relative to provide a story
    and review a storyboard.
-   Keep human approval before expensive generation.
-   Show estimated resource use and progress.
-   Protect private family data.
-   Do not let a web UI become a blocker for the core CLI pipeline.

### CE-06 --- Character LoRA experiment

-   Train a small LoRA only if there is sufficient suitable data and
    consent.
-   Compare consistency before and after training using the same shot
    prompts.
-   Record training data provenance, licence, consent, parameters, GPU
    time, and evaluation.
-   Do not assume a LoRA improves quality; measure it.

### CE-07 --- Audience response analysis

-   After publishing, collect available engagement and qualitative
    feedback.
-   Respect platform terms and viewer privacy.
-   Distinguish correlation from causation.
-   Record what the audience response teaches about story, format,
    language, and sharing.

## 11. Design thinking and audience tests

Complete `DESIGN.md` before generating expensive assets.

Record:

-   Who the film is for.
-   Where/how they will watch (phone/vertical, television/horizontal,
    etc.).
-   What they should feel or understand at the end.
-   Why each shot exists.
-   Key constraints and trade-offs.

### Test 1 --- Radio cut

-   Show narration over placeholder music/black screen to at least three
    people from the intended audience.
-   Ask what they understood, what they felt, where attention dropped,
    and what was unclear.
-   Record feedback without selectively reporting only positive
    comments.
-   Identify specific changes to story, narration, timing, or
    storyboard.

### Test 2 --- Near-final film

-   Show the near-final cut to at least three people from the intended
    audience.
-   Ask about clarity, emotional impact, pacing, narration, subtitles,
    and visual continuity.
-   Record what changed as a result.

## 12. Experiments, failures, and cost evidence

### EXPERIMENTS.md

Aim for about ten useful entries if time permits. Each entry:

-   Hypothesis.
-   Controlled change.
-   Baseline.
-   Result.
-   Evaluation method.
-   Decision/learning.

Examples: prompt specificity, reference conditioning, resolution, seed
variation, model comparison, music candidate comparison, TTS
voice/style, subtitle translation review, cache behavior, assembly
quality.

### FAILURES.md

For each meaningful failure:

-   Date/run/task.
-   Expected behavior.
-   Actual behavior.
-   Error/provider/model/runtime.
-   Attempts made.
-   Root cause if known.
-   Workaround/fix.
-   Whether the issue remains.
-   Evidence/log reference.

### COSTS.md

Report measured:

-   Latency per stage and provider.
-   GPU minutes per video task.
-   Total generation time.
-   Cache hit/miss counts.
-   Actual charges if any.
-   Published list-price equivalent where useful.
-   Free-tier usage and quota constraints.
-   Unknown/unmetered usage explicitly labelled as such.

## 13. Consent, ethics, disclosure, and licences

`ETHICS.md` must record:

-   Whether real people's face, likeness, or voice is used.
-   Recorded, informed consent for identifiable likeness/voice use.
-   Confirmation that words placed in a real person's mouth are words
    they agreed to.
-   How private family information was minimized or protected.
-   Model and provider terms/licences checked, with date and source.
-   Output usage rights and any restrictions.
-   AI disclosure plan and end-card text.
-   Platform AI disclosure setting used at publication.
-   Whether provenance metadata/watermarks were preserved.
-   Any limitations or unresolved legal/ethical questions.

Do not imitate a living artist by name; describe desired visual
qualities instead. Do not remove provenance metadata or watermarks to
conceal AI generation. Do not submit sensitive family details to
providers without considering their data terms.

## 14. Testing requirements

### Unit tests

-   Storyboard schema validation.
-   Duplicate shot ID rejection.
-   Duration and ordering validation.
-   Task dependency graph.
-   Fingerprint calculation.
-   Cache hit/miss and invalidation behavior.
-   Retry classification and retry bounds.
-   JSONL log serialization.
-   Artifact manifest persistence.
-   CLI argument parsing.

### Integration tests

Use mocked provider adapters by default. Tests must not spend money or
consume scarce GPU quota.

-   LLM response parsing and validation.
-   Image adapter response normalization.
-   Video adapter response normalization.
-   TTS/music artifact persistence.
-   FFmpeg assembly on small fixture assets.
-   Resume after simulated failure.
-   Selective regeneration after a single storyboard field changes.

### Smoke tests

Provider smoke tests are explicit commands, never automatic during
ordinary unit tests. They should make minimal calls, clearly report
potential cost/quota use, and write logs.

### End-to-end test

Use fixture media or mocked adapters to verify: - Valid storyboard -\>
task plan. - Required tasks execute in dependency order. -
Outputs/manifests persist. - Assembly exports both aspect ratios. -
Re-run uses cache. - Changing one shot only invalidates expected tasks.

## 15. Operational and implementation rules for the coding agent

The coding agent MUST:

1.  Read this entire `SPEC.md` before implementation.
2.  Inspect the repository before creating or replacing files.
3.  Preserve existing user work; do not overwrite files blindly.
4.  Prefer complete, runnable increments over pseudocode or disconnected
    snippets.
5.  Keep code modular and typed where practical.
6.  Keep provider SDK imports inside their adapters.
7.  Keep secrets out of code, logs, tests, and committed files.
8.  Never invent API endpoints, model IDs, parameters, pricing, or
    provider capabilities. Verify current official documentation and
    record the source/date in `ARCHITECTURE.md` or `COSTS.md`.
9.  Never claim a provider integration works without a test or clearly
    label it unverified.
10. Use mocked adapters for unit/integration tests; live calls require
    an explicit smoke-test command.
11. Run tests and relevant static checks after each implementation
    slice.
12. Update documentation and examples when behavior changes.
13. Keep cache invalidation precise and covered by tests.
14. Preserve successful artifacts when a later stage fails.
15. Make fallback behavior explicit in logs and reports.
16. Ask the project owner before changing the confirmed architecture,
    adding infrastructure, or introducing a paid service.
17. Do not implement optional ceiling features before the core
    acceptance criteria are met unless the owner explicitly prioritizes
    them.
18. Provide a concise completion summary: files changed, requirements
    completed, tests run/results, assumptions, and outstanding work.

### Definition of done for any feature

A feature is not done merely because code was generated. It is done
when:

-   Acceptance criteria are implemented.
-   Relevant tests pass.
-   Failure behavior is considered.
-   Logs/artifacts are inspectable.
-   Configuration and secrets are handled safely.
-   Documentation is updated.
-   The coding agent reports exactly what was and was not verified.

## 16. Confirmed decisions and remaining implementation choices

The following architecture decisions are confirmed by the project owner and are not open questions for the coding agent:

| Decision | Confirmed value |
|---|---|
| Development method | Spec-Driven Development (SDD) |
| Application architecture | Modular monolith |
| Design boundaries | Hexagonal / ports-and-adapters |
| Workflow model | Dependency DAG with cache, invalidation, retry, and resume |
| Execution environment | Local-first |
| Primary interface | Python CLI |
| Python tooling | `pip` + `venv`, `pyproject.toml`, pinned requirements files |
| Persistence | Local filesystem, JSON manifests, `runs.jsonl` |
| Media assembly | FFmpeg adapter |
| Optional extensions | MCP server, model benchmark, local family-facing web app |
| Deployment baseline | No server or distributed infrastructure required for the core pipeline |

### Decisions still to make during implementation

- Exact supported Python minor version, based on compatibility of selected libraries.
- Concrete LLM, image, video, music, and TTS providers/models after verifying current APIs, quotas, regional availability, pricing, and licences.
- Exact storyboard fields and approval states, validated against the source brief and sample story.
- Whether the web UI uses a server-rendered or lightweight client-rendered approach; keep it local and minimal.
- Whether benchmark scoring uses only human preference or combines human review with objective technical metrics.
- The specific video-generation execution path (hosted API, remote notebook/GPU, or local GPU) based on practical access and cost.

These are implementation choices, not reasons to change the confirmed application architecture. Record material choices in `DECISIONS.md` as short ADRs.

## 17. Source alignment and interpretation notes

This specification preserves the supplied challenge's central
requirements:

-   60--90 second heritage short, vertical and horizontal exports.
-   `storyboard.json` as the stage contract.
-   Five core stages: keyframes, moving shots, music, narration,
    assembly.
-   JSON Schema, retries, caching, secrets management, and `runs.jsonl`.
-   Audience intent and two audience tests with at least three people
    each.
-   Three implementation phases: radio cut; pictures/music; final
    edit/release.
-   Repository documentation and written evidence.
-   Five-minute maximum walkthrough with selective regeneration.
-   Consent, AI labelling, licences, provenance, and privacy.
-   Optional ceiling directions: multilingual output, song, benchmark,
    CLI/MCP, family web app, LoRA, and audience response.

Provider/model availability, pricing, API details, and free-tier limits
are time-sensitive. The coding agent must verify them when implementing
rather than treating the challenge document's stack table as a permanent
guarantee.

The modular-monolith/DAG/ports-and-adapters architecture and detailed
SDD workflow are engineering decisions confirmed by the project owner
to make the requirements easier to implement and maintain. They are
not claims that the original challenge itself mandates a particular
software architecture.

1. Domain owns business concepts and invariants.
2. Application owns use cases and application-facing ports.
3. Adapters implement those ports.
4. Workflow orchestrates application tasks and remains provider-independent.
5. CLI, MCP, and web are inbound interfaces that call application use cases.
6. Domain and application must not import provider SDKs, Typer, FastAPI, or MCP SDKs.
7. Application and workflow modules must avoid circular imports; shared contracts belong in domain/ports.

## 4. Layer boundaries and responsibilities

### Domain (`src/heritage_short/domain`)

Owns core business concepts and rules:
- `Storyboard`, `Shot`, `ArtifactRef`, `Run`, `TaskSpec`, `TaskStatus`
- schema/domain validation errors
- invariants (duration, unique shot IDs, ordering, required metadata)

No framework or provider imports.

### Application (`src/heritage_short/application`)

Owns use cases:
- `validate_storyboard`
- `generate_storyboard_draft`
- `approve_storyboard`
- `build_plan`
- `run_film`
- `run_stage`
- `run_shot`
- `resume_run`
- `assemble_only`
- `smoke_test`
- `run_benchmark`

Calls domain + ports. No provider SDK or interface framework imports.

Also defines the workflow execution abstraction (for example, a
`WorkflowExecutor` interface/protocol) that application use cases call
without importing concrete workflow implementation modules.

### Workflow (`src/heritage_short/workflow`)

Owns orchestration using stdlib `graphlib.TopologicalSorter` + custom executor:
- task graph construction
- dependency scheduling and bounded concurrency
- task-level fingerprinting and cache decisions
- retry/backoff for transient failures
- resume/recovery and task status persistence
- dry-run (`--plan`) invalidation explanations

Must stay provider-independent.

Implements the application-defined workflow execution abstraction and
depends on domain models and provider-neutral contracts needed for task
execution.

### Ports (`src/heritage_short/ports`)

Provider-neutral contracts:
- `StoryboardGeneratorPort`
- `ImageGeneratorPort`
- `VideoGeneratorPort`
- `MusicGeneratorPort`
- `SpeechGeneratorPort`
- `TranslatorPort` (if used)
- `MediaAssemblerPort`
- `ArtifactRepositoryPort`
- `RunRepositoryPort`
- `EventSinkPort`

### Adapters (`src/heritage_short/adapters`)

Implement ports:
- provider adapters (LLM/image/video/music/TTS)
- filesystem/manifests repositories
- FFmpeg subprocess adapter
- JSONL logging adapters

### Inbound interfaces (`src/heritage_short/interfaces`)

- CLI (`cli/`) — required
- MCP (`mcp/`) — optional
- Web (`web/`) — optional

All are thin inbound adapters to application use cases.

### Infrastructure (`src/heritage_short/infrastructure`)

- typed settings (`pydantic-settings`)
- environment/secrets loading
- logging configuration
- tool version capture
- path/workspace conventions

## 5. Dependency model (compile-time vs runtime)

### 5.1 Compile-time dependency direction

- Application depends on domain models and port abstractions.
- Application defines a workflow execution abstraction/interface.
- Workflow implements that abstraction.
- Adapters depend on and implement application-facing ports.
- Inbound interfaces depend on application use cases.
- Workflow depends on domain models and provider-neutral contracts and remains provider-independent.
- Domain has no dependency on adapters or interface frameworks.
- A composition root/bootstrap module wires concrete workflow and adapters to application use cases.

```text
interfaces (cli/mcp/web)
           -> application
application -> domain + ports
workflow    -> application workflow abstraction + domain + ports
adapters    -> ports (+ external SDKs/tools)
bootstrap   -> application + workflow + adapters
domain      -> (no dependency on adapters/interfaces)
```

### 5.2 Runtime execution flow

Runtime uses dependency injection/composition root wiring:
- startup wiring binds each port to a configured adapter implementation
- startup wiring binds the application workflow abstraction to the concrete workflow implementation
- application use cases receive port implementations via DI
- workflow executes provider-independent task handlers that call ports

```text
CLI/MCP/Web request
        |
        v
Application use case (calls workflow abstraction)
        |
        v
Workflow implementation (bound at bootstrap)
        |
        v
Port call (abstraction)
        |
        v
Injected adapter implementation
        |
        v
Provider API / FFmpeg / Filesystem
```

Workflow is orchestration logic, not provider-integration logic.
No DI framework is required; explicit bootstrap wiring is sufficient.

### 5.3 Import boundaries

- `domain/` and `application/` must not import:
  - provider SDK modules
  - `typer`, `fastapi`, MCP SDK packages
- `workflow/` must not import provider SDK modules.
- adapter modules may import provider SDKs and external tool wrappers.

## 6. Interface interaction model

### CLI (required)

Primary operator interface:
- validate
- plan/dry-run
- full run, stage run, shot run
- resume
- local assembly
- smoke test

### MCP (optional)

Optional local MCP tools mapped to existing use cases:
- `validate_storyboard`
- `plan_film`
- `generate_shot`
- `run_film`
- `get_run_status`

No arbitrary shell or unrestricted filesystem tools.

### Web (optional)

Local family-facing UI over existing use cases:
- simple story submission
- storyboard preview/edit/approval
- generation progress
- image/video previews
- resource estimate before generation

Design style: clean, minimal, responsive, warm/heritage-inspired, family-friendly; avoid admin-heavy dashboard scope.

## 7. Workflow and task model

Each task declares:
- task identity and implementation version
- declared inputs (only relevant fields)
- dependencies
- output contract
- retry policy class

Execution modes:
- full run
- stage run
- shot run
- dry run/plan (no paid API calls)
- resume
- assemble-only
- smoke test

Execution complexity by phase:
- Phase 1A and Phase 2 use a simple, explicit orchestration approach
        (clear stage sequencing and basic prerequisite checks) to keep early
        delivery understandable.
- Full DAG executor, task-level cache/invalidation, retry/resume/recovery,
        and selective-regeneration engine are introduced in Phase 3.

## 8. Cache and invalidation policy

Must follow [SPEC.md](SPEC.md) invalidation requirements exactly:
- task fingerprints include only relevant inputs
- shot-level changes do not invalidate unrelated shots, narration, or music
- global style/reference changes invalidate dependent visual outputs
- include task implementation version, prompt/template version, provider/model IDs, parameters, upstream artifact hashes, and tool versions where relevant
- `--plan` explains hit/miss and invalidation reasons per task

## 9. Media assembly standards (configurable defaults)

FFmpeg is the deterministic assembly engine.

Audio defaults (configurable):
- integrated loudness target: -14 LUFS
- max true peak: -1 dBTP
- measure and report achieved values

Subtitle defaults (configurable):
- editable source format: SRT
- English burned subtitles in final exports
- max 2 lines per subtitle
- target ~42 chars/line
- target 15–20 chars/second
- safe-area aware for both 9:16 and 16:9

## 10. Project structure and module responsibilities

```text
heritage-short/
├── SPEC.md
├── ARCHITECTURE.md
├── IMPLEMENTATION_PLAN.md
├── DECISIONS.md
├── pyproject.toml                  # metadata + optional dependency groups
├── requirements.txt                # pinned core runtime dependencies
├── requirements-dev.txt            # pinned dev/test dependencies
├── .env.example
├── Makefile
├── storyboard.json
├── schema/
│   └── storyboard.schema.json
├── src/heritage_short/
│   ├── domain/                     # business concepts, invariants
│   ├── application/                # use cases + app-facing ports
│   ├── workflow/                   # DAG orchestration, cache, retry, resume
│   ├── ports/                      # protocols/contracts
│   ├── adapters/                   # provider/FFmpeg/filesystem implementations
│   ├── interfaces/
│   │   ├── cli/                    # required inbound adapter
│   │   ├── mcp/                    # optional inbound adapter
│   │   └── web/                    # optional inbound adapter
│   ├── benchmark/                  # human-eval benchmark workflows
│   ├── bootstrap/                  # composition root (wiring use cases/workflow/adapters)
│   ├── infrastructure/             # settings, logging, paths, version capture
│   └── prompts/                    # versioned prompt templates
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contract/
│   ├── e2e/
│   └── fixtures/
├── pipeline-data/                  # local manifests/cache/state (gitignored)
├── outputs/                        # generated media (gitignored or documented)
└── runs.jsonl
```

## 11. Dependency installation policy

- `pyproject.toml` is the canonical dependency and project configuration source
        (project metadata, base dependencies, optional extras for MCP/web, tool config).
- `requirements.txt` is the pinned installation lock for core runtime dependencies.
- `requirements-dev.txt` is the pinned installation lock for development/testing dependencies.

Synchronization policy:
- update dependencies in `pyproject.toml` first
- regenerate/update pinned requirement files from the canonical definition
- commit updated pinned files with dependency changes
- keep MCP/web dependencies in optional extras so core install remains minimal

MCP and web dependencies remain optional. Core CLI and generation pipeline must work without MCP/FastAPI installed.

## 11.1 Phase 1 provider-gated execution clarification

Phase 1 has two explicit milestones:

1. **Phase 1A (offline validation):** complete radio-cut pipeline validated with mocked providers and fixture assets only (no external API calls).
2. **Phase 1B (real provider execution):** real LLM/TTS execution after at least required provider selections are verified and explicitly approved.

This preserves the provider approval gate while still proving end-to-end pipeline behavior early.

## 12. Provider shortlist (candidates only; approval gate)

Provider choices are not approved implementation selections yet. Adapter implementation is blocked until provider verification is complete and approved.

### 12.1 LLM/storyboard generation candidates

| Candidate service/model family | API availability status (planning) | Hosted API vs local | Open/proprietary | Notes |
|---|---|---|---|---|
| OpenAI GPT family | Unverified in this planning pass (historically available) | Hosted API | Proprietary | Good structured-output potential; must verify current schema-output support, quotas, pricing, terms |
| Anthropic Claude family | Unverified in this planning pass (historically available) | Hosted API | Proprietary | Strong long-context; verify quotas/pricing/data terms |
| Local OSS instruct models (e.g., via local runtime) | N/A (local execution path) | Local execution | Open-weight | No external API dependency; quality/hardware trade-offs |

Default recommendation (provisional): OpenAI GPT family candidate.

### 12.2 Image generation candidates

| Candidate service/model family | API availability status (planning) | Hosted API vs local | Open/proprietary | Reference/consistency support |
|---|---|---|---|---|
| Stability AI API family | Unverified in this planning pass (historically available) | Hosted API | Mixed ecosystem | Must verify current reference/conditioning support |
| Midjourney API-class access | Unverified/conditional | Hosted platform/API if available | Proprietary | Must verify actual API availability and rights |
| Local SDXL/FLUX-class models | N/A (local execution path) | Local execution | Open-weight | Can support reference workflows with local tooling |

Default recommendation (provisional): Stability AI API family candidate.

### 12.3 Video generation candidates

| Candidate service/model family | API availability status (planning) | Hosted API vs local | Open/proprietary | Character consistency support |
|---|---|---|---|---|
| Runway API-class offerings | Unverified in this planning pass | Hosted API | Proprietary | Must verify current API access and consistency features |
| Luma API-class offerings | Unverified in this planning pass | Hosted API | Proprietary | Must verify current API access and quotas |
| Local open video model runtimes | N/A (local execution path) | Local execution | Open-weight | Hardware-heavy; consistency varies |

Default recommendation (provisional): Runway API-class candidate.

### 12.4 Music generation candidates

| Candidate service/model family | API availability status (planning) | Hosted API vs local | Open/proprietary | Licensing/usage note |
|---|---|---|---|---|
| Suno-class API candidate | Unverified in this planning pass | Hosted API (if available) | Proprietary | Must verify API access and usage rights |
| Udio-class API candidate | Unverified in this planning pass | Hosted API (if available) | Proprietary | Must verify API access and usage rights |
| ACE-Step | Unverified in this planning pass (required candidate) | Unknown until verified | Unknown until verified | Must verify availability, capabilities, and rights |

Default recommendation (provisional): Suno-class API candidate, with ACE-Step explicitly preserved in shortlist.

### 12.5 TTS/narration candidates

| Candidate service/model family | API availability status (planning) | Hosted API vs local | Open/proprietary | Notes |
|---|---|---|---|---|
| ElevenLabs | Unverified in this planning pass (historically available) | Hosted API | Proprietary | Must verify language support, quotas, and voice usage terms |
| Azure AI Speech | Unverified in this planning pass (historically available) | Hosted API | Proprietary | Must verify region/language quotas and pricing |
| Local OSS TTS runtimes | N/A (local execution path) | Local execution | Open-weight | Quality and GPU needs vary by language/voice |

Default recommendation (provisional): ElevenLabs candidate.

### 12.6 Provider approval gate (required before adapter implementation)

For each modality candidate, verify and document:
1. API availability and accessibility
2. Open-source vs proprietary status
3. Free tier and pricing
4. Quotas and rate limits
5. Output quality and capability fit
6. Reference-image and character-consistency support (where relevant)
7. Licensing and commercial/personal usage restrictions
8. Local execution and GPU requirements

Approval scope rule:
- approval is required only for providers required by the selected
        execution path.
- example: a manually supplied storyboard does not require LLM provider
        approval.
- example: real TTS execution requires approval of the selected TTS
        provider.

## 12.7 Benchmark policy constraint

Benchmark quality scoring remains human-only:
- blinded identity
- at least five reviewers
- consistent prompts/settings where comparable
- preference votes and qualitative comments captured
- operational metrics (cost/latency/failure) reported separately
- no automated AI quality scoring in the subjective score

## 13. Development conventions

- Naming and typing:
        - `snake_case` for functions/variables/modules, `PascalCase` for classes.
        - explicit type hints for public functions, ports, and domain models.
        - prefer typed request/response models over unstructured dicts.
- Error boundaries:
        - domain errors for invariants/validation.
        - application errors for use-case orchestration/eligibility.
        - adapter errors normalized to safe, structured error categories.
        - no raw provider exceptions crossing into domain/application APIs.
- Configuration/secrets:
        - typed settings from env (and ignored local `.env`), no secrets in repo.
        - separate safe-to-log config from secret values.
- Structured logging:
        - JSONL records with stable field names and run/task correlation IDs.
        - never log tokens, keys, or sensitive headers.
- Provider adapter conventions:
        - provider SDK imports stay in adapters.
        - adapters translate to/from typed port contracts.
        - record provider/model/params/latency/cost basis/attempt metadata.
        - mark unverified capabilities explicitly.
- Testing conventions:
        - unit tests for domain/workflow logic.
        - integration tests with mocked adapters/fixture media.
        - contract tests for port-adapter compatibility.
        - e2e tests for pipeline outcomes and artifact persistence.
- Documentation/versioning:
        - update docs when behavior/requirements mapping changes.
        - version prompts and contract/schema changes explicitly.
        - maintain requirement-to-test traceability.

## 14. Risks and simplifications

Key risks:
- incorrect cache invalidation causing unnecessary spend or stale outputs
- provider API/terms drift
- FFmpeg graph complexity across dual aspect exports
- multilingual TTS/pronunciation quality

Simplifications to keep baseline maintainable:
- filesystem persistence (no DB)
- single-process modular monolith
- optional interfaces installed only when needed
- provider adapters added only after explicit shortlist approval

## 15. Open decisions requiring final approval

1. Final provider/model choices per modality after live verification
2. Web rendering implementation detail (minimal server-rendered vs lightweight client enhancement)
3. Practical video generation path under actual budget/hardware constraints
4. Benchmark scenario set and reviewer logistics
