"""Configuração central: pastas, modelos e vídeo.

Este módulo tem de ser importado antes do torch e do huggingface_hub, porque
define onde ficam guardados os modelos (dentro do projeto, na pasta "models").
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JOBS_DIR = ROOT / "jobs"
MODELS_DIR = ROOT / "models"
STATIC_DIR = ROOT / "static"

# Repositório de onde vêm as atualizações automáticas (releases do GitHub).
REPO = os.environ.get("KARAOKE_REPO", "Dani77777777/karaoke-maker")

# O ffmpeg instalado pelo winget fica nesta pasta; só entra no PATH em janelas
# abertas depois da instalação, por isso juntamo-la aqui (vale também para os
# processos filhos: Demucs, Whisper, render).
_WINGET_LINKS = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links"
if _WINGET_LINKS.is_dir() and str(_WINGET_LINKS) not in os.environ.get("PATH", ""):
    os.environ["PATH"] = str(_WINGET_LINKS) + os.pathsep + os.environ.get("PATH", "")

# Os modelos ficam dentro do projeto: apagar a pasta "models" liberta o espaço todo.
os.environ.setdefault("HF_HOME", str(MODELS_DIR / "huggingface"))
os.environ.setdefault("TORCH_HOME", str(MODELS_DIR / "torch"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

# Transcrição: o large-v3-turbo tem qualidade perto do large-v3 e cabe numa GPU de 4 GB.
WHISPER_MODEL = os.environ.get("KARAOKE_WHISPER_MODEL", "large-v3-turbo")
# "cuda", "cpu" ou vazio (escolhe sozinho).
WHISPER_DEVICE = os.environ.get("KARAOKE_WHISPER_DEVICE", "").strip().lower()

# Separação da voz: o htdemucs é o modelo de referência do Demucs v4.
DEMUCS_MODEL = os.environ.get("KARAOKE_DEMUCS_MODEL", "htdemucs")

VIDEO_WIDTH = 1920
VIDEO_HEIGHT = 1080
VIDEO_FPS = 30

HOST = "127.0.0.1"
PORT = int(os.environ.get("KARAOKE_PORT", "8765"))

# Extensões aceites no upload (o ffmpeg trata de todas; vídeos servem pelo áudio).
ALLOWED_EXTENSIONS = {
    ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma",
    ".aiff", ".aif", ".mp4", ".mkv", ".webm", ".mov", ".avi",
}

LANGUAGES = {
    "auto": "Automático",
    "pt": "Português",
    "en": "Inglês",
    "es": "Espanhol",
    "fr": "Francês",
    "it": "Italiano",
    "de": "Alemão",
}
