"""Pastas de trabalho (uma por música) e o estado de cada uma.

Cada música tem uma pasta em jobs/<id>/ com:
  job.json            dados fixos (ficheiro original, língua pedida, data)
  status.json         estado e progresso, escrito pelo processo que trabalha
  audio.wav           áudio descodificado
  vocals.wav          voz isolada
  instrumental.wav    base sem voz (é o som do vídeo)
  transcription.json  resultado em bruto do Whisper
  lyrics.json         linhas e palavras com tempos (é o que se edita)
  lyrics.ass          legendas de karaoke
  karaoke-vN.mp4      o vídeo final (o número sobe a cada nova geração)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
import unicodedata
from pathlib import Path

from . import config

# Etapas: (texto para o utilizador, início e fim no progresso total).
STEPS = {
    "prepare": ("A preparar o áudio", 0.00, 0.03),
    "separate": ("A separar a voz do instrumental", 0.03, 0.42),
    "transcribe": ("A ouvir e transcrever a letra", 0.42, 0.64),
    "align": ("A acertar os tempos da letra", 0.64, 0.80),
    "render": ("A criar o vídeo de karaoke", 0.80, 1.00),
}

JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,120}$")


# --------------------------------------------------------------------------- JSON

def read_json(path: Path, default=None):
    """Lê JSON tolerando a escrita em curso noutro processo (Windows bloqueia ficheiros abertos)."""
    for _ in range(20):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except (json.JSONDecodeError, PermissionError, OSError):
            time.sleep(0.03)
    return default


def write_json(path: Path, data) -> None:
    """Escreve JSON de forma atómica (ficheiro temporário + troca)."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            # Outro processo tem o ficheiro aberto para leitura neste instante.
            time.sleep(0.025 * (attempt + 1))
    os.replace(tmp, path)


# ------------------------------------------------------------------------- estado

class Status:
    """Estado de um trabalho, escrito em status.json para o servidor ler."""

    def __init__(self, job_dir: Path, mode: str = "full"):
        self.path = Path(job_dir) / "status.json"
        self.data = read_json(self.path, {}) or {}
        self.mode = mode  # "full" = processo completo; "render" = só voltar a gerar o vídeo
        self._last_write = 0.0

    def update(self, **values) -> None:
        self.data.update(values)
        self.data["updated"] = time.time()
        write_json(self.path, self.data)
        self._last_write = time.monotonic()

    def step(self, name: str, fraction: float = 0.0, message: str | None = None) -> None:
        label, start, end = STEPS[name]
        if self.mode == "render":
            start, end = 0.0, 1.0
        fraction = max(0.0, min(1.0, fraction))
        same_step = self.data.get("step") == name and self.data.get("message") == message
        # Limita as escritas a ~4 por segundo dentro da mesma etapa.
        if same_step and fraction < 1.0 and time.monotonic() - self._last_write < 0.25:
            return
        self.update(
            state="running",
            step=name,
            step_label=label,
            step_progress=round(fraction, 4),
            progress=round(start + (end - start) * fraction, 4),
            message=message,
            error=None,
        )


# -------------------------------------------------------------------------- pastas

def _slug(text: str, limit: int = 40) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return text[:limit].strip("-") or "musica"


# Código do vídeo que o yt-dlp acrescenta ao nome: "Música [6HzwDMaH7II].mp3".
YOUTUBE_ID = re.compile(r"\s*[\[(][A-Za-z0-9_-]{11}[\])]\s*$")


def clean_title(text: str) -> str:
    return re.sub(r"\s+", " ", YOUTUBE_ID.sub("", text or "")).strip()


def pretty_title(filename: str) -> str:
    """'01_minha-musica_final.mp3' -> 'Minha Musica Final'."""
    stem = clean_title(Path(filename).stem)
    stem = re.sub(r"^\d{1,3}[\s._-]+", "", stem)  # número de faixa
    stem = re.sub(r"[_]+", " ", stem)
    stem = re.sub(r"\s*-\s*", " - ", stem) if " - " in stem else stem.replace("-", " ")
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem[:1].upper() + stem[1:] if stem else "Música"


def artist_and_title(filename: str) -> tuple[str | None, str]:
    """'Artista - Título.mp3' -> ('Artista', 'Título'); sem ' - ' -> (None, título)."""
    name = pretty_title(filename)
    if " - " in name:
        artist, title = (part.strip() for part in name.split(" - ", 1))
        if artist and title:
            return artist, title[:1].upper() + title[1:]
    return None, name


def job_dir(job_id: str) -> Path:
    if not JOB_ID_RE.match(job_id or ""):
        raise ValueError("Identificador inválido.")
    path = (config.JOBS_DIR / job_id).resolve()
    if path.parent != config.JOBS_DIR.resolve():
        raise ValueError("Identificador inválido.")
    return path


def create_job(filename: str, language: str | None,
               instrumental_filename: str | None = None) -> tuple[str, Path, Path, Path | None]:
    """Cria a pasta do trabalho.

    Devolve (id, pasta, onde guardar a música, onde guardar o instrumental oficial ou None).
    Com instrumental, a letra sai da música com voz e o som do vídeo é o instrumental.
    """
    config.JOBS_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(filename).suffix.lower() or ".bin"
    base = f"{time.strftime('%Y%m%d-%H%M%S')}-{_slug(Path(filename).stem)}"
    job_id, n = base, 1
    while (config.JOBS_DIR / job_id).exists():
        n += 1
        job_id = f"{base}-{n}"
    folder = config.JOBS_DIR / job_id
    folder.mkdir()
    input_path = folder / f"input{ext}"
    instrumental_path = None
    if instrumental_filename:
        instrumental_path = folder / f"instrumental-oficial{Path(instrumental_filename).suffix.lower() or '.bin'}"
    lang = language if language and language != "auto" else None
    write_json(folder / "job.json", {
        "id": job_id,
        "filename": Path(filename).name,
        "input": input_path.name,
        "instrumental": instrumental_path.name if instrumental_path else None,
        "instrumental_filename": Path(instrumental_filename).name if instrumental_filename else None,
        "language": lang,
        "created": time.time(),
    })
    write_json(folder / "status.json", {
        "state": "queued",
        "progress": 0.0,
        "title": artist_and_title(filename)[1],
        "updated": time.time(),
    })
    return job_id, folder, input_path, instrumental_path


def job_summary(folder: Path) -> dict | None:
    job = read_json(folder / "job.json")
    if not job:
        return None
    status = read_json(folder / "status.json", {}) or {}
    return {
        "id": job["id"],
        "filename": job.get("filename"),
        "instrumental_filename": job.get("instrumental_filename"),
        "sync_offset": status.get("sync_offset"),
        "sync_warning": status.get("sync_warning"),
        "language_requested": job.get("language"),
        "created": job.get("created"),
        "state": status.get("state", "queued"),
        "step": status.get("step"),
        "step_label": status.get("step_label"),
        "progress": status.get("progress", 0.0),
        "message": status.get("message"),
        "error": status.get("error"),
        "title": status.get("title") or pretty_title(job.get("filename", "")),
        "artist": status.get("artist"),
        "duration": status.get("duration"),
        "language": status.get("language"),
        "video": status.get("video"),
        "video_version": status.get("video_version", 0),
        "line_count": status.get("line_count"),
        "edited": status.get("edited", False),
        "updated": status.get("updated"),
    }


def list_jobs() -> list[dict]:
    if not config.JOBS_DIR.exists():
        return []
    jobs = [job_summary(d) for d in config.JOBS_DIR.iterdir() if d.is_dir()]
    jobs = [j for j in jobs if j]
    jobs.sort(key=lambda j: j.get("created") or 0, reverse=True)
    return jobs


def delete_job(job_id: str) -> None:
    folder = job_dir(job_id)

    def _retry(func, path, _exc):
        time.sleep(0.2)
        try:
            os.chmod(path, 0o666)
            func(path)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(folder, onexc=_retry)
    else:
        shutil.rmtree(folder, onerror=_retry)
