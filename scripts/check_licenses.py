"""Check every installed package's license against scripts/license_policy.yaml.

Backend packages come from pip-licenses, frontend packages from
license-checker-rseidelsohn (docs/02-REUSE-AND-LICENSES.md §4). Exits with 1
if any package is not allowed or has an unknown license, naming each one.

It also reads the license files inside every shipped Python package and fails on
a full GPL/LGPL/AGPL license text there (a library bundled in a binary wheel, like
FFmpeg inside OpenCV), unless the text has the GCC Runtime Library Exception
(02 §1) or the package has a reviewed `bundled_reviewed` entry in the policy.

Run from the repo root or from backend/ (it needs the backend environment):

    uv run --project backend python scripts/check_licenses.py
    cd backend; uv run python ../scripts/check_licenses.py

Add --list to print every package with its license and result.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess  # noqa: S404  (runs our own tools with fixed arguments)
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib.metadata import Distribution
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
FRONTEND = REPO / "frontend"
POLICY_FILE = Path(__file__).with_name("license_policy.yaml")
LICENSE_CHECKER = (
    FRONTEND
    / "node_modules"
    / "license-checker-rseidelsohn"
    / "bin"
    / "license-checker-rseidelsohn.js"
)
FRONTEND_PACKAGES = ["app", "widget", "shared"]


@dataclass(frozen=True)
class Package:
    """One installed third-party package."""

    ecosystem: str  # "python" or "npm"
    name: str
    version: str
    license: str
    production: bool  # True if it ships in the product (not a dev/build tool)
    license_text: str = ""
    author: str = ""
    url: str = ""


@dataclass(frozen=True)
class Exception_:
    """A package-specific decision from the policy file."""

    license: str
    dev_only: bool
    note: str


@dataclass(frozen=True)
class Policy:
    """The parsed license_policy.yaml."""

    allowed: list[str]
    allowed_unmodified: list[str]
    fonts: list[str]
    not_allowed: list[str]
    not_allowed_packages: set[str]
    not_allowed_suffixes: list[str]
    aliases: dict[str, str]
    exceptions: dict[tuple[str, str], Exception_] = field(default_factory=dict)
    # package (normalised name) -> copyleft kinds reviewed as bundled inside it
    bundled_reviewed: dict[str, set[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Verdict:
    """The result of checking one package."""

    package: Package
    ok: bool
    reason: str


# --- policy -------------------------------------------------------------------


def normalize_name(name: str) -> str:
    """Normalise a package name: lower case, runs of "-", "_" and "." become "-"."""
    return re.sub(r"[-_.]+", "-", name).lower()


def load_policy(path: Path = POLICY_FILE) -> Policy:
    """Read the license policy YAML file."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    exceptions = {
        (item["ecosystem"], normalize_name(item["package"])): Exception_(
            license=item["license"],
            dev_only=bool(item.get("dev_only", False)),
            note=" ".join(item["note"].split()),
        )
        for item in data.get("exceptions") or []
    }
    return Policy(
        allowed=list(data["allowed"]),
        allowed_unmodified=list(data.get("allowed_unmodified") or []),
        fonts=list(data.get("fonts") or []),
        not_allowed=list(data.get("not_allowed") or []),
        not_allowed_packages={normalize_name(n) for n in data.get("not_allowed_packages") or []},
        not_allowed_suffixes=list(data.get("not_allowed_suffixes") or []),
        aliases=dict(data.get("aliases") or {}),
        exceptions=exceptions,
        bundled_reviewed={
            normalize_name(item["package"]): {str(kind) for kind in item["kinds"]}
            for item in data.get("bundled_reviewed") or []
        },
    )


# --- judging one license expression ---------------------------------------------

ALLOWED, UNMODIFIED, FONT, FORBIDDEN, UNKNOWN = (
    "allowed",
    "unmodified",
    "font",
    "forbidden",
    "unknown",
)
OK_STATUSES = {ALLOWED, UNMODIFIED, FONT}


def _strip_outer_parens(text: str) -> str:
    text = text.strip()
    while text.startswith("(") and text.endswith(")") and text.count("(") == 1:
        text = text[1:-1].strip()
    return text


def classify_term(term: str, policy: Policy) -> str:
    """Classify one license name (no AND/OR) as allowed, forbidden, unknown, etc."""
    name = _strip_outer_parens(term).rstrip("*").strip()  # "*" = guessed from the LICENSE file
    name = policy.aliases.get(name, name)
    lowered = name.lower()
    for status, names in (
        (ALLOWED, policy.allowed),
        (UNMODIFIED, policy.allowed_unmodified),
        (FONT, policy.fonts),
    ):
        if lowered in {n.lower() for n in names}:
            return status
    if any(word.lower() in lowered for word in policy.not_allowed):
        return FORBIDDEN
    return UNKNOWN


def _alternative_status(alternative: str, policy: Policy) -> str:
    """Status of one OR-alternative: every AND-part must be acceptable."""
    statuses = [classify_term(part, policy) for part in re.split(r"\s+AND\s+", alternative)]
    for status in (FORBIDDEN, UNKNOWN, UNMODIFIED, FONT):
        if status in statuses:
            return status
    return ALLOWED


def judge_license(text: str, policy: Policy) -> tuple[bool, str]:
    """Decide whether a license expression is acceptable, with the reason."""
    text = text.strip()
    if not text or text.upper() == "UNKNOWN":
        return (
            False,
            "no license found (fail closed): check its LICENSE file, then add an exception",
        )
    # A known name as a whole first: "Mozilla Public License 2.0 (MPL 2.0)" has brackets
    # but is a single license, not an expression.
    whole = classify_term(text, policy)
    if whole in OK_STATUSES:
        if whole == UNMODIFIED:
            return (
                True,
                "allowed as an unmodified dependency only (02 §1): never copy or edit its files",
            )
        return True, "allowed"
    if whole == FORBIDDEN and not re.search(r"\s(OR|AND)\s|;", text):
        return False, f"license {text!r} is not allowed (02 §1)"
    expression = _strip_outer_parens(text)
    if "(" in expression:
        return False, f"complex license expression {text!r}: review it, then add an exception"
    # pip-licenses joins several classifiers with "; ": treat them like OR.
    alternatives = [a for a in re.split(r"\s+OR\s+|\s*;\s*", expression) if a.strip()]
    statuses = [_alternative_status(a, policy) for a in alternatives]
    if all(s in OK_STATUSES for s in statuses):
        if UNMODIFIED in statuses and ALLOWED not in statuses:
            return (
                True,
                "allowed as an unmodified dependency only (02 §1): never copy or edit its files",
            )
        return True, "allowed"
    if len(statuses) > 1 and any(s in OK_STATUSES for s in statuses):
        return False, f"dual-licensed with a non-allowed option ({text}): ask first (02 §1)"
    if FORBIDDEN in statuses:
        return False, f"license {text!r} is not allowed (02 §1)"
    return False, f"license {text!r} is not on the allow-list: ask first (02 §1)"


def evaluate(package: Package, policy: Policy) -> Verdict:
    """Check one package against the policy."""
    name = normalize_name(package.name)
    if name in policy.not_allowed_packages or any(
        name.endswith(suffix) for suffix in policy.not_allowed_suffixes
    ):
        return Verdict(package, False, "on the not-allowed package list (02 §1, §3.1)")

    exception = policy.exceptions.get((package.ecosystem, name))
    if exception and exception.license == package.license.strip():
        if exception.dev_only and package.production:
            return Verdict(
                package,
                False,
                "allowed only as a dev/build dependency, but it now ships in the product",
            )
        return Verdict(package, True, f"allowed by exception: {exception.note}")

    ok, reason = judge_license(package.license, policy)
    return Verdict(package, ok, reason)


# --- copyleft license texts bundled inside shipped packages ----------------------

COPYLEFT_TITLE = re.compile(
    r"^\s*GNU\s+(LESSER\s+|LIBRARY\s+|AFFERO\s+)?GENERAL\s+PUBLIC\s+LICENSE\s*$",
    re.MULTILINE | re.IGNORECASE,
)
LICENSE_FILE = re.compile(
    r"(^|/)(licen[cs]e|copying|notice)[^/]*$|(^|/)(licenses|build_licenses|\.wheel-licenses)/",
    re.IGNORECASE,
)
GCC_EXCEPTION = "GCC RUNTIME LIBRARY EXCEPTION"  # allowed by 02 §1


@dataclass(frozen=True)
class Bundled:
    """A copyleft license text found in a license file inside a package."""

    package: str
    version: str
    file: str  # path inside the installed package
    kind: str  # "GPL", "LGPL" or "AGPL"


def copyleft_kinds(text: str) -> set[str]:
    """Copyleft licenses whose full text (title line) is in `text`, unless it carries the
    GCC Runtime Library Exception. A mere mention ("GPL-compatible") is not a match."""
    if GCC_EXCEPTION in text.upper():
        return set()
    names = {"LESSER": "LGPL", "LIBRARY": "LGPL", "AFFERO": "AGPL"}
    return {
        names.get((m.group(1) or "").strip().upper(), "GPL") for m in COPYLEFT_TITLE.finditer(text)
    }


def scan_bundled(shipped: set[str], dists: Iterable[Distribution] | None = None) -> list[Bundled]:
    """Copyleft texts in the license files of the installed packages named in `shipped`."""
    from importlib.metadata import distributions  # noqa: PLC0415

    found: list[Bundled] = []
    seen: set[str] = set()
    for dist in distributions() if dists is None else dists:
        name = normalize_name(dist.metadata["Name"] or "")
        if name not in shipped or name in seen:
            continue
        seen.add(name)
        for file in dist.files or []:
            path = str(file).replace("\\", "/")
            if not LICENSE_FILE.search(path):
                continue
            try:
                text = Path(str(dist.locate_file(file))).read_text(
                    encoding="utf-8", errors="replace"
                )
            except OSError:
                continue
            for kind in sorted(copyleft_kinds(text)):
                found.append(Bundled(dist.metadata["Name"], dist.version, path, kind))
    return found


def bundled_problems(found: list[Bundled], policy: Policy) -> list[str]:
    """One message per bundled copyleft text that has no reviewed entry."""
    return [
        f"[python] {b.package} {b.version} (ships): {b.kind} license text in {b.file} "
        f"-> bundled copyleft is not on the allow-list: ask first (02 §1)"
        for b in found
        if b.kind not in policy.bundled_reviewed.get(normalize_name(b.package), set())
    ]


def failures(verdicts: list[Verdict]) -> list[Verdict]:
    """The verdicts that fail the check."""
    return [v for v in verdicts if not v.ok]


def describe(verdict: Verdict) -> str:
    """One line describing a verdict, naming the package."""
    p = verdict.package
    kind = "ships" if p.production else "dev"
    license_ = p.license or "no license"
    return f"[{p.ecosystem}] {p.name} {p.version} ({kind}): {license_} -> {verdict.reason}"


# --- collecting packages --------------------------------------------------------


def _run(command: list[str], cwd: Path) -> str:
    result = subprocess.run(  # noqa: S603
        command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=False
    )
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(command[:3])} failed:\n{result.stderr.strip()}")
    return result.stdout


def _read_text(path: str | None) -> str:
    if not path:
        return ""
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def backend_production_names() -> set[str]:
    """Names of the backend packages that ship (no dev dependencies)."""
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv is not on PATH; it is needed to list the shipped backend packages")
    exported = _run(
        [
            uv,
            "export",
            "--frozen",
            "--no-dev",
            "--no-hashes",
            "--no-emit-project",
            "--format",
            "requirements-txt",
        ],
        BACKEND,
    )
    names = set()
    for line in exported.splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "-")):
            names.add(normalize_name(re.split(r"[=<>~!; \[]", line, maxsplit=1)[0]))
    return names


def collect_backend() -> list[Package]:
    """Every package installed in the backend environment, via pip-licenses."""
    try:
        import piplicenses  # type: ignore[import-untyped]  # noqa: F401, PLC0415
    except ImportError as error:
        raise RuntimeError(
            "pip-licenses is missing: run this with the backend environment, "
            "e.g. `uv run --project backend python scripts/check_licenses.py`"
        ) from error
    output = _run(
        [
            sys.executable,
            "-m",
            "piplicenses",
            "--from=mixed",
            "--with-system",
            "--with-authors",
            "--with-urls",
            "--with-license-file",
            "--no-license-path",
            "--format=json",
            "--ignore-packages",
            "lumen",
        ],
        BACKEND,
    )
    production = backend_production_names()
    return [
        Package(
            ecosystem="python",
            name=item["Name"],
            version=item["Version"],
            license=item["License"],
            production=normalize_name(item["Name"]) in production,
            license_text=""
            if item.get("LicenseText") == "UNKNOWN"
            else item.get("LicenseText", ""),
            author="" if item.get("Author") == "UNKNOWN" else item.get("Author", ""),
            url="" if item.get("URL") == "UNKNOWN" else item.get("URL", ""),
        )
        for item in json.loads(output)
    ]


def _license_checker(start: Path, production_only: bool) -> dict[str, dict[str, object]]:
    if not LICENSE_CHECKER.exists():
        raise RuntimeError(
            "license-checker-rseidelsohn is missing: run `pnpm install` in frontend/"
        )
    command = [
        "node",
        str(LICENSE_CHECKER),
        "--start",
        str(start),
        "--json",
        "--excludePrivatePackages",
    ]
    if production_only:
        command.append("--production")
    result: dict[str, dict[str, object]] = json.loads(_run(command, FRONTEND))
    return result


def collect_frontend() -> list[Package]:
    """Every package installed in the frontend workspace, via license-checker."""
    everything: dict[str, dict[str, object]] = {}
    for start in [FRONTEND, *(FRONTEND / p for p in FRONTEND_PACKAGES)]:
        everything.update(_license_checker(start, production_only=False))
    shipped: set[str] = set()
    for package in FRONTEND_PACKAGES:
        shipped.update(_license_checker(FRONTEND / package, production_only=True))

    packages = []
    for key, info in sorted(everything.items()):
        name, _, version = key.rpartition("@")
        licenses = info.get("licenses", "")
        license_ = " OR ".join(licenses) if isinstance(licenses, list) else str(licenses)
        packages.append(
            Package(
                ecosystem="npm",
                name=name,
                version=version,
                license=license_,
                production=key in shipped,
                license_text=_read_text(str(info.get("licenseFile") or "")),
                author=str(info.get("publisher") or ""),
                url=str(info.get("repository") or ""),
            )
        )
    return packages


def collect_all() -> list[Package]:
    """All backend and frontend packages."""
    return collect_backend() + collect_frontend()


# --- command line -----------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Run the check; return the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true", help="print every package and its result")
    args = parser.parse_args(argv)

    try:
        packages = collect_all()
    except RuntimeError as error:
        print(f"License check could not run: {error}", file=sys.stderr)
        return 2

    policy = load_policy()
    verdicts = [evaluate(p, policy) for p in packages]
    if args.list:
        for verdict in sorted(
            verdicts, key=lambda v: (v.package.ecosystem, v.package.name.lower())
        ):
            print(("OK    " if verdict.ok else "FAIL  ") + describe(verdict))
        print()

    bundled = scan_bundled(
        {normalize_name(p.name) for p in packages if p.ecosystem == "python" and p.production}
    )
    problems = bundled_problems(bundled, policy)
    if args.list:
        for item in bundled:
            ok = item.kind in policy.bundled_reviewed.get(normalize_name(item.package), set())
            mark = "OK    " if ok else "FAIL  "
            print(f"{mark}[bundled] {item.package}: {item.kind} in {item.file}")
        print()

    bad = failures(verdicts)
    shipped = sum(p.production for p in packages)
    if bad or problems:
        extra = f" and {len(problems)} bundled copyleft texts are not reviewed" if problems else ""
        print(
            f"License check FAILED: {len(bad)} of {len(packages)} packages are not allowed{extra}:",
            file=sys.stderr,
        )
        for verdict in bad:
            print("  " + describe(verdict), file=sys.stderr)
        for problem in problems:
            print("  " + problem, file=sys.stderr)
        print(
            "Fix: remove the package, or record a reviewed decision in "
            "scripts/license_policy.yaml.",
            file=sys.stderr,
        )
        return 1
    print(
        f"License check passed: {len(packages)} packages ({shipped} shipped), all allowed; "
        f"{len(bundled)} bundled copyleft texts, all reviewed."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
