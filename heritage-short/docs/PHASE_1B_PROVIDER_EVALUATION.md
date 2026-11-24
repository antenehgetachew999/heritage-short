# PHASE 1B Provider Evaluation (Research-Only)

**Project:** Heritage Short  
**Phase:** 1B (provider verification and selection prep)  
**Status:** Draft for implementation planning  
**Verified on:** 2026-11-24

---

## 1) Scope and non-goals

This document evaluates candidate providers for:
1. **Narration/TTS** (final audio quality, Amharic support, latency, cost, compliance)
2. **Storyboard JSON generation** (schema reliability, structured output, cost, latency)

Non-goals for Phase 1B:
- No adapters implemented
- No paid API calls
- No architecture changes

---

## 2) Evaluation criteria

### TTS criteria
- **Language/locale coverage** (especially Amharic / am-ET)
- **Naturalness for documentary narration**
- **Deterministic control** (voice selection, style/SSML, stability)
- **Latency + throughput quotas**
- **Pricing model clarity**
- **Data residency / retention / enterprise controls**

### Storyboard LLM criteria
- **Strict JSON schema adherence**
- **Low parse-failure rate**
- **Tool/function compatibility**
- **Cost predictability**
- **Safety/refusal handling ergonomics**

---

## 3) TTS provider findings

## 3.1 Azure Speech

**Strengths**
- Mature enterprise platform with explicit quotas/limits and adjustable TPS on S0.
- Free tier includes **0.5M TTS characters/month**.
- Rich output formats (MP3/OGG/PCM/WAV/etc.), regional endpoints, batch synthesis support.
- Strong compliance posture and explicit no-data-trace behavior in multiple Speech flows.

**Operational details found**
- Real-time TTS limit (default S0): **30 TPS**, adjustable up to 1,000 TPS.
- Free tier TTS allowance: **0.5M chars/month**.
- Standard neural pricing examples listed around **$15 per 1M chars** (region-dependent/pricing-page caveats apply).

**Amharic note**
- Azure docs clearly show broad language support and include `am-ET` in Speech language support contexts.
- For **TTS-specific go/no-go**, the safest verification path is runtime listing via `/tts/cognitiveservices/voices/list` on target region before adapter build.

**Risks**
- Voice availability varies by region.
- Preview voice/style combinations can change.

---

## 3.2 ElevenLabs

**Strengths**
- High-expressiveness narration models (`eleven_v4`, `eleven_v4_turbo`) with 90+ language coverage.
- Documentation explicitly lists **Amharic (`am`)** in supported languages for v4 family.
- Simple per-character pricing for TTS tiers (e.g., v4/v3 around $0.08 per 1K chars; turbo/flash around $0.04 per 1K chars).
- Strong productized voice quality and low-latency options.

**Operational details found**
- Concurrency model is explicit and plan-tied (with response headers for current/max concurrency).
- Data residency available via isolated environments (EU/India/Singapore), but as an Enterprise feature.
- Enterprise controls include DPA/SLA options and HIPAA BAAs in documented contexts.

**Risks**
- Best controls (residency/isolated env) require enterprise plan.
- Pricing page is dynamic/promotional; procurement should lock contract terms.

---

## 3.3 Google Cloud Text-to-Speech

**Strengths**
- Multiple voice families (Standard/WaveNet/Neural2/Studio/Chirp/Gemini-TTS) and clear quota docs.
- Explicit request quotas (e.g., general and family-specific RPM limits), content limits (5,000 bytes/request).
- Data logging statement indicates customer Cloud TTS text/audio not logged by service.

**Operational details found**
- Pricing spans low-cost legacy voices through premium/HD and Gemini-TTS token-based models.
- Quotas include per-family RPM controls and streaming session limits.

**Amharic note**
- Current extracted voice tables did **not** show clear Amharic entries in sampled sections.
- Must programmatically validate availability with `voices:list` before selecting as primary for Amharic narration.

**Risks**
- Voice catalog and naming are large and fast-moving; strict locale tests are required.

---

## 3.4 Amazon Polly

**Strengths**
- Straightforward pricing and long-standing SDK ecosystem.
- Good free tier for first 12 months (voice-type dependent).

**Amharic note**
- Extracted available voice list did **not** include Amharic.

**Risks**
- Likely weaker fit for Amharic-first requirements unless paired with fallback provider.

---

## 3.5 Local/offline TTS options

### Coqui TTS
- Open-source (MPL-2.0), broad multilingual model ecosystem and cloning paths.
- Useful as offline fallback path for development and resilience.
- Constraint: published compatibility in extracted docs references Python `<3.12` for tested setup.

### Piper
- Fast local TTS and lightweight deployment profile.
- Repository captured as **archived/read-only**, with development moved elsewhere, increasing maintenance risk for a primary path.

---

## 4) Storyboard LLM provider findings

## 4.1 OpenAI (Structured Outputs)

**Strengths**
- Strong, explicit schema-constrained output mode (`json_schema`, `strict: true`).
- Detailed schema subset documentation, predictable failure surfaces (refusal/incomplete/error).
- SDK helpers for typed parsing and streaming of structured output.

**Risks**
- Must handle refusal and incomplete outputs in control flow.
- Schema subset constraints require careful contract design.

---

## 4.2 Anthropic (Structured outputs + strict tool use)

**Strengths**
- Platform feature set explicitly includes structured outputs and strict tool use.
- Guardrail docs recommend structured outputs for guaranteed JSON conformance.
- Strong agent/tooling posture and enterprise governance features.

**Risks**
- Model/feature matrix varies by endpoint and plan; integration profile should be validated per selected model.

---

## 4.3 Google Gemini for storyboard JSON

- Public AI Studio docs were not fully retrievable in this research run due access redirects.
- **Action:** treat Gemini structured-output assessment as pending verification with accessible Vertex/Gemini docs in next pass.

---

## 5) Recommended shortlist (Phase 1B outcome)

### Primary recommendation for TTS
1. **Azure Speech** (enterprise/compliance + controllable quotas + strong operational docs)  
2. **ElevenLabs** (quality/expressiveness + explicit Amharic language listing)

### Backup/conditional
- **Google Cloud TTS** (only if Amharic voice availability is verified in target region)
- **Amazon Polly** as non-Amharic fallback only

### Primary recommendation for storyboard LLM
1. **OpenAI Structured Outputs**
2. **Anthropic Structured outputs / strict tool use**

### Local fallback candidates
- **Coqui TTS** preferred local fallback over archived Piper path.

---

## 6) Decision gates before Phase 1C implementation

1. **Amharic proof gate**
   - Confirm at least one production-grade Amharic voice with acceptable quality and latency.
   - For Azure/Google, verify via live voice-list API in intended region.

2. **Schema reliability gate (storyboard JSON)**
   - Require parse-success target (e.g., ≥99% on internal prompt set) under strict schema mode.

3. **Cost gate**
   - Compare projected monthly cost under expected narration minutes and regeneration ratio.

4. **Compliance gate**
   - Confirm retention/residency settings compatible with project deployment requirements.

---

## 7) Proposed low-risk pilot plan (no code yet)

- Build a fixed benchmark set (10–20 stories with edge cases: long text, mixed punctuation, Amharic passages, number-heavy lines).
- Score each provider on:
  - TTS MOS-style internal rating
  - Latency percentiles
  - Failure rate / retries
  - Effective cost per final usable minute
- For storyboard LLMs:
  - Strict schema pass rate
  - Refusal and malformed-output rates
  - Token and latency profiles

---

## 8) Source index (used in this research pass)

- Azure Speech pricing: https://azure.microsoft.com/en-us/pricing/details/cognitive-services/speech-services/  
- Azure Speech quotas/limits: https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-services-quotas-and-limits  
- Azure TTS REST + voices list endpoint: https://learn.microsoft.com/en-us/azure/ai-services/speech-service/rest-text-to-speech#get-a-list-of-voices  
- Azure Speech privacy (STT article used for service privacy posture): https://learn.microsoft.com/en-us/legal/cognitive-services/speech-service/speech-to-text/data-privacy-security  
- ElevenLabs models: https://elevenlabs.io/docs/overview/models  
- ElevenLabs API pricing: https://elevenlabs.io/pricing/api  
- ElevenLabs data residency: https://elevenlabs.io/docs/overview/administration/data-residency  
- Google Cloud TTS pricing: https://cloud.google.com/text-to-speech/pricing  
- Google Cloud TTS voices/languages: https://docs.cloud.google.com/text-to-speech/docs/list-voices-and-types  
- Google Cloud TTS quotas: https://docs.cloud.google.com/text-to-speech/quotas  
- Google Cloud TTS data logging: https://docs.cloud.google.com/text-to-speech/docs/data-logging  
- Amazon Polly pricing: https://aws.amazon.com/polly/pricing/  
- Amazon Polly voices: https://docs.aws.amazon.com/polly/latest/dg/available-voices.html  
- OpenAI structured outputs: https://developers.openai.com/api/docs/guides/structured-outputs  
- OpenAI TTS guide: https://developers.openai.com/api/docs/guides/text-to-speech  
- OpenAI API pricing: https://developers.openai.com/api/docs/pricing  
- Anthropic feature overview: https://platform.claude.com/docs/en/build-with-claude/overview  
- Anthropic consistency + structured output guidance: https://platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/increase-consistency  
- Coqui TTS repository: https://github.com/coqui-ai/TTS  
- Piper repository status: https://github.com/rhasspy/piper

---

## 9) Confidence notes

- **High confidence:** OpenAI structured output capability details, Azure quota/pricing mechanics, ElevenLabs model/language/concurrency details, Google quota/pricing mechanics.
- **Medium confidence:** Amharic availability for Azure/Google TTS until runtime voice-list validation is run in target region.
- **Low confidence / deferred:** Gemini structured-output specifics from AI Studio docs in this run due retrieval/access limitations.
