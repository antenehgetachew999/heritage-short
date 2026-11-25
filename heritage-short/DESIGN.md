# Design, Audience, and User Tests

## 1. Audience and Intent (Defined Before Generation)

- **Primary film (`tests/fixtures/storyboard_adwa_victory.json`):** *Adwa: The Victory That Defended Freedom* (60 seconds, Amharic narration with English subtitles).
- **Intended audience:** Ethiopian families, diaspora youth, and international viewers interested in late-19th-century Ethiopian history, watching primarily on mobile phones (`9:16` vertical) and YouTube/desktop (`16:9` horizontal).
- **Intended feeling / takeaway:** Pride, dignity, and clarity around how unity and leadership at Adwa (March 1, 1896) defended Ethiopian sovereignty—told respectfully without graphic violence or anachronisms.
- **Secondary demo storyboards:** `storyboards/family_history_local_tts.json` and `tests/fixtures/storyboard_valid.json` for quick offline family-story prototyping.

---

## 2. Shot-by-Shot Justification (`storyboard_adwa_victory.json`)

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

> **[Action required before submission]:** Play your radio cut (`heritage-short film ...`) to at least three people from your intended audience and replace the placeholders below with their actual observations and the exact storyboard changes you made.

- **Reviewer 1:** `[Name / relationship]` — `[What they said worked / felt unclear]`
- **Reviewer 2:** `[Name / relationship]` — `[What they said worked / felt unclear]`
- **Reviewer 3:** `[Name / relationship]` — `[What they said worked / felt unclear]`
- **Changes made to storyboard after Test 1:** `[List specific edits to narration, pacing, or shot order]`

---

## 4. User Test 2 — Near-Final Cut (`>= 3` Audience Reviewers)

> **[Action required before submission]:** Show the near-final `export-final` MP4 (`9:16` and `16:9`) to at least three people from your intended audience and record their feedback and your resulting fixes below.

- **Reviewer 1:** `[Name / relationship]` — `[Feedback on visuals, Amharic pronunciation, subtitles, music balance]`
- **Reviewer 2:** `[Name / relationship]` — `[Feedback on visuals, Amharic pronunciation, subtitles, music balance]`
- **Reviewer 3:** `[Name / relationship]` — `[Feedback on visuals, Amharic pronunciation, subtitles, music balance]`
- **Changes made after Test 2:**
  - *Observed technical fixes already applied from playback inspection:* Fixed oversized `libass` subtitles (`FontSize=9`/`12`), aligned per-shot narration/subtitles (`0s..50s`) with music swells in pauses, supersampled `zoompan` to remove jitter, and tightened SD 1.5 prompts to avoid black safety-checker frames.
  - `[Add any additional storyboard/mix edits requested by your 3 reviewers]`
