"""Liga as etapas: áudio -> separação -> transcrição -> linhas -> legendas -> vídeo.

Cada etapa guarda o resultado na pasta do trabalho; se algo falhar a meio,
voltar a correr retoma do ponto onde ficou (não repete a separação, etc.).
"""

from __future__ import annotations

import time
import traceback
from pathlib import Path

import soundfile as sf

from . import audio, lyrics
from .store import Status, artist_and_title, clean_title, read_json, write_json
from .subtitles import write_ass


def _analyse(job_dir: Path, job: dict, status: Status) -> None:
    status.step("prepare", 0.0)
    source = job_dir / job["input"]
    info = audio.probe(source)
    wav = job_dir / "audio.wav"
    if not wav.exists():
        audio.decode(source, wav)
    duration = sf.info(str(wav)).duration

    # Instrumental oficial (opcional): é o som do vídeo; a letra continua a vir da música com voz.
    official = job_dir / job["instrumental"] if job.get("instrumental") else None
    video_duration = duration
    if official:
        official_info = audio.probe(official)
        video_duration = official_info["duration"] or len(audio.load_mono(official, 8000)) / 8000

    # Sem etiquetas no ficheiro, o nome "Artista - Título" serve de etiqueta.
    file_artist, file_title = artist_and_title(job.get("filename", ""))
    status.update(
        title=clean_title(info["title"] or "") or file_title,
        artist=info["artist"] or (None if info["title"] else file_artist),
        duration=round(video_duration, 2),
        backing=official.name if official else "instrumental.wav",
    )
    status.step("prepare", 1.0)

    vocals, instrumental = job_dir / "vocals.wav", job_dir / "instrumental.wav"
    if not (vocals.exists() and instrumental.exists()):
        from . import separate  # importa o torch só quando é preciso

        message = None if separate.model_is_cached() else "A descarregar o modelo de separação (só na primeira vez)"
        status.step("separate", 0.0, message)
        device = separate.separate(wav, vocals, instrumental,
                                   on_progress=lambda f: status.step("separate", f))
        status.update(separation_device=device)

    offset = 0.0
    if official:
        sync = read_json(job_dir / "sync.json")
        if not sync:
            from . import align

            status.step("separate", 1.0, "A alinhar o instrumental com a música")
            # Compara o instrumental que o Demucs tirou da música com o oficial: são quase iguais.
            sync = align.find_offset(instrumental, official)
            sync["reliable"] = align.is_reliable(sync)
            write_json(job_dir / "sync.json", sync)
        offset = sync["offset"]
        status.update(
            sync_offset=offset,
            sync_warning=None if sync["reliable"] else (
                "O instrumental não parece ser da mesma versão da música: "
                "confirma no vídeo se a letra acompanha o som."
            ),
        )

    transcription_path = job_dir / "transcription.json"
    result = read_json(transcription_path)
    if not result:
        from . import transcribe

        message = (None if transcribe.model_is_cached()
                   else "A descarregar o modelo de transcrição (~1,6 GB, só na primeira vez)")
        status.step("transcribe", 0.0, message)
        result = transcribe.transcribe(vocals, duration, job.get("language"),
                                       on_progress=lambda f: status.step("transcribe", f))
        write_json(job_dir / "whisper.json", result)  # tempos originais do Whisper, para comparação
        write_json(transcription_path, result)

    if "alignment" not in result:
        from . import wordalign

        message = (None if wordalign.model_is_cached()
                   else "A descarregar o modelo de alinhamento (~1,2 GB, só na primeira vez)")
        status.step("align", 0.0, message)
        try:
            result["alignment"] = wordalign.align(vocals, result["segments"],
                                                  on_progress=lambda f: status.step("align", f))
        except Exception as exc:  # sem alinhamento ficam os tempos do Whisper; o vídeo sai na mesma
            print(f"[alinhamento] falhou, ficam os tempos do Whisper: {exc}")
            result["alignment"] = {"error": str(exc)}
        write_json(transcription_path, result)
    status.update(language=result.get("language"), transcription_device=result.get("device"))

    lyrics_path = job_dir / "lyrics.json"
    if not lyrics_path.exists():
        lines = lyrics.build_lines(result.get("segments", []))
        if official:
            if not lines:
                raise RuntimeError(
                    "Não encontrei letra na música com voz. Confirma que não trocaste os ficheiros "
                    "(a música com voz no primeiro lugar, o instrumental no segundo)."
                )
            from .align import shift_lines

            lines = shift_lines(lines, offset, video_duration)
        write_json(lyrics_path, {"language": result.get("language"), "edited": False,
                                 "offset": offset, "lines": lines})


def _make_video(job_dir: Path, status: Status) -> None:
    from . import render

    status.step("render", 0.0)
    data = read_json(job_dir / "lyrics.json") or {"lines": []}
    meta = status.data
    duration = meta.get("duration") or sf.info(str(job_dir / "audio.wav")).duration
    write_ass(job_dir / "lyrics.ass", data["lines"], meta.get("title") or "Karaoke", meta.get("artist"), duration)

    version = int(meta.get("video_version") or 0) + 1
    name = f"karaoke-v{version}.mp4"
    encoder = render.render(job_dir, "lyrics.ass", name, duration,
                            audio_name=meta.get("backing") or "instrumental.wav",
                            on_progress=lambda f: status.step("render", f))
    status.update(video=name, video_version=version, encoder=encoder,
                  line_count=len(data["lines"]), edited=bool(data.get("edited")))

    # Apaga as versões antigas (se o browser ainda tiver uma aberta, fica para a próxima).
    for old in job_dir.glob("karaoke-v*.mp4"):
        if old.name != name:
            try:
                old.unlink()
            except OSError:
                pass


def process(job_dir: Path, mode: str = "full") -> int:
    """mode="full": tudo; mode="render": só legendas + vídeo (depois de corrigir a letra)."""
    job_dir = Path(job_dir).resolve()
    status = Status(job_dir, mode="render" if mode == "render" else "full")
    job = read_json(job_dir / "job.json")
    if not job:
        print(f"Pasta de trabalho inválida: {job_dir}")
        return 2
    started = time.time()
    try:
        status.update(state="running", started=started, error=None)
        if mode != "render":
            _analyse(job_dir, job, status)
        _make_video(job_dir, status)
        status.update(state="done", step=None, step_label=None, progress=1.0, message=None,
                      error=None, finished=time.time(), elapsed=round(time.time() - started, 1))
        return 0
    except Exception as exc:
        traceback.print_exc()
        status.update(state="error", message=None, error=str(exc).strip() or exc.__class__.__name__)
        return 1
