# Design, Audience, and User Tests

## 1. Audience and Intent (Defined Before Generation)

- **Primary film ([`storyboard.json`](storyboard.json), built by `make film`):** *Adwa: The Victory That Defended Freedom* (60 seconds, Amharic narration with English subtitles).
- **Intended audience:** Ethiopian families, diaspora youth, and international viewers interested in late-19th-century Ethiopian history, watching primarily on mobile phones (`9:16` vertical) and YouTube/desktop (`16:9` horizontal).
- **Intended feeling / takeaway:** Pride, dignity, and clarity around how unity and leadership at Adwa (March 1, 1896) defended Ethiopian sovereignty—told respectfully without graphic violence or anachronisms.
- **Personal connection:** As an Ethiopian, the history of Adwa is a lasting source of pride and motivation for me, which is why telling this story accurately and respectfully matters personally.
- **Secondary demo storyboards:** `storyboards/family_history_local_tts.json` and `tests/fixtures/storyboard_valid.json` for quick offline family-story prototyping.

---

## 2. Shot-by-Shot Justification (`storyboard.json`)

| Shot | Duration | Purpose / Why This Shot Exists | Visual & Audio Role |
|---|---|---|---|
| `shot_001` | 10s | Establish Ethiopia's highland landscape and sovereignty before conflict. | Wide misty sunrise + gentle pentatonic opening. |
| `shot_002` | 10s | Introduce the 1896 threat without graphic combat. | Distant columns on a dusty mountain ridge + low tension strings. |
| `shot_003` | 10s | Anchor leadership and national unity around Menelik II & Taytu Betul. | Royal robes on highland ridge + rising traditional textures. |
| `shot_004` | 10s | Convey the scale and turning point of Adwa (March 1, 1896). | Wide highland valley panorama + climatic percussion/strings. |
| `shot_005` | 10s | Mark the victory and defense of independence. | Raised green-yellow-red banner against golden clouds + triumphant brass/strings. |
| `shot_006` | 10s | Connect 1896 history to present generations and transition to AI disclosure end card. | Adwa Victory Memorial in warm afternoon light + emotional resolution fade. |

---

## 3. User Test 1 — Early Prototype / Radio Cut (`>= 3` Audience Reviewers)

Tested on the Phase 1 prototype with `mock` providers enabled to validate the end-to-end workflow independently of model quality.

- **Reviewer 1 (Muhammed):** Rated the mock radio cut poorly across every dimension—synthetic/placeholder audio and visuals failed to convey the story or emotion.
- **Reviewer 2 (Nuhamin):** Rated the mock output negatively in every aspect, noting that placeholder narration and visuals could not be evaluated as a real film.
- **Reviewer 3 (Elyas):** Agreed with the other two reviewers that the mock-generated output was unusable for audience viewing, confirming it only proved pipeline structure.
- **Changes made to storyboard & pipeline after Test 1:** Switched from the 2-shot mock demo to the full 6-shot Adwa historical storyboard ([`storyboard.json`](storyboard.json)) and enabled real local models (`facebook/mms-tts-amh` for Amharic narration, Stable Diffusion 1.5 for keyframes, FFmpeg cinematic motion, and bundled CC0 underscore) before running the next audience test.

---

## 4. User Test 2 — Near-Final Cut (`>= 3` Audience Reviewers)

Tested on the exported MP4s generated from [`storyboard.json`](storyboard.json) using the real local models.

- **Reviewer 1 (Muhammed):** Loved the near-final cut overall—found the Adwa story arc, Amharic narration, and pacing engaging; noted that facial details in the video could be sharper.
- **Reviewer 2 (Nuhamin):** Loved the film and its emotional tone, subtitle readability, and music balance; also observed that character faces in the generated shots could be improved.
- **Reviewer 3 (Elyas):** Loved the near-final cut and felt the historical presentation worked well; echoed that facial rendering quality was the main visual area for improvement.
- **Changes made after Test 2:**
  - *Observed technical fixes already applied from playback inspection:* Fixed oversized `libass` subtitles (`FontSize=9`/`12`), aligned per-shot narration/subtitles (`0s..50s`) with music swells in pauses, supersampled `zoompan` to remove jitter, and tightened SD 1.5 prompts to avoid black safety-checker frames.
  - *Visual quality follow-up:* Documented the facial-detail limitation of local 512×512 SD 1.5 + 2D motion in `REPORT.md`; upgrading to higher-tier or paid I2V/diffusion models (such as `fal-ai/wan-i2v`) is expected to resolve facial fidelity without changing the storyboard contract.
