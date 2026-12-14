"""Build a standalone j4pro executable with PyInstaller and pack it for release.

Usage (from the repo root, inside an environment with the app, its extras and pyinstaller):

    python scripts/build_binary.py            # → dist/j4pro-<os>-<arch>.tar.gz (.zip on Windows)

The app is built as a folder (`--onedir`): it starts much faster than a one-file build,
which would unpack itself to a temp folder on every run.
"""

from __future__ import annotations

import hashlib
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"

# packages that import parts of themselves lazily, so static analysis misses them
SUBMODULES = [
    "j4pro_code", "textual", "rich", "pygments", "deepagents", "langchain", "langchain_core",
    "langchain_openai", "langchain_anthropic", "langchain_google_genai", "langchain_deepseek",
    "langchain_aws", "langchain_ollama", "langchain_groq", "langchain_mistralai", "langchain_xai",
    "langchain_openrouter", "langchain_fireworks", "langchain_together", "langchain_mcp_adapters",
    "langgraph", "tiktoken_ext", "ddgs",
]
DATA = ["j4pro_code", "textual", "certifi"]


def target() -> str:
    system = "windows" if sys.platform == "win32" else "macos" if sys.platform == "darwin" else "linux"
    machine = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(machine, machine)
    return f"{system}-{arch}"


def installed(module: str) -> bool:
    import importlib.util

    return importlib.util.find_spec(module) is not None


def build() -> Path:
    args = [
        sys.executable, "-m", "PyInstaller", str(ROOT / "packaging" / "entry.py"),
        "--name", "j4pro", "--onedir", "--noconfirm", "--clean", "--console",
        "--distpath", str(DIST), "--workpath", str(ROOT / "build"), "--specpath", str(ROOT / "build"),
        "--recursive-copy-metadata", "j4pro-code",
    ]
    for module in SUBMODULES:
        if installed(module):
            args += ["--collect-submodules", module]
    for module in DATA:
        if installed(module):
            args += ["--collect-data", module]
    subprocess.run(args, check=True)
    return DIST / "j4pro"


def smoke_test(folder: Path) -> None:
    exe = folder / ("j4pro.exe" if sys.platform == "win32" else "j4pro")
    out = subprocess.run([str(exe), "--version"], check=True, capture_output=True, text=True).stdout
    print(out.strip())
    # the full-screen app and the providers must import inside the bundle
    probe = "import j4pro_code.tui.app, j4pro_code.agent, langchain_openai, tiktoken_ext.openai_public"
    subprocess.run([str(exe), "--self-check", probe], check=True)


def pack(folder: Path) -> Path:
    name = f"j4pro-{target()}"
    if sys.platform == "win32":
        archive = DIST / f"{name}.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in folder.rglob("*"):
                zf.write(path, Path("j4pro") / path.relative_to(folder))
    else:
        archive = DIST / f"{name}.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(folder, arcname="j4pro")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (DIST / f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n")
    return archive


def main() -> None:
    shutil.rmtree(DIST / "j4pro", ignore_errors=True)
    folder = build()
    smoke_test(folder)
    print(pack(folder))


if __name__ == "__main__":
    main()
