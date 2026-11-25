"""Manual local MPS smoke test for Stable Diffusion 1.5 still-image generation.

Not executed as part of pytest. Run manually after installing:
    pip install -e '.[local-image]'
"""

from __future__ import annotations

from pathlib import Path

from heritage_short.adapters.local.sd15_image_generator import StableDiffusion15ImageGenerator
from heritage_short.infrastructure.settings import Settings
from heritage_short.ports.image_generator import ImageGenerationRequest


def main() -> None:
    settings = Settings()
    output_path = Path("pipeline-data/smoke/sd15_smoke_shot_001.png").resolve()
    generator = StableDiffusion15ImageGenerator(
        model_id=settings.image_model_id,
        revision=settings.image_model_revision,
        cache_dir=settings.image_cache_dir,
        device_preference=settings.image_device,
    )
    try:
        result = generator.generate_image(
            ImageGenerationRequest(
                shot_id="smoke_shot_001",
                prompt="warm morning sunlight in a traditional wooden craft workshop, documentary",
                negative_prompt=settings.image_default_negative_prompt,
                width=settings.image_width,
                height=settings.image_height,
                seed=settings.image_default_seed,
                num_inference_steps=settings.image_inference_steps,
                guidance_scale=settings.image_guidance_scale,
                output_path=output_path,
            )
        )
        print(
            f"Generated {result.image_path} ({result.width}x{result.height}) "
            f"on device={result.device} in {result.latency_ms}ms"
        )
    finally:
        generator.release()


if __name__ == "__main__":
    main()
