# Local Image Generation Models and Licensing Notes

## Baseline Model

- **Model ID:** `stable-diffusion-v1-5/stable-diffusion-v1-5`
- **Pinned Revision:** `451f4fe16113bff5a5d2269ed5ad43b0592e9a14`
- **License:** **CreativeML OpenRAIL-M**
- **Cache Location:** `pipeline-data/model-cache` (configurable via `HERITAGE_SHORT_IMAGE_CACHE_DIR`)

## Important Licensing and Disclosure Requirements

1. **Commercial Use Review:** This project has **not** obtained or approved commercial licensing for the model weights. Before any commercial distribution or use, users must review the full **CreativeML OpenRAIL-M** license terms and ensure compliance with its use-based restrictions.
2. **AI-Generated Content Disclosure:** All outputs produced by `MockImageGenerator` or `StableDiffusion15ImageGenerator` are **AI-generated visual interpretations**, not authentic archival or historical photographs. Keyframe metadata explicitly records this disclosure, and final film exports must retain an AI-generation disclosure end card.

## Apple Silicon M2 (16 GB Unified Memory) Configuration

Default settings are tuned for reliable local inference on 16 GB unified memory:

- **Resolution:** `512x512` (must be `>= 64` and a multiple of `8`)
- **Batch Size:** `1` (`num_images_per_prompt=1`)
- **Execution Mode:** Sequential (`max_concurrency=1` in `GenerateKeyframesUseCase`)
- **Device Selection (`HERITAGE_SHORT_IMAGE_DEVICE`):**
  - `auto` (default): uses Apple `mps` (`float16`) when available, falling back to `cpu` (`float32`) if MPS is unavailable or fails placement.
  - `mps`: requires Apple MPS (`float16`), failing clearly if unavailable.
  - `cpu`: forces CPU (`float32`).
- **Memory Management:** Lazy model loading on first generation (never during `validate` or `plan`), attention slicing, VAE slicing, and explicit `release()` after the generation stage (`gc.collect()` + `torch.mps.empty_cache()` when supported).
- **Approximate Disk Requirement:** Approximately 4–5 GB under `pipeline-data/model-cache` when downloading the pinned SD 1.5 weights (not verified via live download in offline tests).

## Manual MPS Smoke Test

After installing optional dependencies (`pip install -e '.[local-image]'`):

```bash
HERITAGE_SHORT_IMAGE_PROVIDER=local .venv/bin/python scripts/smoke_test_local_image.py
```

## Reference-Sheet Generation and Conditioning Capability

- **Reference Sheets:** `global.prepare_reference_sheet` generates a style reference PNG (`style_reference_sheet.png` + `.metadata.json`), and each character in `storyboard.characters` has an independent `character.<character_id>.prepare_reference_sheet` task (`character_<id>_reference_sheet.png` + `.metadata.json`).
- **Shot Association:** Shots resolve characters from `shot.overrides.character_ids` / `shot.overrides.characters` when present, or by whole-word matching of character `name`/`character_id` in `visual_description`, `image_prompt`, and `narrative_purpose`.
- **Reference-AdaIN conditioning (optional):** `StableDiffusion15ImageGenerator` implements optional lightweight Reference-AdaIN conditioning reusing the model's existing VAE and UNet — no IP-Adapter, ControlNet, T2I-Adapter, or additional model weights. It is **disabled by default** (`image_conditioning_mode="none"`, env `HERITAGE_SHORT_IMAGE_CONDITIONING_MODE=none`) and must be explicitly enabled (`reference_adain`). When enabled, a single primary reference image conditions shot keyframes by matching per-block UNet activation statistics to the reference, blended into the output by `image_reference_style_fidelity` (0.0-1.0, default 0.5). Character identity consistency is best-effort and is not guaranteed. Conditioning applies to shot keyframes; reference-sheet generation remains text-only.
- **Fallback policies:** `fail` (conditioning errors propagate as hard failures) and `text_only` (silently fall back to text-prompt-only generation and record the reason). Default is `fail` (`HERITAGE_SHORT_IMAGE_CONDITIONING_FALLBACK=fail`).
- **Observability:** every keyframe result records `conditioning_requested`, `requested_conditioning_mode`, `conditioning_applied`, `conditioning_mode`, `fallback_reason`, and limitations so conditioning behavior is auditable per shot; default-disabled runs honestly report `image_conditioning_disabled`.
