"""Separar a voz do instrumental com o Demucs (htdemucs)."""

from __future__ import annotations

import gc
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf
import torch

from . import config


def model_is_cached() -> bool:
    checkpoints = config.MODELS_DIR / "torch" / "hub" / "checkpoints"
    return checkpoints.is_dir() and any(checkpoints.glob("*.th"))


class _ProgressTqdm:
    """Faz-se passar pelo módulo tqdm dentro do Demucs para sabermos o progresso.

    O demucs.apply faz `tqdm.tqdm(futures)` sobre os pedaços da música; cada
    modelo do conjunto (bag) é uma volta completa.
    """

    def __init__(self, callback: Callable[[float], None], loops: int):
        self.callback = callback
        self.loops = max(loops, 1)
        self.loop = 0

    def tqdm(self, iterable, *args, **kwargs):
        items = list(iterable)
        total = max(len(items), 1)
        loop = self.loop
        self.loop += 1
        for i, item in enumerate(items):
            yield item
            self.callback(min((loop + (i + 1) / total) / self.loops, 1.0))


def _apply(model, wav: torch.Tensor, device: str, hook: _ProgressTqdm) -> torch.Tensor:
    import demucs.apply as demucs_apply

    original = demucs_apply.tqdm
    demucs_apply.tqdm = hook
    hook.loop = 0
    try:
        with torch.no_grad():
            return demucs_apply.apply_model(
                model, wav[None], device=device, shifts=1, split=True,
                overlap=0.25, progress=True, num_workers=0,
            )[0]
    finally:
        demucs_apply.tqdm = original


def _is_gpu_memory_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return isinstance(exc, torch.cuda.OutOfMemoryError) or "out of memory" in text or "cuda" in text


def separate(
    audio_path: Path,
    vocals_path: Path,
    instrumental_path: Path,
    on_progress: Callable[[float], None] = lambda f: None,
) -> str:
    """Escreve vocals.wav e instrumental.wav. Devolve o dispositivo usado ("cuda"/"cpu")."""
    from demucs.pretrained import get_model

    model = get_model(config.DEMUCS_MODEL)
    model.eval()

    data, samplerate = sf.read(str(audio_path), dtype="float32", always_2d=True)
    if samplerate != model.samplerate:
        raise RuntimeError(f"Taxa de amostragem inesperada: {samplerate} Hz.")
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)

    wav = torch.from_numpy(np.ascontiguousarray(data.T))  # (canais, amostras)
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    wav = (wav - mean) / std

    loops = len(getattr(model, "models", [model]))
    hook = _ProgressTqdm(on_progress, loops)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    try:
        sources = _apply(model, wav, device, hook)
    except RuntimeError as exc:
        if device != "cuda" or not _is_gpu_memory_error(exc):
            raise
        # Sem memória na GPU: volta a tentar no processador (mais lento, mas acaba).
        gc.collect()
        torch.cuda.empty_cache()
        device = "cpu"
        sources = _apply(model, wav, device, hook)

    sources = sources * std + mean
    names = list(model.sources)
    vocals = sources[names.index("vocals")]
    instrumental = torch.stack([s for n, s in zip(names, sources) if n != "vocals"]).sum(0)

    sf.write(str(vocals_path), np.clip(vocals.T.cpu().numpy(), -1, 1), samplerate, subtype="PCM_16")
    sf.write(str(instrumental_path), np.clip(instrumental.T.cpu().numpy(), -1, 1), samplerate, subtype="PCM_16")

    del model, sources, vocals, instrumental, wav
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    on_progress(1.0)
    return device
