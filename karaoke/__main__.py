"""Linha de comandos.

  python -m karaoke musica.mp3 [--lang pt]   cria um trabalho e faz o vídeo
  python -m karaoke process jobs/<id>        processa uma pasta (usado pelo servidor)
  python -m karaoke render jobs/<id>         só volta a gerar o vídeo (depois de corrigir a letra)
"""

from __future__ import annotations

import argparse
import shutil
import sys
import threading
import time
from pathlib import Path

from . import config
from .pipeline import process
from .store import create_job, read_json


def _watch(job_dir: Path, stop: threading.Event) -> None:
    """Mostra o progresso na consola enquanto o trabalho corre."""
    last = None
    while not stop.is_set():
        st = read_json(job_dir / "status.json", {}) or {}
        line = f"{st.get('step_label') or st.get('state')} {round((st.get('progress') or 0) * 100)}%"
        if st.get("message"):
            line += f" — {st['message']}"
        if line != last:
            print(line, flush=True)
            last = line
        stop.wait(1.0)


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if len(argv) == 2 and argv[0] in ("process", "render"):
        return process(Path(argv[1]), mode=argv[0])

    parser = argparse.ArgumentParser(prog="python -m karaoke",
                                     description="Transforma uma música num vídeo de karaoke.")
    parser.add_argument("ficheiro", help="música (mp3, wav, flac, m4a, ...)")
    parser.add_argument("--lang", default="auto", choices=sorted(config.LANGUAGES),
                        help="língua da letra (por omissão: automático)")
    parser.add_argument("--instrumental", metavar="FICHEIRO",
                        help="instrumental oficial (sem voz): fica como som do vídeo; "
                             "a letra sai da música com voz")
    args = parser.parse_args(argv)

    source = Path(args.ficheiro)
    if not source.is_file():
        parser.error(f"ficheiro não encontrado: {source}")
    official = Path(args.instrumental) if args.instrumental else None
    if official and not official.is_file():
        parser.error(f"instrumental não encontrado: {official}")
    job_id, job_dir, input_path, official_path = create_job(
        source.name, args.lang, official.name if official else None)
    shutil.copyfile(source, input_path)
    if official and official_path:
        shutil.copyfile(official, official_path)
    print(f"Trabalho {job_id}")

    stop = threading.Event()
    watcher = threading.Thread(target=_watch, args=(job_dir, stop), daemon=True)
    watcher.start()
    started = time.time()
    code = process(job_dir)
    stop.set()
    watcher.join()

    status = read_json(job_dir / "status.json", {}) or {}
    if code == 0:
        print(f"Pronto em {time.time() - started:.0f}s: {job_dir / status['video']}")
    else:
        print(f"Erro: {status.get('error')}")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
