"""Transcrever a voz isolada com o faster-whisper, com o tempo de cada palavra."""

from __future__ import annotations

import gc
import os
import re
import sys
from pathlib import Path
from typing import Callable

import numpy as np

from . import config

# Frases que o Whisper "inventa" em partes sem voz (vêm dos dados de treino com legendas).
HALLUCINATIONS = re.compile(
    r"amara\.org|\blegendas?\b|subtitles? by|thanks? for watching|acesse o (nosso )?canal|ative o sininho|"
    r"obrigad[oa] por (assistir|ver)|inscreva-se|subscribe|www\.|\.com\b|"
    r"sous-titres|untertitel",
    re.IGNORECASE,
)
SYMBOLS_ONLY = re.compile(r"^[\W_♪♫]+$")
# Segmentos que, sozinhos, são quase sempre inventados (ruído ou restos do instrumental).
LONE_HALLUCINATION = re.compile(r"^\s*(thank you|thanks|obrigad[oa]|tchau|bye)[\s.!]*$|^[\d\s.,!?-]+$", re.IGNORECASE)


def _prepare_cuda() -> bool:
    """No Windows, o CTranslate2 usa o cuDNN e o cuBLAS que vêm dentro do PyTorch.

    Importar o torch carrega essas DLLs; juntamos também a pasta ao caminho de
    pesquisa, para o CTranslate2 as encontrar quando as pedir.
    """
    try:
        import torch
    except Exception:
        return False
    if os.name == "nt":
        lib = Path(torch.__file__).parent / "lib"
        if lib.is_dir():
            os.add_dll_directory(str(lib))
            os.environ["PATH"] = str(lib) + os.pathsep + os.environ.get("PATH", "")
    return torch.cuda.is_available()


def model_is_cached() -> bool:
    from faster_whisper.utils import download_model

    try:
        download_model(config.WHISPER_MODEL, local_files_only=True)
        return True
    except Exception:
        return False


def load_model():
    from faster_whisper import WhisperModel

    wants = config.WHISPER_DEVICE
    if wants != "cpu" and _prepare_cuda():
        try:
            return WhisperModel(config.WHISPER_MODEL, device="cuda", compute_type="int8_float16"), "cuda"
        except Exception as exc:  # sem cuDNN, sem memória, etc.
            print(f"[transcrição] GPU indisponível ({exc}); a usar o processador.", file=sys.stderr)
    return WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8"), "cpu"


SR = 16000
FRAME = 0.02            # resolução da atividade vocal (s)
GATE_DB = -40.0         # abaixo disto (relativo ao pico da voz isolada) é silêncio
ACTIVE_DB = -32.0       # acima disto conta como "há canto"
GAP_FILL_MIN = 2.0      # zonas com canto e sem letra a partir deste tamanho levam 2.ª passagem

WHISPER_OPTIONS = dict(
    task="transcribe",
    beam_size=5,
    word_timestamps=True,
    # Sem o VAD do faster-whisper: o Silero foi treinado com fala e corta notas longas
    # e vocalizos (numa música real faltavam os últimos 20 s). Usamos a energia da voz isolada.
    vad_filter=False,
    condition_on_previous_text=False,  # evita ciclos de frases repetidas
    hallucination_silence_threshold=2.0,
)


def _gate(samples, db, threshold: float = GATE_DB, pad: float = 0.35):
    """Silencia (zeros) o que está abaixo do limiar, com uma margem à volta do canto."""
    on = (db > threshold).astype(np.float32)
    k = int(pad / FRAME)
    on = np.convolve(on, np.ones(2 * k + 1, dtype=np.float32), "same") > 0
    mask = np.repeat(on, int(FRAME * SR))
    mask = np.pad(mask, (0, max(0, len(samples) - len(mask))))[: len(samples)]
    return samples * mask


def _activity(db, start: float, end: float, threshold: float = ACTIVE_DB) -> float:
    """Fração do intervalo com canto."""
    a, b = max(0, int(start / FRAME)), max(0, int(end / FRAME))
    window = db[a:b]
    return float((window > threshold).mean()) if len(window) else 0.0


def _keep(seg, db, offset: float = 0.0, active_db: float = ACTIVE_DB) -> dict | None:
    """Segmento do Whisper -> dict, ou None se for de deitar fora (alucinação, silêncio)."""
    text = (seg.text or "").strip()
    if not text or HALLUCINATIONS.search(text) or LONE_HALLUCINATION.match(text):
        return None
    if seg.no_speech_prob > 0.7 and seg.avg_logprob < -1.0:
        return None
    start, end = float(seg.start) + offset, float(seg.end) + offset
    # Texto "ouvido" onde a voz isolada está calada é inventado (créditos, "acesse o canal"...).
    if _activity(db, start - 0.3, end + 0.3, active_db) < 0.1:
        return None
    words = []
    for w in seg.words or []:
        token = (w.word or "").strip()
        if not token or SYMBOLS_ONLY.match(token):
            continue
        words.append({
            "text": token,
            "start": round(float(w.start) + offset, 3),
            "end": round(float(w.end) + offset, 3),
            "prob": round(float(w.probability), 3),
        })
    if not words:
        return None
    return {"text": text, "start": round(start, 3), "end": round(end, 3), "words": words}


def _uncovered(db, segments: list[dict], min_len: float,
               active_db: float = ACTIVE_DB) -> list[tuple[float, float]]:
    """Zonas com canto onde não há nenhuma palavra transcrita."""
    active = db > active_db
    covered = np.zeros_like(active)
    for seg in segments:
        for w in seg["words"]:
            covered[max(0, int((w["start"] - 0.3) / FRAME)):int((w["end"] + 0.3) / FRAME)] = True
    out, start = [], None
    for i, flag in enumerate(active & ~covered):
        t = i * FRAME
        if flag and start is None:
            start = t
        elif not flag and start is not None:
            if out and start - out[-1][1] < 0.8:  # junta zonas quase seguidas
                out[-1] = (out[-1][0], t)
            else:
                out.append((start, t))
            start = None
    if start is not None:
        out.append((start, len(active) * FRAME))
    return [(a, b) for a, b in out if b - a >= min_len]


def transcribe(
    vocals_path: Path,
    duration: float,
    language: str | None = None,
    on_progress: Callable[[float], None] = lambda f: None,
) -> dict:
    from .audio import activity_thresholds, load_mono, voice_activity_db

    samples = load_mono(vocals_path, SR)
    db = voice_activity_db(samples, SR, FRAME)
    active_db, gate_db = activity_thresholds(db)
    print(f"[transcrição] limiares: canto > {active_db:.0f} dB, portão {gate_db:.0f} dB", file=sys.stderr)
    gated = _gate(samples, db, gate_db)
    model, device = load_model()
    print(f"[transcrição] modelo {config.WHISPER_MODEL} em {device}", file=sys.stderr)

    segments, info = model.transcribe(gated, language=language, **WHISPER_OPTIONS)
    out: list[dict] = []
    for seg in segments:  # o gerador vai transcrevendo à medida que avançamos
        if duration:
            on_progress(min(seg.end / duration, 1.0) * 0.85)
        item = _keep(seg, db, active_db=active_db)
        if item:
            out.append(item)

    # 2.ª passagem: cada zona com canto e sem letra é transcrita sozinha
    # (o Whisper às vezes salta partes, sobretudo no fim das músicas).
    # Sem a letra anterior como contexto: num final com vocalizos, o contexto
    # fazia o Whisper repetir a linha anterior em vez de ouvir.
    gaps = _uncovered(db, out, GAP_FILL_MIN, active_db)
    added = 0
    for k, (a, b) in enumerate(gaps):
        a0, b0 = max(0.0, a - 0.5), min(len(samples) / SR, b + 0.5)
        segs, _ = model.transcribe(gated[int(a0 * SR):int(b0 * SR)], language=info.language,
                                   **WHISPER_OPTIONS)
        for seg in segs:
            item = _keep(seg, db, offset=a0, active_db=active_db)
            if not item:
                continue
            item["words"] = [w for w in item["words"] if a - 0.3 <= w["start"] <= b + 0.3]
            if item["words"]:
                item["gap_fill"] = True
                out.append(item)
                added += 1
        on_progress(0.85 + 0.15 * (k + 1) / len(gaps))
    out.sort(key=lambda s: s["start"])
    print(f"[transcrição] {len(out)} segmentos ({added} da 2.ª passagem em {len(gaps)} zonas)", file=sys.stderr)

    result = {
        "language": info.language,
        "language_probability": round(float(info.language_probability), 3),
        "model": config.WHISPER_MODEL,
        "device": device,
        "segments": out,
    }
    del model
    gc.collect()
    on_progress(1.0)
    return result
