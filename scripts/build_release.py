"""Build what a VM install needs (task 2.9): the Lumen wheel and its locked requirements.

    pnpm -C frontend -r build                     # once: puts the web app in backend/lumen/web
    uv run --project backend python scripts/build_release.py

Writes to backend/dist/:
  lumen-<version>-py3-none-any.whl       the wheel, with the web app and the migrations inside
  lumen-<version>-requirements.txt       every dependency at its locked version and hash
                                         (uv.lock), including the CPU build of PyTorch on
                                         Linux and the spaCy English model

Copy both files and the deploy/vm folder to the VM, then run deploy/vm/install.sh.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DIST = BACKEND / "dist"
WEB_INDEX = BACKEND / "lumen" / "web" / "index.html"
MIGRATIONS = BACKEND / "migrations"
PACKAGED_MIGRATIONS = BACKEND / "lumen" / "_migrations"

REQUIRED_IN_WHEEL = [
    "lumen/web/index.html",
    "lumen/_migrations/env.py",
    "lumen/_migrations/script.py.mako",
]


def copy_migrations(source: Path, target: Path) -> None:
    """Replace `target` with a copy of the migration scripts (no compiled files)."""
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def wheel_problems(wheel: Path) -> list[str]:
    """What a release wheel is missing (empty list = fine)."""
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    problems = [f"{name} is missing" for name in REQUIRED_IN_WHEEL if name not in names]
    if not any(n.startswith("lumen/_migrations/versions/") and n.endswith(".py") for n in names):
        problems.append("no migration scripts in lumen/_migrations/versions/")
    return problems


def project_version() -> str:
    """The version in backend/pyproject.toml."""
    with (BACKEND / "pyproject.toml").open("rb") as file:
        return str(tomllib.load(file)["project"]["version"])


def run(*command: str) -> None:
    """Run a command in backend/, stopping the build if it fails."""
    print("+", " ".join(command))
    subprocess.run(command, cwd=BACKEND, check=True)  # noqa: S603 (fixed commands)


def main() -> int:
    """Build the wheel and the requirements file; return the exit code."""
    if not WEB_INDEX.is_file():
        print(
            f"The web app is not built ({WEB_INDEX} is missing). "
            "Run `pnpm -C frontend -r build` first.",
            file=sys.stderr,
        )
        return 1
    version = project_version()
    wheel = DIST / f"lumen-{version}-py3-none-any.whl"
    requirements = DIST / f"lumen-{version}-requirements.txt"
    copy_migrations(MIGRATIONS, PACKAGED_MIGRATIONS)
    wheel.unlink(missing_ok=True)
    run("uv", "build", "--wheel", "--out-dir", str(DIST))
    run(
        "uv",
        "export",
        "--frozen",
        "--no-dev",
        "--no-emit-project",
        "--format",
        "requirements-txt",
        "--output-file",
        str(requirements),
    )
    problems = wheel_problems(wheel)
    if problems:
        for problem in problems:
            print(f"Wheel problem: {problem}", file=sys.stderr)
        return 1
    print(f"\nRelease files:\n  {wheel}\n  {requirements}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
