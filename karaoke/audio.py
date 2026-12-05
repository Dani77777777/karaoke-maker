"""Ler e descodificar áudio com o ffmpeg/ffprobe (aceita praticamente qualquer formato)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kwargs
    )


def probe(path: Path) -> dict:
    """Duração e etiquetas (título/artista) do ficheiro. Falha se não houver áudio."""
    result = run([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration:format_tags:stream=codec_type:stream_tags",
        "-of", "json", str(path),
    ])
    if result.returncode != 0:
        raise RuntimeError("O ficheiro não parece ser um áudio válido.\n" + result.stderr[-500:])
    info = json.loads(result.stdout or "{}")
    streams = info.get("streams", [])
    if not any(s.get("codec_type") == "audio" for s in streams):
        raise RuntimeError("O ficheiro não tem nenhuma faixa de áudio.")
    fmt = info.get("format", {})
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    # Alguns formatos (ogg/opus) guardam as etiquetas na faixa e não no contentor.
    for stream in streams:
        for key, value in (stream.get("tags") or {}).items():
            tags.setdefault(key.lower(), value)
    try:
        duration = float(fmt.get("duration") or 0)
    except ValueError:
        duration = 0.0
    return {
        "duration": duration,
        "title": (tags.get("title") or "").strip() or None,
        "artist": (tags.get("artist") or tags.get("album_artist") or "").strip() or None,
    }


def load_mono(path: Path, samplerate: int = 16000):
    """Áudio em memória, mono float32 (o formato que o Whisper usa).

    Descodificamos nós com o ffmpeg em vez de deixar o faster-whisper usar o PyAV:
    as versões recentes do PyAV mudaram a API e partem a leitura do faster-whisper.
    """
    import numpy as np

    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(samplerate),
         "-f", "f32le", "pipe:1"],
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError("Não consegui ler a voz isolada.\n"
                           + result.stderr.decode("utf-8", "replace")[-500:])
    return np.frombuffer(result.stdout, dtype=np.float32).copy()


def decode(src: Path, dst: Path, samplerate: int = 44100, channels: int = 2) -> None:
    """Converte para WAV float 32 bits, estéreo, 44,1 kHz (o formato que o Demucs espera)."""
    result = run([
        "ffmpeg", "-y", "-v", "error", "-i", str(src),
        "-vn", "-ac", str(channels), "-ar", str(samplerate), "-c:a", "pcm_f32le", str(dst),
    ])
    if result.returncode != 0 or not Path(dst).exists():
        raise RuntimeError("Não consegui ler o áudio do ficheiro.\n" + result.stderr[-800:])


def voice_activity_db(samples, samplerate: int, frame: float = 0.02):
    """Nível (dB relativos ao pico) em janelas de `frame` segundos.

    Na voz isolada pelo Demucs o silêncio está mesmo calado, por isso a energia
    diz bem onde há canto, ao contrário dos detetores de fala, que cortam notas
    longas e vocalizos.
    """
    import numpy as np

    hop = max(1, int(frame * samplerate))
    n = len(samples) // hop
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    frames = samples[: n * hop].reshape(n, hop)
    rms = np.sqrt((frames.astype(np.float64) ** 2).mean(axis=1)) + 1e-9
    return (20 * np.log10(rms / rms.max())).astype(np.float32)


def activity_thresholds(db) -> tuple[float, float]:
    """(limiar de canto, limiar do portão) em dB, adaptados a cada música.

    Normalmente -32 / -40 dB relativos ao pico. Mas quando o Demucs deixa restos
    do instrumental na voz isolada (o "chão" fica alto, p. ex. -30 dB), os dois
    sobem para ficar acima desses restos e não os confundir com canto.
    """
    import numpy as np

    valid = db[db > -90]
    floor = float(np.percentile(valid, 10)) if len(valid) else -90.0
    active = min(max(-32.0, floor + 6.0), -22.0)
    gate = min(max(-40.0, floor + 4.0), active - 3.0)
    return active, gate
