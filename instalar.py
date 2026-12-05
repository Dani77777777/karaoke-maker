"""Instalação do Karaoke Maker.

Corre com o Python do sistema (só biblioteca padrão); o instalar.bat trata de
arranjar o Python. Instala o que faltar: ffmpeg, o ambiente da app (.venv), o
PyTorch (versão GPU se houver placa NVIDIA, senão versão para o processador) e
as bibliotecas. No fim cria um atalho no ambiente de trabalho.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"
TORCH_VARIANT_FILE = ROOT / ".venv" / "karaoke-torch.txt"
INSTALLED_MARK = ROOT / ".venv" / "karaoke-ok"
WINGET_LINKS = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links"
TOTAL = 5


class Falhou(Exception):
    pass


def title(n: int, text: str) -> None:
    print(f"\n[{n}/{TOTAL}] {text}", flush=True)


def run(cmd: list[str]) -> int:
    return subprocess.run(cmd, cwd=str(ROOT)).returncode


def winget(package: str) -> bool:
    if not shutil.which("winget"):
        return False
    return run(["winget", "install", "-e", "--id", package, "--silent",
                "--accept-package-agreements", "--accept-source-agreements"]) == 0


def find_ffmpeg() -> bool:
    if WINGET_LINKS.is_dir() and str(WINGET_LINKS) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(WINGET_LINKS) + os.pathsep + os.environ.get("PATH", "")
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def has_nvidia() -> bool:
    try:
        return subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=30).returncode == 0
    except Exception:
        return False


def pip(*args: str) -> None:
    command = [str(VENV_PY), "-m", "pip", "install", "--disable-pip-version-check", *args]
    if run(command) == 0:
        return
    # Um download interrompido deixa um ficheiro estragado na cache do pip, e o pip
    # recusa-o ("hashes do not match"). Tentar de novo sem cache resolve.
    print("\n   Não correu bem; a tentar outra vez, descarregando de novo...", flush=True)
    if run(command + ["--no-cache-dir"]) != 0:
        raise Falhou("o pip não conseguiu instalar as bibliotecas (vê as mensagens acima; a ligação à internet está boa?)")


def create_shortcut() -> None:
    target = ROOT / "iniciar.bat"
    script = (
        "$d=[Environment]::GetFolderPath('Desktop');"
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Karaoke Maker.lnk'));"
        f"$s.TargetPath='{target}';$s.WorkingDirectory='{ROOT}';"
        "$s.IconLocation='imageres.dll,108';$s.Description='Karaoke Maker';$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=60)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:  # line_buffering: as mensagens saem pela ordem certa entre os outputs do pip
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:
            pass

    print("\n  Karaoke Maker - instalação")
    print("  Instala o que falta. Na primeira vez pode demorar 10 a 20 minutos.\n")
    if sys.version_info[:2] != (3, 12):
        raise Falhou(f"é preciso o Python 3.12 (este é o {sys.version.split()[0]}); abre o instalar.bat, que o instala")
    free_gb = shutil.disk_usage(ROOT).free / 1e9
    if free_gb < 12:
        print(f"  Atenção: só há {free_gb:.1f} GB livres. A instalação e os modelos precisam de cerca de 12 GB.")

    title(1, "ffmpeg (para ler músicas e criar os vídeos)")
    if find_ffmpeg():
        print("   Já está instalado.")
    else:
        print("   A instalar com o winget...")
        if not (winget("Gyan.FFmpeg") and find_ffmpeg()):
            raise Falhou("não consegui instalar o ffmpeg. Instala-o à mão (https://www.gyan.dev/ffmpeg/builds/) "
                         "ou corre numa janela:  winget install Gyan.FFmpeg")

    title(2, "Ambiente da app (.venv)")
    if VENV_PY.exists():
        print("   Já existe.")
    elif run([sys.executable, "-m", "venv", str(ROOT / ".venv")]) != 0:
        raise Falhou("não consegui criar o ambiente Python (.venv)")
    run([str(VENV_PY), "-m", "pip", "install", "--upgrade", "pip", "-q", "--disable-pip-version-check"])

    title(3, "PyTorch (o motor de IA)")
    variant = "cuda" if has_nvidia() else "cpu"
    if variant == "cuda":
        print("   Placa NVIDIA encontrada: versão com GPU (cerca de 3,5 GB, é a parte mais demorada).")
    else:
        print("   Sem placa NVIDIA: versão para o processador. Funciona, mas cada música demora mais.")
    pip("-r", f"requirements-torch-{variant}.txt")
    TORCH_VARIANT_FILE.write_text(variant + "\n", encoding="utf-8")

    title(4, "Bibliotecas (Demucs, Whisper, servidor)")
    pip("-r", "requirements.txt")

    title(5, "Atalho no ambiente de trabalho")
    if os.environ.get("KARAOKE_NO_SHORTCUT"):
        print("   Ignorado (KARAOKE_NO_SHORTCUT).")
    else:
        try:
            create_shortcut()
            print("   Criado: \"Karaoke Maker\".")
        except Exception:
            print("   Não foi possível criar o atalho (usa o iniciar.bat).")

    # Marca de instalação completa: o iniciar.bat só arranca a app se ela existir
    # (uma instalação interrompida deixa a .venv a meio e tem de recomeçar).
    INSTALLED_MARK.write_text("ok\n", encoding="utf-8")
    print("\n  Instalação concluída!")
    print("  Os modelos de IA (~3 GB) descarregam-se sozinhos na primeira música.\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Falhou as exc:
        print(f"\n  A instalação falhou: {exc}\n")
        sys.exit(1)
