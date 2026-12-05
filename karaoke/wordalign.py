"""Acertar o tempo de cada palavra com alinhamento forçado.

O Whisper é ótimo a saber O QUE se canta, mas fraco a saber QUANDO (os tempos
por palavra dele derivam, sobretudo em canto). Aqui damos o texto do Whisper e
a voz isolada ao modelo MMS da Meta (wav2vec2 multilíngue, vem com o torchaudio):
ele encontra onde está cada letra no áudio, ao centésimo de segundo.

Cada segmento do Whisper é alinhado numa janela à volta dele, com um "*" em cada
ponta que absorve canto que não é desse segmento. Se o alinhamento de um trecho
sair mau, esse trecho fica com os tempos do Whisper: nunca piora o resultado.
"""

from __future__ import annotations

import gc
import re
import sys
import unicodedata
from pathlib import Path
from typing import Callable

import numpy as np

from . import config

WINDOW_PAD = 1.5    # s de margem antes e depois de cada segmento
MAX_WINDOW = 40.0   # s: segmentos maiores são partidos na maior pausa
MIN_SCORE = 0.12    # confiança média mínima (0-1) para aceitar o alinhamento de um trecho
FRAME = 0.02
ACTIVE_DB = -32.0

_NOT_ALIGNABLE = re.compile(r"[^a-z']")


def model_is_cached() -> bool:
    return (config.MODELS_DIR / "torch" / "hub" / "checkpoints" / "model.pt").exists()


def romanize(word: str) -> str:
    """'Belém,' -> 'belem'. O modelo só conhece a-z e o apóstrofo."""
    text = unicodedata.normalize("NFKD", word.lower().replace("’", "'"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return _NOT_ALIGNABLE.sub("", text)


def _groups(segments: list[dict]):
    """Listas de palavras a alinhar de cada vez (segmentos, partidos se forem compridos)."""
    for seg in segments:
        pending = [seg["words"]]
        while pending:
            words = pending.pop(0)
            if len(words) < 2 or words[-1]["end"] - words[0]["start"] <= MAX_WINDOW:
                yield seg, words
                continue
            gaps = [words[i]["start"] - words[i - 1]["end"] for i in range(1, len(words))]
            cut = 1 + int(np.argmax(gaps))
            pending[0:0] = [words[:cut], words[cut:]]


MAX_HOLD = 6.0      # s: uma nota nunca se estende mais do que isto para lá do fim alinhado


def _extend_ends(words: list[dict], db: np.ndarray, limit: float, active_db: float = ACTIVE_DB) -> None:
    """O fim de cada palavra vai até a voz parar (notas longas) ou até à palavra seguinte."""
    for i, w in enumerate(words):
        stop = words[i + 1]["start"] if i + 1 < len(words) else limit
        stop = min(stop, w["end"] + MAX_HOLD)
        f = int(w["end"] / FRAME)
        last = int(stop / FRAME)
        quiet = 0
        while f < min(last, len(db)):
            quiet = quiet + 1 if db[f] <= active_db else 0
            if quiet >= 8:  # 160 ms calado: a nota acabou
                f -= quiet - 1
                break
            f += 1
        w["end"] = round(max(w["end"], min(f * FRAME, stop)), 3)


def align(
    vocals_path: Path,
    segments: list[dict],
    on_progress: Callable[[float], None] = lambda f: None,
) -> dict:
    """Ajusta (no próprio `segments`) start/end de cada palavra. Devolve estatísticas."""
    import warnings

    import torch
    from torchaudio.pipelines import MMS_FA

    # O forced_align está marcado como obsoleto no torchaudio 2.8 (sai na 2.9):
    # é por isso que o PyTorch está fixo na 2.8 (requirements-torch-*.txt).
    warnings.filterwarnings("ignore", message=".*forced_align has been deprecated.*")

    from .audio import activity_thresholds, load_mono, voice_activity_db

    sr = MMS_FA.sample_rate
    samples = load_mono(vocals_path, sr)
    total = len(samples) / sr
    db = voice_activity_db(samples, sr, FRAME)
    active_db, _ = activity_thresholds(db)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = MMS_FA.get_model(with_star=True).to(device).eval()
    tokenizer, aligner = MMS_FA.get_tokenizer(), MMS_FA.get_aligner()

    groups = list(_groups(segments))
    stats = {"groups": len(groups), "aligned": 0, "fallback": 0, "device": device, "scores": []}
    for gi, (seg, words) in enumerate(groups):
        try:
            tokens = [romanize(w["text"]) for w in words]
            index = [i for i, t in enumerate(tokens) if t]
            if not index:
                raise ValueError("sem letras alinháveis")
            start = max(0.0, words[0]["start"] - WINDOW_PAD)
            end = min(total, words[-1]["end"] + WINDOW_PAD)
            clip = torch.from_numpy(np.ascontiguousarray(samples[int(start * sr):int(end * sr)])).to(device)[None]
            with torch.inference_mode():
                emission, _ = model(clip)
            spans = aligner(emission[0].float().cpu(), tokenizer(["*"] + [tokens[i] for i in index] + ["*"]))[1:-1]
            seconds_per_frame = clip.size(1) / emission.size(1) / sr
            score = float(np.mean([np.mean([s.score for s in word_spans]) for word_spans in spans]))
            stats["scores"].append(round(score, 3))
            if score < MIN_SCORE:
                raise ValueError(f"confiança baixa ({score:.2f})")
            for i, word_spans in zip(index, spans):
                words[i]["start"] = round(start + word_spans[0].start * seconds_per_frame, 3)
                words[i]["end"] = round(start + word_spans[-1].end * seconds_per_frame, 3)
                words[i]["aligned"] = True
            # Palavras sem letras alinháveis (números, símbolos) ficam entre as vizinhas.
            for i, w in enumerate(words):
                if i in index:
                    continue
                prev_end = words[i - 1]["end"] if i > 0 else start
                next_start = next((words[j]["start"] for j in range(i + 1, len(words)) if j in index), prev_end + 0.3)
                w["start"], w["end"] = round(prev_end, 3), round(max(prev_end + 0.05, next_start), 3)
            stats["aligned"] += 1
        except Exception as exc:  # este trecho fica com os tempos do Whisper
            stats["fallback"] += 1
            seg["align_failed"] = True
            print(f"[alinhamento] trecho {gi + 1} ({words[0]['start']:.1f}s): {exc}", file=sys.stderr)
        on_progress((gi + 1) / len(groups))

    # Texto da 2.ª passagem que o alinhador não encontra no áudio é palpite do Whisper
    # (p. ex. num vocalizo): sai. Os segmentos da passagem principal ficam sempre.
    dropped = [s for s in segments if s.get("gap_fill") and s.get("align_failed")]
    segments[:] = [s for s in segments if s not in dropped]
    stats["dropped_gap_fill"] = len(dropped)

    all_words = sorted((w for seg in segments for w in seg["words"]), key=lambda w: w["start"])
    _extend_ends(all_words, db, total, active_db)
    for seg in segments:
        if seg["words"]:
            seg["start"], seg["end"] = seg["words"][0]["start"], seg["words"][-1]["end"]

    del model
    gc.collect()
    if device == "cuda":
        torch.cuda.empty_cache()
    print(f"[alinhamento] {stats['aligned']}/{stats['groups']} trechos alinhados em {device}", file=sys.stderr)
    return stats
