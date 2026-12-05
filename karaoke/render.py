"""Criar o vídeo MP4: fundo animado + onda do som + letra de karaoke + instrumental."""

from __future__ import annotations

import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Callable

from . import config

W, H, FPS = config.VIDEO_WIDTH, config.VIDEO_HEIGHT, config.VIDEO_FPS

# Brilho radial escuro e lento (roxo / azul-noite / ameixa), para a letra sobressair.
BACKGROUND = (
    f"gradients=s={W}x{H}:r={FPS}:n=3:speed=0.004:type=radial:"
    f"x0={round(W * 0.26)}:y0={round(H * 0.19)}:x1={round(W * 0.99)}:y1={round(H * 1.2)}:"
    "c0=0x3A1260:c1=0x101E58:c2=0x2A0A3A"
)


BACKGROUND_PLAIN = f"color=c=0x1B0F3D:s={W}x{H}:r={FPS}"


@lru_cache(maxsize=None)
def has_filter(name: str) -> bool:
    """O ffmpeg instalado tem este filtro? (builds antigos ou mínimos podem não ter)"""
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=30).stdout
    except Exception:
        return False
    return any(line.split()[1:2] == [name] for line in out.splitlines() if line.strip())


@lru_cache(maxsize=1)
def nvenc_available() -> bool:
    """Testa a codificação na GPU NVIDIA com um vídeo minúsculo."""
    try:
        result = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=256x256:d=0.2",
             "-c:v", "h264_nvenc", "-f", "null", "-"],
            capture_output=True, timeout=30,
        )
        return result.returncode == 0
    except Exception:
        return False


def _video_codec_args(use_nvenc: bool) -> list[str]:
    if use_nvenc:
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "23", "-b:v", "0"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"]


def _run_ffmpeg(cmd: list[str], cwd: Path, duration: float, log_path: Path,
                on_progress: Callable[[float], None]) -> int:
    with open(log_path, "w", encoding="utf-8", errors="replace") as log:
        proc = subprocess.Popen(
            cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=log,
            text=True, encoding="utf-8", errors="replace",
        )
        assert proc.stdout is not None
        for raw in proc.stdout:  # -progress pipe:1 escreve "chave=valor" por linha
            key, _, value = raw.strip().partition("=")
            if key in ("out_time_us", "out_time_ms") and value.isdigit() and duration > 0:
                on_progress(min(int(value) / 1_000_000 / duration, 0.999))
        return proc.wait()


def render(job_dir: Path, ass_name: str, output_name: str, duration: float,
           audio_name: str = "instrumental.wav",
           on_progress: Callable[[float], None] = lambda f: None) -> str:
    """Gera job_dir/output_name a partir do instrumental e das legendas. Devolve o codificador usado.

    audio_name: o instrumental do Demucs ou o instrumental oficial enviado (lido tal como está).
    """
    job_dir = Path(job_dir)
    if not has_filter("ass"):
        raise RuntimeError("O ffmpeg instalado não tem o libass (precisa dele para desenhar a letra). "
                           "Instala a versão completa:  winget install Gyan.FFmpeg")
    background = BACKGROUND if has_filter("gradients") else BACKGROUND_PLAIN
    tmp_name = output_name + ".part.mp4"
    graph = (
        f"[1:a]showwaves=s={W}x200:mode=cline:rate={FPS}:scale=sqrt:"
        f"colors=0xFFC93C@0.32,format=rgba[wave];"
        f"[0:v][wave]overlay=0:H-h-70:format=auto,"
        f"ass={ass_name},format=yuv420p[v]"
    )
    attempts = [True, False] if nvenc_available() else [False]
    for use_nvenc in attempts:
        cmd = [
            "ffmpeg", "-y", "-v", "error", "-nostats", "-progress", "pipe:1",
            "-f", "lavfi", "-i", background,
            "-i", audio_name,
            "-filter_complex", graph,
            "-map", "[v]", "-map", "1:a",
            *_video_codec_args(use_nvenc),
            "-c:a", "aac", "-b:a", "192k",
            "-t", f"{duration:.3f}",
            "-movflags", "+faststart",
            tmp_name,
        ]
        code = _run_ffmpeg(cmd, job_dir, duration, job_dir / "ffmpeg.log", on_progress)
        if code == 0 and (job_dir / tmp_name).exists():
            (job_dir / tmp_name).replace(job_dir / output_name)
            on_progress(1.0)
            return "h264_nvenc" if use_nvenc else "libx264"
    log = (job_dir / "ffmpeg.log").read_text(encoding="utf-8", errors="replace")[-1200:]
    raise RuntimeError("O ffmpeg não conseguiu criar o vídeo.\n" + log)
