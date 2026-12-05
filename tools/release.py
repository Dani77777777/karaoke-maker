"""Publica uma versão nova no GitHub. É daqui que vem a atualização automática de toda a gente.

Uso (na pasta do projeto, com tudo já em commit):

    1. muda __version__ em karaoke/__init__.py (p. ex. "1.1.0") e faz commit
    2. .venv\\Scripts\\python tools\\release.py "O que mudou nesta versão"

O script confirma que está tudo em commit, cria a tag vX.Y.Z, gera
dist/karaoke-maker-vX.Y.Z.zip (git archive, sem os ficheiros de desenvolvimento),
envia a tag e cria a release com o gh. Na próxima vez que alguém abrir a app,
ela atualiza-se sozinha.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def sh(*cmd: str, capture: bool = False) -> str:
    result = subprocess.run(cmd, cwd=str(ROOT), capture_output=capture, text=True, encoding="utf-8")
    if result.returncode != 0:
        sys.exit(f"Falhou: {' '.join(cmd)}\n{(result.stderr or '') if capture else ''}")
    return (result.stdout or "").strip() if capture else ""


def main() -> None:
    notes = sys.argv[1] if len(sys.argv) > 1 else ""
    version = re.search(r'__version__\s*=\s*"([^"]+)"',
                        (ROOT / "karaoke" / "__init__.py").read_text(encoding="utf-8")).group(1)
    tag = f"v{version}"
    if sh("git", "status", "--porcelain", capture=True):
        sys.exit("Há alterações por fazer commit. Faz commit primeiro.")
    if sh("git", "tag", "--list", tag, capture=True):
        sys.exit(f"A tag {tag} já existe: sobe a versão em karaoke/__init__.py.")

    zip_path = ROOT / "dist" / f"karaoke-maker-{tag}.zip"
    zip_path.parent.mkdir(exist_ok=True)
    sh("git", "tag", "-a", tag, "-m", f"Karaoke Maker {version}")
    sh("git", "archive", "--format=zip", "--prefix=karaoke-maker/", "-o", str(zip_path), tag)
    sh("git", "push", "origin", "HEAD", tag)
    sh("gh", "release", "create", tag, str(zip_path), "--title", f"Karaoke Maker {version}",
       "--notes", notes or f"Karaoke Maker {version}")
    print(f"Publicada a {tag}: {zip_path.name}")


if __name__ == "__main__":
    main()
