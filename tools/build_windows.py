"""Build the Windows exe files and the installer with the version from kubsat_viewer.__version__.

Usage (from the repository root, on Windows):
    uv run python tools/build_windows.py

Produces:
- ``dist/kubsat-viewer/kubsat-viewer.exe`` - PyInstaller onedir build (the installer payload);
- ``dist/onefile/kubsat-viewer-<version>-portable.exe`` - one portable exe;
- ``dist/installer/kubsat-viewer-<version>-setup.exe`` - Inno Setup installer.

Invariants: the version comes only from ``kubsat_viewer.__version__`` (pyproject reads it too,
D-028); the same script runs locally and in the release workflow. PyInstaller is pulled in by
``uv run --with pyinstaller`` and Inno Setup must be installed (D-022): ``ISCC`` from the
environment variable, then PATH, then the usual install folders.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from kubsat_viewer import __version__, exit_codes  # noqa: E402

log = logging.getLogger("build_windows")

NAME = "kubsat-viewer"
RESOURCES = ROOT / "kubsat_viewer" / "resources"


def pyinstaller(*args: str) -> list[str]:
    # Absolute paths: PyInstaller resolves relative --icon/--add-data against --specpath.
    return [
        "uv",
        "run",
        "--with",
        "pyinstaller",
        "pyinstaller",
        "--noconfirm",
        "--windowed",
        "--icon",
        str(RESOURCES / "icon.ico"),
        "--add-data",
        f"{RESOURCES}{os.pathsep}kubsat_viewer/resources",
        *args,
        str(ROOT / "kubsat_viewer" / "__main__.py"),
    ]


def find_iscc() -> str | None:
    candidates = [os.environ.get("ISCC"), shutil.which("iscc")]
    for base in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"):
        if folder := os.environ.get(base):
            sub = "Programs" if base == "LOCALAPPDATA" else ""
            candidates.append(str(Path(folder, sub, "Inno Setup 6", "ISCC.exe")))
    return next((c for c in candidates if c and Path(c).is_file()), None)


def run(cmd: list[str]) -> None:
    log.info("> %s", " ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    iscc = find_iscc()
    if iscc is None:
        log.error("Inno Setup not found: winget install JRSoftware.InnoSetup --scope user")
        return exit_codes.ERR_CONFIG
    log.info("kubsat-viewer %s", __version__)
    try:
        run(
            pyinstaller(
                "--name", NAME, "--specpath", "build", "--workpath", "build", "--distpath", "dist"
            )
        )
        run(
            pyinstaller(
                "--onefile",
                "--name",
                f"{NAME}-{__version__}-portable",
                "--specpath",
                str(Path("build", "onefile")),
                "--workpath",
                str(Path("build", "onefile")),
                "--distpath",
                str(Path("dist", "onefile")),
            )
        )
        run([iscc, f"/DAppVersion={__version__}", str(Path("installer", f"{NAME}.iss"))])
    except subprocess.CalledProcessError as exc:
        log.error("build step failed with code %s", exc.returncode)
        return exit_codes.ERR_RUNTIME
    log.info("done: dist\\installer\\%s-%s-setup.exe", NAME, __version__)
    return exit_codes.SUCCESS


if __name__ == "__main__":
    sys.exit(main())
