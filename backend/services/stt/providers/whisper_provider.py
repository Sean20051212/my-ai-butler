import io

from backend.config import (
    WHISPER_COMPUTE_TYPE,
    WHISPER_DEVICE,
    WHISPER_INITIAL_PROMPT,
    WHISPER_LANGUAGE,
    WHISPER_MODEL_SIZE,
)
from backend.services.stt.base import BaseSTTProvider


class WhisperSTTProvider(BaseSTTProvider):
    """Local speech-to-text via faster-whisper (CTranslate2 backend).

    Runs entirely offline.  By default it loads the *small* model in int8 on
    the CPU: this keeps it off the GPU, which is already tight (CosyVoice2 +
    Ollama leave little VRAM headroom), at the cost of a few seconds of latency
    per short utterance.

    ``faster_whisper`` is an optional dependency (see requirements-optional.txt).
    It is imported lazily on first use so the app — and the test suite — keep
    working without it installed; voice input simply stays unavailable until it
    is present, while text chat is unaffected.
    """

    def __init__(
        self,
        model_size: str = WHISPER_MODEL_SIZE,
        device: str = WHISPER_DEVICE,
        compute_type: str = WHISPER_COMPUTE_TYPE,
        language: str = WHISPER_LANGUAGE,
        initial_prompt: str = WHISPER_INITIAL_PROMPT,
    ) -> None:
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type
        # "" means auto-detect; default is "zh" (Chinese-primary butler).
        self._language = language or None
        # Biases decoding toward proper nouns like 芙寧娜; "" → no bias.
        self._initial_prompt = initial_prompt or None
        self._model = None  # lazily loaded on first transcribe()

    def _get_model(self):
        if self._model is None:
            import sys
            print(f"[STT] loading whisper '{self._model_size}' on {self._device} "
                  f"(python: {sys.executable})")
            if self._device == "cuda":
                self._register_cuda_dll_dirs()
            # Heavy, optional import — kept out of module import so a missing
            # dependency only surfaces when voice input is actually used.
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                self._model_size,
                device=self._device,
                compute_type=self._compute_type,
            )
        return self._model

    @staticmethod
    def _register_cuda_dll_dirs() -> None:
        """Put the CUDA DLLs on Windows' DLL search path.

        ctranslate2 (faster-whisper's backend) needs cublas/cudnn/cudart at load
        time. The nvidia-*-cu12 pip packages ship them under
        site-packages/nvidia/*/bin, which Windows doesn't search by default and
        which PATH exposes inconsistently across launchers ("cublas64_12.dll is
        not found" under the start.bat cmd). Register those dirs both via
        add_dll_directory *and* by prepending PATH — belt and suspenders, since
        native loaders don't all honour add_dll_directory.
        """
        import glob
        import os
        import site
        import sys

        if sys.platform != "win32":
            return
        roots = list(site.getsitepackages())
        try:
            roots.append(site.getusersitepackages())
        except Exception:
            pass
        dirs = []
        for root in roots:
            dirs += glob.glob(os.path.join(root, "nvidia", "*", "bin"))
        dirs = sorted(set(dirs))
        for bin_dir in dirs:
            if hasattr(os, "add_dll_directory"):
                try:
                    os.add_dll_directory(bin_dir)
                except Exception:
                    pass
        if dirs:
            os.environ["PATH"] = os.pathsep.join(dirs) + os.pathsep + os.environ.get("PATH", "")
        print(f"[STT] CUDA DLL dirs registered ({len(dirs)}): {dirs}")

    def transcribe(self, audio: bytes) -> str:
        if not audio:
            return ""

        segments, _info = self._get_model().transcribe(
            io.BytesIO(audio),
            language=self._language,
            # Bias decoding toward proper nouns (e.g. 芙寧娜) whisper mangles.
            initial_prompt=self._initial_prompt,
            # Greedy decoding (beam_size=1) is ~30-40% faster than beam search
            # with only a small accuracy cost — worth it since STT is the biggest
            # serial blocker in the response pipeline.
            beam_size=1,
            # Silero VAD strips non-speech before transcription. Without it,
            # Whisper hallucinates on silence — typically YouTube-subtitle
            # credits ("字幕by…", "謝謝觀看") baked into its training data. With
            # it, pressing the mic without speaking yields an empty string.
            vad_filter=True,
        )
        # segments is a generator; joining consumes it and runs the decode.
        return "".join(segment.text for segment in segments).strip()
