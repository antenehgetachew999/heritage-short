from __future__ import annotations

from pathlib import Path
from typing import Any

from heritage_short.adapters.local.audio_utils import write_wav_pcm16_mono
from heritage_short.ports.speech_generator import NarrationSegment, SpeechRequest


class LocalTtsDependencyError(RuntimeError):
    pass


class LocalTtsModelLoadError(RuntimeError):
    pass


class LocalTtsInferenceError(RuntimeError):
    pass


def _import_mms_dependencies() -> tuple[Any, Any, Any]:
    try:
        import torch
        from transformers import AutoTokenizer, VitsModel

        return torch, AutoTokenizer, VitsModel
    except ImportError as exc:
        raise LocalTtsDependencyError(
            "Missing local TTS dependencies. Install with: pip install -e '.[local-tts]'"
        ) from exc


class MmsAmharicSpeechEngine:
    """Local Amharic synthesis using facebook/mms-tts-amh."""

    def __init__(
        self,
        model_id: str,
        cache_dir: Path,
        device_preference: str = "auto",
    ) -> None:
        self.model_id = model_id
        self.cache_dir = cache_dir
        self.device_preference = device_preference
        self._tokenizer: Any | None = None
        self._model: Any | None = None
        self._torch: Any | None = None

    def synthesize(self, request: SpeechRequest, output_path: Path) -> NarrationSegment:
        self._ensure_loaded()
        assert self._tokenizer is not None
        assert self._model is not None
        assert self._torch is not None

        try:
            inputs = self._tokenizer(request.text, return_tensors="pt")
            model_device = next(self._model.parameters()).device
            inputs = {key: value.to(model_device) for key, value in inputs.items()}
            with self._torch.no_grad():
                waveform = self._model(**inputs).waveform
            samples = waveform.squeeze().detach().cpu().tolist()
        except Exception as exc:
            raise LocalTtsInferenceError(
                "Amharic local TTS inference failed for a narration segment"
            ) from exc

        sample_rate = int(getattr(self._model.config, "sampling_rate", 16_000))
        duration_sec = write_wav_pcm16_mono(
            path=output_path,
            samples=samples,
            sample_rate=sample_rate,
        )
        return NarrationSegment(
            shot_id=request.shot_id,
            audio_path=output_path,
            duration_sec=round(duration_sec, 3),
        )

    def _ensure_loaded(self) -> None:
        if self._model is not None and self._tokenizer is not None:
            return

        torch, auto_tokenizer, vits_model = _import_mms_dependencies()
        self._torch = torch
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        try:
            tokenizer = auto_tokenizer.from_pretrained(
                self.model_id,
                cache_dir=str(self.cache_dir),
            )
            model = vits_model.from_pretrained(
                self.model_id,
                cache_dir=str(self.cache_dir),
            )
        except Exception as exc:
            raise LocalTtsModelLoadError(
                f"Unable to load Amharic model '{self.model_id}'."
            ) from exc

        device = self._resolve_device(torch)
        try:
            model = model.to(device)
        except Exception as exc:
            if str(device) == "mps" and self.device_preference.lower().strip() == "auto":
                model = model.to(torch.device("cpu"))
            else:
                raise LocalTtsModelLoadError(
                    f"Unable to place Amharic model '{self.model_id}' on device '{device}'."
                ) from exc
        model.eval()

        self._tokenizer = tokenizer
        self._model = model

    def _resolve_device(self, torch: Any) -> Any:
        preference = self.device_preference.lower().strip()
        if preference == "cpu":
            return torch.device("cpu")
        if preference == "mps":
            if bool(getattr(torch.backends, "mps", None)) and torch.backends.mps.is_available():
                return torch.device("mps")
            return torch.device("cpu")
        if preference == "auto":
            if bool(getattr(torch.backends, "mps", None)) and torch.backends.mps.is_available():
                return torch.device("mps")
            return torch.device("cpu")
        return torch.device("cpu")
