# Local TTS models and licensing

## Selected models

- Amharic: `facebook/mms-tts-amh`
- English: `hexgrad/Kokoro-82M`

## Licensing summary

### 1) facebook/mms-tts-amh

- **Weights / model card license:** CC-BY-NC-4.0
- **Implication:** non-commercial only unless separate rights are obtained.
- **Code path used here:** Hugging Face `transformers` (`VitsModel`, `AutoTokenizer`) with Apache-2.0 library licensing.

### 2) hexgrad/Kokoro-82M

- **Weights / model card license:** Apache-2.0 (per model card metadata).
- **Code path used here:** `kokoro` Python package runtime (verify package/repository license at pinned version during procurement review).
- **Implication:** do not assume unrestricted commercial rights without confirming all upstream licenses and terms at the exact pinned versions.

## Operational constraints

- No cloud APIs, API keys, or paid subscriptions are required.
- Model downloads happen lazily during synthesis only.
- Model files are cached at `HERITAGE_SHORT_LOCAL_TTS_CACHE_DIR`.
- No full narration text is logged by adapters.

## Hardware notes (macOS)

- CPU execution is supported for both local adapters.
- MMS adapter can use Apple MPS when available (`HERITAGE_SHORT_LOCAL_TTS_DEVICE=auto|mps`).
- Kokoro adapter follows `kokoro` runtime behavior and avoids eager loading at startup.

## Disk and memory notes

- Ensure sufficient local disk for downloaded model artifacts and tokenizer files.
- Models are loaded per language on demand; the system does not preload both models.
- Peak RAM usage depends on input length and backend runtime; evaluate with representative storyboard batches before production use.
