"""Atualização automática a partir das releases do GitHub.

Corre ao abrir a app (iniciar.bat), antes do servidor:

    python -m karaoke.updater            vê se há versão nova e, se houver, atualiza
    python -m karaoke.updater --check    só diz se há versão nova
    python -m karaoke.updater --zip X    aplica um ZIP local (testes)

Regras:
- nunca toca em .venv, jobs (músicas e vídeos) nem models (modelos descarregados);
- numa cópia de desenvolvimento (pasta com .git) não faz nada;
- sem internet ou com o GitHub em baixo, não faz nada e a app arranca na mesma;
- só reinstala dependências se os ficheiros de requisitos mudarem.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

from . import __version__, config

ROOT = config.ROOT
API = f"https://api.github.com/repos/{config.REPO}/releases/latest"
USER_AGENT = f"karaoke-maker-updater/{__version__}"
# Pastas de cada pessoa: nunca se mexe nelas.
KEEP = {".venv", "jobs", "models", ".git", "dist", ".update"}
# Pastas que pertencem à app: ficheiros que deixem de existir na versão nova são apagados.
MANAGED_DIRS = ("karaoke", "static")
TORCH_VARIANT_FILE = ROOT / ".venv" / "karaoke-torch.txt"


def parse_version(text: str) -> tuple[int, ...]:
    numbers = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in numbers[:3]) or (0,)


def is_dev_checkout() -> bool:
    return (ROOT / ".git").exists()


def latest_release(timeout: float = 6.0) -> dict | None:
    """Última release publicada, ou None (sem internet, sem releases, GitHub em baixo)."""
    request = urllib.request.Request(API, headers={"User-Agent": USER_AGENT,
                                                   "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    assets = [a for a in data.get("assets", []) if a.get("name", "").lower().endswith(".zip")]
    asset = next((a for a in assets if a["name"].lower().startswith("karaoke-maker")), None)
    return {
        "tag": data.get("tag_name", ""),
        "version": parse_version(data.get("tag_name", "")),
        "zip_url": asset["browser_download_url"] if asset else data.get("zipball_url"),
        "notes": (data.get("body") or "").strip(),
    }


def _download(url: str, dest: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response, open(dest, "wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        done, last = 0, -1
        while chunk := response.read(256 * 1024):
            out.write(chunk)
            done += len(chunk)
            if total:
                pct = done * 100 // total
                if pct // 10 != last // 10:
                    print(f"  a descarregar... {pct}%", flush=True)
                    last = pct


def _sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _extract(zip_path: Path, dest: Path) -> Path:
    """Extrai com segurança e devolve a pasta que contém o app.py."""
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.namelist():
            target = (dest / member).resolve()
            if not str(target).startswith(str(dest.resolve())):
                raise RuntimeError(f"Caminho inválido no ZIP: {member}")
        zf.extractall(dest)
    candidates = [p.parent for p in dest.rglob("app.py") if (p.parent / "karaoke" / "__init__.py").exists()]
    if not candidates:
        raise RuntimeError("O ZIP não tem o Karaoke Maker (falta app.py).")
    return min(candidates, key=lambda p: len(p.parts))


def _pip(*args: str) -> None:
    python = ROOT / ".venv" / "Scripts" / "python.exe"
    if not python.exists():
        python = Path(sys.executable)
    command = [str(python), "-m", "pip", "install", "--disable-pip-version-check", *args]
    if subprocess.run(command, cwd=str(ROOT)).returncode != 0:
        # Download estragado na cache do pip: tentar de novo sem cache.
        subprocess.run(command + ["--no-cache-dir"], cwd=str(ROOT), check=True)


def apply_zip(zip_path: Path) -> str:
    """Instala a versão contida no ZIP por cima desta. Devolve a versão nova."""
    work = ROOT / ".update"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    try:
        new_root = _extract(zip_path, work / "novo")
        new_version = re.search(r'__version__\s*=\s*"([^"]+)"',
                                (new_root / "karaoke" / "__init__.py").read_text(encoding="utf-8"))
        new_version = new_version.group(1) if new_version else "?"

        variant = TORCH_VARIANT_FILE.read_text(encoding="utf-8").strip() if TORCH_VARIANT_FILE.exists() else ""
        torch_req = f"requirements-torch-{variant}.txt" if variant else None
        before = {name: _sha(ROOT / name) for name in ("requirements.txt", torch_req) if name}

        # Copia tudo o que vem na versão nova (exceto as pastas de cada pessoa).
        new_files = set()
        for src in new_root.rglob("*"):
            rel = src.relative_to(new_root)
            if rel.parts[0] in KEEP or "__pycache__" in rel.parts or src.is_dir():
                continue
            new_files.add(rel)
            dst = ROOT / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

        # Apaga ficheiros da app que deixaram de existir (para não ficarem módulos antigos).
        for folder in MANAGED_DIRS:
            for old in (ROOT / folder).rglob("*"):
                rel = old.relative_to(ROOT)
                if old.is_file() and "__pycache__" not in rel.parts and rel not in new_files:
                    old.unlink(missing_ok=True)

        # Dependências: só se os requisitos mudaram.
        if torch_req and before.get(torch_req) != _sha(ROOT / torch_req):
            print("  O PyTorch mudou de versão: a reinstalar (pode demorar)...", flush=True)
            _pip("-r", torch_req)
        if before.get("requirements.txt") != _sha(ROOT / "requirements.txt"):
            print("  As dependências mudaram: a atualizar...", flush=True)
            _pip("-r", "requirements.txt")
        return new_version
    finally:
        shutil.rmtree(work, ignore_errors=True)


def update(release: dict) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        zip_path = Path(tmp) / "karaoke-maker.zip"
        _download(release["zip_url"], zip_path)
        return apply_zip(zip_path)


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    # Nunca por cima de uma cópia de desenvolvimento (apagaria trabalho por publicar).
    if is_dev_checkout() and "--force" not in argv:
        print(f"Karaoke Maker {__version__} (cópia de desenvolvimento: sem atualização automática)")
        return 0

    if len(argv) >= 2 and argv[0] == "--zip":
        print(f"Instalado: versão {apply_zip(Path(argv[1]))}")
        return 0

    release = latest_release()
    if not release or not release["zip_url"]:
        print(f"Karaoke Maker {__version__} (não foi possível ver se há atualizações)")
        return 0
    if release["version"] <= parse_version(__version__):
        print(f"Karaoke Maker {__version__} (atualizado)")
        return 0
    if "--check" in argv:
        print(f"Há uma versão nova: {release['tag']} (tens a {__version__})")
        return 0

    print(f"\n  Nova versão do Karaoke Maker: {release['tag']} (tens a {__version__}). A atualizar...", flush=True)
    started = time.time()
    try:
        new_version = update(release)
    except Exception as exc:  # nunca impedir a app de abrir
        print(f"  Não foi possível atualizar agora ({exc}). Continua com a versão {__version__}.")
        return 0
    print(f"  Atualizado para a versão {new_version} em {time.time() - started:.0f}s.\n", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
