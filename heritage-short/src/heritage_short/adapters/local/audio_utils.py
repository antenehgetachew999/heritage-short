from __future__ import annotations

import struct
import wave
from pathlib import Path


def write_wav_pcm16_mono(path: Path, samples: list[float], sample_rate: int) -> float:
    """Write mono PCM16 WAV and return duration in seconds."""
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    if not samples:
        raise ValueError("cannot write empty waveform")

    path.parent.mkdir(parents=True, exist_ok=True)

    with wave.open(str(path), "wb") as wav_handle:
        wav_handle.setnchannels(1)
        wav_handle.setsampwidth(2)
        wav_handle.setframerate(sample_rate)
        for sample in samples:
            clamped = max(-1.0, min(1.0, float(sample)))
            wav_handle.writeframes(struct.pack("<h", int(clamped * 32767.0)))

    return len(samples) / float(sample_rate)
