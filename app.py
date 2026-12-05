"""Karaoke Maker — servidor web local.

Arranque:  python app.py      (ou dois cliques em iniciar.bat)
Abre o browser em http://127.0.0.1:8765

Cada música é processada num processo à parte (python -m karaoke process ...),
uma de cada vez: a GPU só aguenta uma. Se o processo falhar, o servidor continua.
"""

from __future__ import annotations

import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from karaoke import __version__, config, store
from karaoke.lyrics import apply_edits
from karaoke.store import read_json, write_json


# ------------------------------------------------------------------- fila

class Worker:
    """Fila única de trabalhos, processados por ordem de chegada."""

    def __init__(self) -> None:
        self.queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self.pending: list[str] = []
        self.current: str | None = None
        self.lock = threading.Lock()
        threading.Thread(target=self._loop, name="karaoke-worker", daemon=True).start()

    def submit(self, job_id: str, mode: str = "process") -> None:
        with self.lock:
            if job_id in self.pending or job_id == self.current:
                return
            self.pending.append(job_id)
        self.queue.put((job_id, mode))

    def busy(self, job_id: str) -> bool:
        with self.lock:
            return job_id == self.current or job_id in self.pending

    def position(self, job_id: str) -> int:
        """Quantas músicas estão à frente desta (0 = é a próxima)."""
        with self.lock:
            if job_id == self.current or job_id not in self.pending:
                return 0
            return self.pending.index(job_id) + (1 if self.current else 0)

    def _loop(self) -> None:
        while True:
            job_id, mode = self.queue.get()
            with self.lock:
                if job_id in self.pending:
                    self.pending.remove(job_id)
                self.current = job_id
            try:
                self._run(job_id, mode)
            except Exception as exc:  # nunca deixar a fila morrer
                print(f"[fila] erro inesperado em {job_id}: {exc}", file=sys.stderr)
            finally:
                with self.lock:
                    self.current = None

    def _run(self, job_id: str, mode: str, extra_env: dict | None = None) -> None:
        try:
            folder = store.job_dir(job_id)
        except ValueError:
            return
        if not folder.exists():
            return
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", **(extra_env or {})}
        with open(folder / "log.txt", "a", encoding="utf-8") as log:
            log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} · {mode} {extra_env or ''} ===\n")
            log.flush()
            code = subprocess.run(
                [sys.executable, "-m", "karaoke", mode, str(folder)],
                cwd=str(config.ROOT), stdout=log, stderr=subprocess.STDOUT, env=env,
            ).returncode
        if code == 0 or not folder.exists():
            return
        status = read_json(folder / "status.json", {}) or {}
        if status.get("state") == "error":
            return  # o próprio processo registou o erro
        # O processo morreu sem explicar (p. ex. uma falha do CUDA dentro do Whisper):
        # volta a tentar com a transcrição no processador. As etapas feitas não se repetem.
        if mode == "process" and status.get("step") == "transcribe" and not extra_env:
            self._run(job_id, mode, {"KARAOKE_WHISPER_DEVICE": "cpu"})
            return
        store.Status(folder).update(
            state="error", message=None,
            error=f"O processamento parou inesperadamente (código {code}). Detalhes em jobs/{job_id}/log.txt",
        )


worker = Worker()
app = FastAPI(title="Karaoke Maker", docs_url=None, redoc_url=None)


# ------------------------------------------------------------------ ajudas

def _folder(job_id: str) -> Path:
    try:
        folder = store.job_dir(job_id)
    except ValueError:
        raise HTTPException(404, "Música não encontrada.")
    if not folder.exists():
        raise HTTPException(404, "Música não encontrada.")
    return folder


def _decorate(summary: dict) -> dict:
    if summary["state"] == "queued":
        summary["queue_position"] = worker.position(summary["id"])
    return summary


def _summary(job_id: str) -> dict:
    summary = store.job_summary(_folder(job_id))
    if not summary:
        raise HTTPException(404, "Música não encontrada.")
    return _decorate(summary)


def _video_path(job_id: str) -> tuple[Path, dict]:
    folder = _folder(job_id)
    status = read_json(folder / "status.json", {}) or {}
    name = status.get("video")
    if not name or not (folder / name).exists():
        raise HTTPException(404, "O vídeo ainda não está pronto.")
    return folder / name, status


# --------------------------------------------------------------------- API

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(config.STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/config")
def get_config():
    return {
        "version": __version__,
        "repo": config.REPO,
        "languages": config.LANGUAGES,
        "extensions": sorted(config.ALLOWED_EXTENSIONS),
        "whisper_model": config.WHISPER_MODEL,
    }


@app.get("/api/jobs")
def get_jobs():
    return [_decorate(job) for job in store.list_jobs()]


def _check_extension(name: str, what: str) -> None:
    ext = Path(name).suffix.lower()
    if ext not in config.ALLOWED_EXTENSIONS:
        raise HTTPException(400, f"{what}: formato não suportado ({ext or 'sem extensão'}). "
                                 "Usa MP3, WAV, FLAC, M4A, OGG ou um vídeo.")


def _save_upload(upload: UploadFile, path: Path, what: str) -> None:
    with open(path, "wb") as out:
        shutil.copyfileobj(upload.file, out, 1024 * 1024)
    if path.stat().st_size == 0:
        raise HTTPException(400, f"{what}: o ficheiro está vazio.")


@app.post("/api/jobs")
def create_job(
    file: UploadFile = File(...),
    language: str = Form("auto"),
    instrumental: UploadFile | None = File(None),
):
    """Música com voz (obrigatória) e, opcionalmente, o instrumental oficial da mesma música."""
    name = Path(file.filename or "musica").name
    _check_extension(name, "Música")
    official_name = Path(instrumental.filename or "instrumental").name if instrumental else None
    if official_name:
        _check_extension(official_name, "Instrumental")
    if language not in config.LANGUAGES:
        language = "auto"
    job_id, folder, input_path, official_path = store.create_job(name, language, official_name)
    try:
        _save_upload(file, input_path, "Música")
        if instrumental and official_path:
            _save_upload(instrumental, official_path, "Instrumental")
    except BaseException:
        store.delete_job(job_id)
        raise
    worker.submit(job_id, "process")
    return _summary(job_id)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return _summary(job_id)


@app.get("/api/jobs/{job_id}/lyrics")
def get_lyrics(job_id: str):
    data = read_json(_folder(job_id) / "lyrics.json")
    if not data:
        raise HTTPException(404, "A letra ainda não está pronta.")
    return {
        "language": data.get("language"),
        "edited": bool(data.get("edited")),
        "lines": [{"start": l["start"], "end": l["end"], "text": l["text"]} for l in data["lines"]],
    }


class LyricsEdit(BaseModel):
    lines: list[str]


@app.put("/api/jobs/{job_id}/lyrics")
def save_lyrics(job_id: str, body: LyricsEdit):
    folder = _folder(job_id)
    if worker.busy(job_id):
        raise HTTPException(409, "Esta música ainda está a ser processada.")
    data = read_json(folder / "lyrics.json")
    if not data:
        raise HTTPException(404, "A letra ainda não está pronta.")
    try:
        lines = apply_edits(data["lines"], body.lines)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    original = folder / "lyrics.original.json"
    if not original.exists():  # guarda a transcrição original na primeira correção
        write_json(original, data)
    write_json(folder / "lyrics.json", {**data, "lines": lines, "edited": True})
    store.Status(folder).update(state="queued", progress=0.0, step=None, step_label=None,
                                message=None, error=None)
    worker.submit(job_id, "render")
    return _summary(job_id)


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str):
    folder = _folder(job_id)
    if worker.busy(job_id):
        raise HTTPException(409, "Esta música já está na fila.")
    store.Status(folder).update(state="queued", progress=0.0, message=None, error=None)
    worker.submit(job_id, "process")
    return _summary(job_id)


@app.get("/api/jobs/{job_id}/video")
def get_video(job_id: str):
    path, _ = _video_path(job_id)
    return FileResponse(path, media_type="video/mp4")


@app.get("/api/jobs/{job_id}/download")
def download_video(job_id: str):
    path, status = _video_path(job_id)
    title = status.get("title") or "karaoke"
    safe = "".join(c for c in title if c not in '<>:"/\\|?*').strip() or "karaoke"
    return FileResponse(path, media_type="video/mp4", filename=f"{safe} (karaoke).mp4")


@app.delete("/api/jobs/{job_id}", status_code=204)
def delete_job(job_id: str):
    _folder(job_id)
    if worker.busy(job_id):
        raise HTTPException(409, "Não dá para apagar enquanto a música está a ser processada.")
    print(f"[{time.strftime('%H:%M:%S')}] apagada a pedido da página: {job_id}", flush=True)
    store.delete_job(job_id)
    return Response(status_code=204)


app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


# ----------------------------------------------------------------- arranque

def _recover_jobs() -> None:
    """Volta a pôr na fila o que ficou a meio da última vez que o servidor esteve aberto."""
    for job in reversed(store.list_jobs()):  # mais antigas primeiro
        if job["state"] in ("queued", "running"):
            store.Status(store.job_dir(job["id"])).update(state="queued", message=None)
            worker.submit(job["id"], "process")


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    url = f"http://{config.HOST}:{config.PORT}"
    if _port_in_use(config.HOST, config.PORT):
        print(f"O Karaoke Maker já está aberto. A abrir {url}")
        webbrowser.open(url)
        return
    config.JOBS_DIR.mkdir(parents=True, exist_ok=True)
    _recover_jobs()
    print(f"\n  Karaoke Maker {__version__}")
    print(f"  Aberto em {url}")
    print("  Fecha esta janela (ou Ctrl+C) para desligar.\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.2, webbrowser.open, args=(url,)).start()

    import uvicorn

    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning")


if __name__ == "__main__":
    main()
