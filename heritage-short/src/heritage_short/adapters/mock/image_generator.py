from __future__ import annotations

import hashlib
import struct
import zlib
from pathlib import Path

from heritage_short.ports.image_generator import (
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageGeneratorPort,
)


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    body = chunk_type + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def write_solid_png(path: Path, width: int, height: int, rgb: tuple[int, int, int]) -> None:
    """Write a valid RGB PNG file using stdlib zlib/struct without external dependencies."""
    if width < 1 or height < 1:
        raise ValueError("Image width and height must be positive")
    path.parent.mkdir(parents=True, exist_ok=True)
    r, g, b = rgb
    row = b"\x00" + bytes([r, g, b]) * width
    raw = row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(raw, level=6)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
    path.write_bytes(png_bytes)


class MockImageGenerator(ImageGeneratorPort):
    """Deterministic offline image generator writing valid PNGs for tests and development."""

    def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
        if request.width < 64 or request.height < 64:
            raise ValueError("Image dimensions must be >= 64x64")

        ref_paths = [
            *(
                [str(request.style_reference_image)]
                if request.style_reference_image is not None
                else []
            ),
            *(str(p) for p in request.character_reference_images),
        ]
        digest = hashlib.sha256(
            "|".join(
                [
                    request.shot_id,
                    request.prompt,
                    request.negative_prompt or "",
                    request.visual_style or "",
                    ",".join(ref_paths),
                    request.conditioning_mode,
                    str(request.reference_style_fidelity),
                    str(request.width),
                    str(request.height),
                    str(request.seed),
                    str(request.num_inference_steps),
                    str(request.guidance_scale),
                ]
            ).encode("utf-8")
        ).digest()
        rgb = (64 + digest[0] % 160, 64 + digest[1] % 160, 64 + digest[2] % 160)
        write_solid_png(request.output_path, request.width, request.height, rgb)

        has_generated_refs = bool(ref_paths)
        conditioning_requested = request.conditioning_mode != "none"
        if request.conditioning_mode == "reference_adain" and has_generated_refs:
            actual_mode = "reference_adain"
            applied = True
        elif has_generated_refs:
            actual_mode = "mock_reference_conditioning"
            applied = True
        else:
            actual_mode = "none"
            applied = False
        limitations = (
            ("reference_conditioning_not_supported_in_mock",)
            if request.reference_assets
            else ()
        )
        return ImageGenerationResult(
            shot_id=request.shot_id,
            image_path=request.output_path,
            width=request.width,
            height=request.height,
            seed=request.seed,
            provider="mock",
            model="mock-image-v1",
            revision="offline",
            device="cpu",
            latency_ms=0,
            parameters={
                "num_inference_steps": request.num_inference_steps,
                "guidance_scale": request.guidance_scale,
                "draft_mode": request.draft_mode,
                "reference_style_fidelity": request.reference_style_fidelity,
            },
            cost_basis="not-applicable",
            limitations=limitations,
            conditioning_requested=conditioning_requested,
            requested_conditioning_mode=request.conditioning_mode,
            conditioning_applied=applied,
            conditioning_mode=actual_mode,
        )

    def release(self) -> None:
        return None
