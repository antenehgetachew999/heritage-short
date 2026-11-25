from __future__ import annotations

import hashlib
import math
import struct
import time
import wave
from pathlib import Path

from heritage_short.application.ports.workflow_engine import PermanentTaskError
from heritage_short.ports.music_generator import (
    MusicCandidateResult,
    MusicGenerationRequest,
    MusicGenerationResult,
    MusicGeneratorPort,
)


def _write_instrumental_wav(
    path: Path,
    *,
    duration_sec: float,
    base_freq_hz: float,
    tempo_bpm: int,
    sample_rate: int = 22050,
) -> None:
    """Synthesize a deterministic gentle instrumental WAV clip using Python stdlib only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    nframes = max(1, round(duration_sec * sample_rate))
    beat_sec = 60.0 / max(40, min(200, tempo_bpm))
    # Simple warm triad ratios (root, major third, fifth)
    ratios = (1.0, 1.25, 1.5)
    fade_samples = min(nframes // 4, int(0.05 * sample_rate))

    frames = bytearray()
    for idx in range(nframes):
        t = idx / sample_rate
        beat_idx = int(t / beat_sec) % 4
        chord_shift = (1.0, 1.125, 1.25, 1.0)[beat_idx]
        sample_val = 0.0
        for ratio in ratios:
            sample_val += math.sin(2.0 * math.pi * base_freq_hz * chord_shift * ratio * t)
        sample_val /= len(ratios)
        # Gentle envelope per beat + start/end fade
        beat_pos = (t % beat_sec) / beat_sec
        env = math.sin(math.pi * min(1.0, beat_pos)) * 0.35 + 0.65
        if idx < fade_samples:
            env *= idx / max(1, fade_samples)
        elif idx > nframes - fade_samples:
            env *= (nframes - idx) / max(1, fade_samples)
        pcm = max(-32767, min(32767, int(sample_val * env * 0.25 * 32767)))
        frames.extend(struct.pack("<h", pcm))

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))


class MockMusicGenerator(MusicGeneratorPort):
    """Deterministic offline instrumental synthesizer for testing music workflow & assembly.

    Produces valid PCM WAV candidates without model downloads, GPUs, or AI inference.
    """

    def generate_candidates(self, request: MusicGenerationRequest) -> MusicGenerationResult:
        if request.mode != "instrumental":
            raise PermanentTaskError(
                f"Music mode '{request.mode}' is not supported in the instrumental baseline."
            )
        if request.target_duration_sec <= 0:
            raise PermanentTaskError("Music target_duration_sec must be positive.")
        if request.candidate_count < 1:
            raise PermanentTaskError("Music candidate_count must be >= 1.")

        started = time.monotonic()
        tempo = request.tempo_bpm or 76
        candidates: list[MusicCandidateResult] = []
        base_seed = request.seed if request.seed is not None else 42

        for idx in range(1, request.candidate_count + 1):
            cand_id = f"cand_{idx:02d}"
            cand_seed = base_seed + idx - 1
            digest = hashlib.sha256(
                "|".join(
                    [
                        request.project_id,
                        request.mood,
                        request.style,
                        ",".join(request.instruments),
                        str(tempo),
                        request.key or "",
                        str(cand_seed),
                        cand_id,
                    ]
                ).encode("utf-8")
            ).digest()
            base_freq = 196.0 + (digest[0] % 110)
            audio_path = request.output_dir / f"{cand_id}.wav"
            _write_instrumental_wav(
                audio_path,
                duration_sec=request.target_duration_sec,
                base_freq_hz=base_freq,
                tempo_bpm=tempo,
            )
            candidates.append(
                MusicCandidateResult(
                    candidate_id=cand_id,
                    audio_path=audio_path,
                    audio_format="wav",
                    duration_sec=request.target_duration_sec,
                    sample_rate=22050,
                    channels=1,
                    seed=cand_seed,
                    provider="mock",
                    model="mock-instrumental-synth-v1",
                    revision="offline",
                    parameters={
                        "mode": request.mode,
                        "mood": request.mood,
                        "style": request.style,
                        "tempo_bpm": tempo,
                        "key": request.key,
                        "base_freq_hz": round(base_freq, 2),
                    },
                    status="succeeded",
                    validation_status="not_validated",
                    limitations=("mock_synthetic_audio_not_ai_music",),
                )
            )

        elapsed_ms = int((time.monotonic() - started) * 1000)
        return MusicGenerationResult(
            candidates=tuple(candidates),
            provider="mock",
            model="mock-instrumental-synth-v1",
            revision="offline",
            latency_ms=elapsed_ms,
            cost_basis="not-applicable",
        )

    def release(self) -> None:
        return None
