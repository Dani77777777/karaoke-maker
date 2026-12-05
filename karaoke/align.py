"""Alinhar dois áudios da mesma música (p. ex. o instrumental oficial com a versão com voz).

Compara a "força dos ataques" (spectral flux) dos dois sinais, a 100 imagens por
segundo, e procura o desfasamento com maior correlação. Funciona mesmo que um
dos ficheiros tenha mais silêncio no início, outro volume ou outra compressão.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .audio import load_mono

SAMPLERATE = 8000
N_FFT = 512
HOP = 80                      # 10 ms -> resolução de 1/100 s
FRAME_RATE = SAMPLERATE / HOP


def _flux(x: np.ndarray) -> np.ndarray:
    """Spectral flux: quanto a energia sobe de uma janela para a seguinte (marca os ataques)."""
    if len(x) < N_FFT:
        x = np.pad(x, (0, N_FFT - len(x)))
    window = np.hanning(N_FFT).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, N_FFT)[::HOP]
    out, previous = [], None
    for start in range(0, len(frames), 4000):  # aos bocados, para poupar memória
        mag = np.abs(np.fft.rfft(frames[start:start + 4000] * window, axis=1)).astype(np.float32)
        logmag = np.log1p(100.0 * mag)
        if previous is not None:
            logmag = np.vstack([previous, logmag])
        out.append(np.maximum(np.diff(logmag, axis=0), 0).sum(axis=1))
        previous = logmag[-1:]
    flux = np.concatenate(out) if out else np.zeros(1, dtype=np.float32)
    flux -= flux.mean()
    std = flux.std()
    return flux / std if std > 0 else flux


def find_offset(reference: Path, other: Path, max_shift: float = 60.0) -> dict:
    """Desfasamento d (s) tal que um som no instante t de `reference` está em t + d em `other`.

    Devolve também a confiança: `score` (correlação normalizada no pico, 0 a 1)
    e `ratio` (pico / segundo melhor pico longe dele; > 1,3 = pico claro).
    """
    a = _flux(load_mono(reference, SAMPLERATE))
    b = _flux(load_mono(other, SAMPLERATE))
    size = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    corr = np.fft.irfft(np.conj(np.fft.rfft(a, size)) * np.fft.rfft(b, size), size)

    max_lag = int(max_shift * FRAME_RATE)
    lags = np.arange(-min(max_lag, len(a) - 1), min(max_lag, len(b) - 1) + 1)
    values = corr[lags % size]
    # Normaliza pela sobreposição de cada desfasamento (desfasamentos grandes sobrepõem menos).
    overlap = np.minimum(len(a), len(b) - lags) - np.maximum(0, -lags)
    overlap = np.maximum(overlap, 1)
    values = values / overlap
    # Desfasamentos com pouca sobreposição (< 30% da música) não contam.
    values[overlap < 0.3 * min(len(a), len(b))] = -np.inf

    # Em empate técnico (música muito repetitiva), fica o desfasamento mais pequeno:
    # na prática, o instrumental oficial e a versão com voz diferem poucos segundos.
    top = float(values.max())
    near = np.flatnonzero(values >= top - 0.01 * abs(top))
    best = int(near[np.argmin(np.abs(lags[near]))])
    score = float(values[best])
    far = np.abs(lags - lags[best]) > FRAME_RATE  # mais de 1 s ao lado
    runner_up = float(values[far].max()) if far.any() else 0.0
    ratio = score / runner_up if runner_up > 0 else float("inf")
    return {
        "offset": round(float(lags[best]) / FRAME_RATE, 3),
        "score": round(score, 3),
        "ratio": round(min(ratio, 99.0), 2),
    }


def is_reliable(result: dict) -> bool:
    """O instrumental corresponde à música, com um desfasamento sem ambiguidade?

    Instrumental certo: score ~0,6+ e ratio ~1,5+. Outra música (ou outra versão):
    score baixo, ou um pico que não se destaca dos vizinhos (ratio ~1,0).
    """
    return result["score"] >= 0.3 and result["ratio"] >= 1.1


def shift_lines(lines: list[dict], offset: float, duration: float) -> list[dict]:
    """Muda os tempos da letra para o instrumental, descartando o que fica fora dele."""
    from .lyrics import make_line

    out = []
    for line in lines:
        words = [
            {**w, "start": round(w["start"] + offset, 3), "end": round(w["end"] + offset, 3)}
            for w in line["words"]
        ]
        words = [w for w in words if w["start"] >= 0 and w["end"] <= duration + 0.5]
        if words:
            out.append(make_line(words))
    return out
