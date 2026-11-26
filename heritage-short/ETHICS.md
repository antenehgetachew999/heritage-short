# Ethics, Consent, Licensing, and Labelling Plan

## 1. Consent Record (Likeness and Voice)

- **Real living persons depicted or voiced:** **None.**
- **Historical & fictional subjects:**
  - `storyboard.json` (the submitted film; identical to `tests/fixtures/storyboard_adwa_victory.json`) depicts 1896 historical figures (Emperor Menelik II, Empress Taytu Betul, and Ethiopian defenders) using AI-generated historical reconstruction prompts. No living person's face, photograph, or voice recording is used or cloned.
  - `storyboards/family_history_local_tts.json` and `tests/fixtures/storyboard_valid.json` use fictional/generic family narratives synthesized with standard TTS voices (`hexgrad/Kokoro-82M` `af_heart` / `facebook/mms-tts-amh` / `mock`).
- **Policy if a real person is added later:** Before generating any media using a living person's face, likeness, or voice, their recorded informed consent and approved script text must be logged in this file.

---

## 2. Model and Asset Licences

| Component | Model / Source | Licence | Commercial Status / Notes |
|---|---|---|---|
| English TTS (local) | `hexgrad/Kokoro-82M` | **Apache-2.0** | Permissive; commercial use allowed. Not used for the submitted Amharic film. |
| Amharic TTS (local) | `facebook/mms-tts-amh` + `uroman` | **CC-BY-NC 4.0** | Non-commercial only. **Plan:** publish the film only as a personal, non-monetised upload (no ads or sponsorship) and credit Meta MMS-TTS in the post description; replace the narration (e.g. Gemini TTS) before any commercial use. |
| Keyframe Images (local) | `stable-diffusion-v1-5/stable-diffusion-v1-5` (`451f4fe16113bff5a5d2269ed5ad43b0592e9a14`) | **CreativeML OpenRAIL-M** | Subject to OpenRAIL-M use-based restrictions. |
| Motion Video (local) | `LocalCinematicVideoGenerator` (FFmpeg 2D motion) | FFmpeg (LGPL/GPL depending on build) | Deterministic CPU-only 2D camera transforms; no AI model weights. |
| Motion Video (hosted, optional) | `fal-ai/wan-i2v` (Wan 2.1 I2V) | fal.ai Terms of Service | Hosted inference; outputs subject to fal.ai and Wan model terms. |
| Music (local bundled, default local) | `src/heritage_short/assets/music/*.wav` (`LICENSE_MANIFEST.json`) | **CC0-1.0** | Original loops dedicated to public domain; no attribution required. |
| Music (local procedural) | `LocalProceduralMusicGenerator` (Python stdlib) | Repository code | Original CPU synthesis + MIDI generated at runtime. |
| Music (hosted, optional) | `fal-ai/ace-step` | fal.ai Terms of Service | Hosted inference; verify ACE-Step / fal.ai terms before commercial use. |

---

## 3. AI Disclosure and Labelling Plan

- **In-video disclosure:** `export-final` appends a dedicated end card to both `16:9` and `9:16` exports (`"ADWA / A VICTORY FOR FREEDOM / AI-GENERATED HISTORICAL RECONSTRUCTION"` in `storyboard.json`).
- **Platform disclosure:** When publishing to YouTube, TikTok, or Meta, the platform's **"Altered or synthetic content / AI-generated"** label must be enabled.
- **Provenance & honesty:** Prompts avoid living-artist names and describe visual qualities directly; generated keyframes are documented as AI-generated historical interpretations rather than archival photography.

---

## 4. Privacy and Secret Handling

- API keys (`FAL_KEY`, `HERITAGE_SHORT_VIDEO_API_KEY`, `HERITAGE_SHORT_MUSIC_API_KEY`) are stored only in git-ignored `.env` or environment variables and redacted (`[REDACTED]`) in `runs.jsonl`, MCP responses, and Web Studio error messages.
- Local mode (`local` TTS, `local` SD 1.5, `local` FFmpeg video, `local` bundled music) runs entirely on-device without sending family stories to third-party servers.
