from __future__ import annotations

import json
import math
import os
import random
import struct
import subprocess
import time
import wave
from pathlib import Path
from typing import Any

from heritage_short.adapters.ffmpeg.audio_validation import validate_audio_file_ffmpeg
from heritage_short.adapters.local.cinematic_video_generator import resolve_ffmpeg_executable
from heritage_short.application.ports.workflow_engine import PermanentTaskError
from heritage_short.ports.music_generator import (
    MusicCandidateResult,
    MusicGenerationRequest,
    MusicGenerationResult,
    MusicGeneratorPort,
)

DEFAULT_MUSIC_ASSETS_DIR = Path(__file__).resolve().parents[2] / "assets" / "music"

_NOTE_SEMITONES: dict[str, int] = {
    "C": 0,
    "C#": 1,
    "DB": 1,
    "D": 2,
    "D#": 3,
    "EB": 3,
    "E": 4,
    "F": 5,
    "F#": 6,
    "GB": 6,
    "G": 7,
    "G#": 8,
    "AB": 8,
    "A": 9,
    "A#": 10,
    "BB": 10,
    "B": 11,
}


def _score_track(track: dict[str, Any], request: MusicGenerationRequest) -> tuple[int, str]:
    tokens = set()
    for raw in (
        request.mood,
        request.style,
        *request.instruments,
        *(cue for _sid, cue in request.shot_music_cues),
    ):
        for word in raw.lower().replace(",", " ").split():
            if len(word) >= 3:
                tokens.add(word)

    track_words = {
        str(track.get("category", "")).lower(),
        *(str(m).lower() for m in track.get("moods", [])),
        *(str(s).lower() for s in track.get("styles", [])),
    }
    score = sum(2 if tok in track_words else 0 for tok in tokens)
    for tw in track_words:
        if any(tok in tw or tw in tok for tok in tokens):
            score += 1
    return -score, str(track.get("track_id", ""))


class LocalBundledMusicGenerator(MusicGeneratorPort):
    """Local royalty-free soundtrack selector using bundled CC0 WAV tracks + FFmpeg."""

    def __init__(
        self,
        *,
        assets_dir: Path | None = None,
        ffmpeg_bin: str | None = None,
        volume: float = 1.0,
        fade_in_sec: float = 0.5,
        fade_out_sec: float = 1.0,
    ) -> None:
        if volume < 0.0:
            raise ValueError("volume must be >= 0.0")
        if fade_in_sec < 0.0 or fade_out_sec < 0.0:
            raise ValueError("fade_in_sec and fade_out_sec must be >= 0.0")
        self.assets_dir = (assets_dir or DEFAULT_MUSIC_ASSETS_DIR).resolve()
        self.ffmpeg_bin = ffmpeg_bin
        self.volume = volume
        self.fade_in_sec = fade_in_sec
        self.fade_out_sec = fade_out_sec

    def _load_manifest(self) -> list[dict[str, Any]]:
        manifest_path = self.assets_dir / "LICENSE_MANIFEST.json"
        if not manifest_path.is_file():
            raise PermanentTaskError(
                f"Bundled music manifest missing at '{manifest_path}'. "
                "Restore src/heritage_short/assets/music/LICENSE_MANIFEST.json or set "
                "HERITAGE_SHORT_MUSIC_ASSETS_DIR."
            )
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise PermanentTaskError(
                f"Invalid bundled music manifest '{manifest_path}': {exc}"
            ) from exc

        tracks = payload.get("tracks")
        if not isinstance(tracks, list) or not tracks:
            raise PermanentTaskError(f"Bundled music manifest '{manifest_path}' has no tracks.")

        for track in tracks:
            filename = str(track.get("filename", "")).strip()
            track_path = (self.assets_dir / filename).resolve()
            if not filename or not track_path.is_relative_to(self.assets_dir):
                raise PermanentTaskError(f"Invalid bundled track filename: {filename!r}")
            if not track_path.is_file() or track_path.stat().st_size == 0:
                raise PermanentTaskError(f"Bundled music asset missing or empty: {track_path}")
        return tracks

    def generate_candidates(self, request: MusicGenerationRequest) -> MusicGenerationResult:
        if request.mode != "instrumental":
            raise PermanentTaskError(
                f"Music mode '{request.mode}' is not supported by local bundled soundtrack."
            )
        if request.target_duration_sec <= 0:
            raise PermanentTaskError("Music target_duration_sec must be positive.")
        if request.candidate_count < 1:
            raise PermanentTaskError("Music candidate_count must be >= 1.")

        started = time.monotonic()
        tracks = self._load_manifest()
        ranked = sorted(tracks, key=lambda tr: _score_track(tr, request))
        ffmpeg_bin = resolve_ffmpeg_executable(self.ffmpeg_bin)
        request.output_dir.mkdir(parents=True, exist_ok=True)

        candidates: list[MusicCandidateResult] = []
        for idx in range(request.candidate_count):
            track = ranked[idx % len(ranked)]
            cand_id = f"cand_{idx + 1:02d}"
            src_path = self.assets_dir / str(track["filename"])
            out_path = request.output_dir / f"{cand_id}.wav"
            temp_path = out_path.with_name(f".{out_path.name}.tmp.wav")

            filters = [
                f"atrim=0:{request.target_duration_sec:.3f}",
                "asetpts=PTS-STARTPTS",
            ]
            if self.fade_in_sec > 0.0:
                fade_in = min(self.fade_in_sec, request.target_duration_sec / 2.0)
                if fade_in > 0.0:
                    filters.append(f"afade=t=in:st=0:d={fade_in:.3f}")
            if self.fade_out_sec > 0.0:
                fade_out = min(self.fade_out_sec, request.target_duration_sec / 2.0)
                fade_start = max(0.0, request.target_duration_sec - fade_out)
                if fade_out > 0.0:
                    filters.append(f"afade=t=out:st={fade_start:.3f}:d={fade_out:.3f}")
            if abs(self.volume - 1.0) > 1e-6:
                filters.append(f"volume={self.volume:.4f}")

            cmd = [
                ffmpeg_bin,
                "-y",
                "-stream_loop",
                "-1",
                "-i",
                str(src_path),
                "-t",
                f"{request.target_duration_sec:.3f}",
                "-af",
                ",".join(filters),
                "-ar",
                "22050",
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(temp_path),
            ]
            try:
                proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"FFmpeg failed preparing bundled track '{src_path.name}': "
                        f"exit={proc.returncode}; stderr={proc.stderr.strip()}"
                    )
                os.replace(temp_path, out_path)
            finally:
                if temp_path.exists():
                    temp_path.unlink(missing_ok=True)

            meta = validate_audio_file_ffmpeg(out_path, ffmpeg_bin=ffmpeg_bin)
            source_dur = float(track.get("duration_sec", 0.0))
            candidates.append(
                MusicCandidateResult(
                    candidate_id=cand_id,
                    audio_path=out_path,
                    audio_format="wav",
                    duration_sec=meta.duration_sec,
                    sample_rate=meta.sample_rate,
                    channels=meta.channels,
                    seed=request.seed,
                    provider="local-bundled",
                    model="bundled-royalty-free-v1",
                    revision="offline",
                    parameters={
                        "track_id": track["track_id"],
                        "category": track["category"],
                        "title": track.get("title"),
                        "license": track["license"],
                        "source": track["source"],
                        "attribution_required": bool(track.get("attribution_required", False)),
                        "attribution_text": track.get("attribution_text"),
                        "looped": request.target_duration_sec > source_dur,
                        "trimmed": request.target_duration_sec < source_dur,
                        "volume": self.volume,
                        "fade_in_sec": self.fade_in_sec,
                        "fade_out_sec": self.fade_out_sec,
                    },
                    status="succeeded",
                    validation_status="valid",
                    limitations=("bundled_royalty_free_loop_not_ai_music",),
                )
            )

        latency_ms = max(1, int((time.monotonic() - started) * 1000))
        return MusicGenerationResult(
            candidates=tuple(candidates),
            provider="local-bundled",
            model="bundled-royalty-free-v1",
            revision="offline",
            latency_ms=latency_ms,
            cost_basis="local-cpu-free",
        )

    def release(self) -> None:
        return None


def _encode_vlq(value: int) -> bytes:
    buf = [value & 0x7F]
    value >>= 7
    while value:
        buf.append((value & 0x7F) | 0x80)
        value >>= 7
    buf.reverse()
    return bytes(buf)


def _parse_key(key_str: str | None) -> tuple[int, bool]:
    if not key_str or not key_str.strip():
        return 60, False
    cleaned = key_str.strip().upper().replace("MAJOR", "").replace("MINOR", "M").strip()
    is_minor = cleaned.endswith("M") and len(cleaned) >= 2
    root_name = cleaned[:-1].strip() if is_minor else cleaned
    semitone = _NOTE_SEMITONES.get(root_name, 0)
    return 60 + semitone, is_minor


def _write_standard_midi(
    path: Path,
    *,
    notes: list[tuple[int, int, int]],
    tempo_bpm: int,
    program: int = 0,
    ticks_per_beat: int = 480,
) -> None:
    """Write a valid Standard MIDI Type-0 file with zero external dependencies."""
    tempo_us = int(60_000_000 / max(40, min(200, tempo_bpm)))
    events = bytearray()
    events.extend(b"\x00\xff\x51\x03" + tempo_us.to_bytes(3, "big"))
    events.extend(b"\x00" + bytes([0xC0, program & 0x7F]))

    for midi_note, duration_ticks, velocity in notes:
        events.extend(b"\x00" + bytes([0x90, midi_note & 0x7F, velocity & 0x7F]))
        events.extend(_encode_vlq(max(1, duration_ticks)) + bytes([0x80, midi_note & 0x7F, 0]))

    events.extend(b"\x00\xff\x2f\x00")
    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, ticks_per_beat)
    track = b"MTrk" + struct.pack(">I", len(events)) + bytes(events)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.mid")
    tmp_path.write_bytes(header + track)
    os.replace(tmp_path, path)


def _midi_to_hz(midi_note: int) -> float:
    return float(440.0 * (2.0 ** ((midi_note - 69) / 12.0)))


class LocalProceduralMusicGenerator(MusicGeneratorPort):
    """Lightweight deterministic CPU-only procedural music + MIDI + WAV synthesizer."""

    def __init__(self, *, generate_midi: bool = True, sample_rate: int = 22050) -> None:
        self.generate_midi = generate_midi
        self.sample_rate = sample_rate

    def generate_candidates(self, request: MusicGenerationRequest) -> MusicGenerationResult:
        if request.mode != "instrumental":
            raise PermanentTaskError(
                f"Music mode '{request.mode}' is not supported by procedural music generator."
            )
        if request.target_duration_sec <= 0:
            raise PermanentTaskError("Music target_duration_sec must be positive.")
        if request.candidate_count < 1:
            raise PermanentTaskError("Music candidate_count must be >= 1.")

        started = time.monotonic()
        tempo_bpm = request.tempo_bpm or 80
        base_seed = request.seed if request.seed is not None else 42
        root_midi, is_minor = _parse_key(request.key)
        if not request.key and any(
            w in request.mood.lower() for w in ("sad", "nostalgic", "melanchol", "minor")
        ):
            is_minor = True
        scale = (0, 2, 3, 5, 7, 8, 10, 12) if is_minor else (0, 2, 4, 5, 7, 9, 11, 12)
        is_pad = any("pad" in i.lower() or "string" in i.lower() for i in request.instruments)
        midi_program = 89 if is_pad else 0

        beat_sec = 60.0 / max(40, min(200, tempo_bpm))
        ticks_per_beat = 480
        request.output_dir.mkdir(parents=True, exist_ok=True)
        candidates: list[MusicCandidateResult] = []

        for idx in range(request.candidate_count):
            cand_id = f"cand_{idx + 1:02d}"
            cand_seed = base_seed + idx
            rng = random.Random(
                f"{request.project_id}:{request.mood}:{request.style}:{tempo_bpm}:{cand_seed}"
            )

            midi_notes: list[tuple[int, int, int]] = []
            elapsed = 0.0
            while elapsed < request.target_duration_sec:
                step_beats = rng.choice((0.5, 1.0, 1.0, 2.0))
                step_sec = min(step_beats * beat_sec, request.target_duration_sec - elapsed)
                if step_sec <= 0.02:
                    break
                degree = rng.choice(scale)
                midi_note = root_midi + degree - (12 if is_pad else 0)
                ticks = max(1, int((step_sec / beat_sec) * ticks_per_beat))
                midi_notes.append((midi_note, ticks, 76))
                elapsed += step_sec

            midi_path: Path | None = None
            if self.generate_midi:
                midi_path = request.output_dir / f"{cand_id}.mid"
                _write_standard_midi(
                    midi_path,
                    notes=midi_notes,
                    tempo_bpm=tempo_bpm,
                    program=midi_program,
                    ticks_per_beat=ticks_per_beat,
                )

            wav_path = request.output_dir / f"{cand_id}.wav"
            self._render_notes_wav(
                wav_path,
                notes=midi_notes,
                target_duration_sec=request.target_duration_sec,
                tempo_bpm=tempo_bpm,
                is_pad=is_pad,
            )

            candidates.append(
                MusicCandidateResult(
                    candidate_id=cand_id,
                    audio_path=wav_path,
                    audio_format="wav",
                    duration_sec=request.target_duration_sec,
                    sample_rate=self.sample_rate,
                    channels=1,
                    seed=cand_seed,
                    provider="local-procedural",
                    model="procedural-synth-v1",
                    revision="offline",
                    parameters={
                        "mood": request.mood,
                        "style": request.style,
                        "tempo_bpm": tempo_bpm,
                        "key": request.key,
                        "instruments": list(request.instruments),
                        "midi_path": str(midi_path) if midi_path is not None else None,
                        "note_count": len(midi_notes),
                    },
                    status="succeeded",
                    validation_status="valid",
                    limitations=("procedural_cpu_synthesis_not_ai_music",),
                )
            )

        latency_ms = max(1, int((time.monotonic() - started) * 1000))
        return MusicGenerationResult(
            candidates=tuple(candidates),
            provider="local-procedural",
            model="procedural-synth-v1",
            revision="offline",
            latency_ms=latency_ms,
            cost_basis="local-cpu-free",
        )

    def _render_notes_wav(
        self,
        path: Path,
        *,
        notes: list[tuple[int, int, int]],
        target_duration_sec: float,
        tempo_bpm: int,
        is_pad: bool,
    ) -> None:
        total_samples = max(1, round(target_duration_sec * self.sample_rate))
        beat_sec = 60.0 / max(40, min(200, tempo_bpm))
        samples = [0.0] * total_samples
        cursor = 0

        for midi_note, ticks, _vel in notes:
            note_sec = (ticks / 480.0) * beat_sec
            note_samples = max(1, min(total_samples - cursor, round(note_sec * self.sample_rate)))
            freq = _midi_to_hz(midi_note)
            fifth_freq = freq * 1.5
            attack = max(1, int((0.08 if is_pad else 0.015) * self.sample_rate))
            for i in range(note_samples):
                t = i / self.sample_rate
                env = min(1.0, i / attack) * math.exp((-1.2 if is_pad else -3.5) * t)
                val = (
                    0.7 * math.sin(2.0 * math.pi * freq * t)
                    + 0.3 * math.sin(2.0 * math.pi * fifth_freq * t)
                )
                samples[cursor + i] += val * env * 0.25
            cursor += note_samples
            if cursor >= total_samples:
                break

        fade = min(total_samples // 6, int(0.05 * self.sample_rate))
        pcm_bytes = bytearray()
        for i, val in enumerate(samples):
            if i < fade:
                val *= i / max(1, fade)
            elif i > total_samples - fade:
                val *= (total_samples - i) / max(1, fade)
            pcm = max(-32767, min(32767, int(val * 32767)))
            pcm_bytes.extend(struct.pack("<h", pcm))

        tmp_path = path.with_name(f".{path.name}.tmp.wav")
        try:
            with wave.open(str(tmp_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(self.sample_rate)
                wf.writeframes(bytes(pcm_bytes))
            os.replace(tmp_path, path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def release(self) -> None:
        return None
