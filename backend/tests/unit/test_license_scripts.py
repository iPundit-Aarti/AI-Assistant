"""Tests for scripts/check_licenses.py and scripts/make_notices.py (task 0.3)."""

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import check_licenses as cl  # noqa: E402
import make_notices as mn  # noqa: E402

POLICY = cl.load_policy(SCRIPTS / "license_policy.yaml")


def pkg(
    name: str,
    license_: str,
    *,
    ecosystem: str = "python",
    production: bool = False,
    text: str = "",
) -> cl.Package:
    """Build a package record for a test."""
    return cl.Package(
        ecosystem=ecosystem,
        name=name,
        version="1.0.0",
        license=license_,
        production=production,
        license_text=text,
    )


# --- the Check from the plan: psycopg must fail, naming it -------------------


def test_psycopg_fails_and_is_named() -> None:
    """Adding psycopg (LGPL) makes the check fail with its name in the message."""
    verdict = cl.evaluate(pkg("psycopg", "GNU Lesser General Public License v3 (LGPLv3)"), POLICY)
    assert not verdict.ok
    assert "psycopg" in cl.describe(verdict)


def test_report_fails_when_any_package_is_not_allowed() -> None:
    """One bad package among good ones makes the whole check fail."""
    verdicts = [
        cl.evaluate(pkg("fastapi", "MIT"), POLICY),
        cl.evaluate(pkg("psycopg", "LGPL-3.0-only"), POLICY),
    ]
    assert cl.failures(verdicts) == [verdicts[1]]


# --- allowed licenses ---------------------------------------------------------


@pytest.mark.parametrize(
    "license_",
    [
        "MIT",
        "MIT License",
        "Apache-2.0",
        "Apache Software License",
        "BSD License",
        "BSD-3-Clause",
        "ISC",
        "PSF-2.0",
        "Python Software Foundation License",
        "Apache-2.0 OR BSD-2-Clause",
        "BlueOak-1.0.0",
        "MIT*",
    ],
)
def test_allowed_licenses_pass(license_: str) -> None:
    """Licenses on the 02 §1 list (and their common spellings) pass."""
    assert cl.evaluate(pkg("some-package", license_), POLICY).ok


def test_mpl_is_allowed_as_an_unmodified_dependency() -> None:
    """MPL-2.0 is allowed, with the 'unmodified only' note in the reason."""
    verdict = cl.evaluate(pkg("certifi", "Mozilla Public License 2.0 (MPL 2.0)"), POLICY)
    assert verdict.ok
    assert "unmodified" in verdict.reason


# --- not allowed or unknown ---------------------------------------------------


@pytest.mark.parametrize(
    "license_",
    [
        "GPL-3.0",
        "GNU Affero General Public License v3",
        "SSPL-1.0",
        "Elastic License 2.0",
        "BUSL-1.1",
        "CC-BY-NC-4.0",
    ],
)
def test_forbidden_licenses_fail(license_: str) -> None:
    """Licenses on the 02 §1 'Not allowed' list fail."""
    assert not cl.evaluate(pkg("bad-package", license_), POLICY).ok


@pytest.mark.parametrize("license_", ["", "UNKNOWN", "Some Custom License"])
def test_unknown_licenses_fail_closed(license_: str) -> None:
    """Missing or unrecognised licenses fail (fail closed)."""
    assert not cl.evaluate(pkg("mystery", license_), POLICY).ok


def test_dual_license_with_a_forbidden_option_needs_review() -> None:
    """'MIT OR GPL' is dual-licensed with a non-allowed option: ask first (02 §1)."""
    verdict = cl.evaluate(pkg("dual", "MIT OR GPL-3.0"), POLICY)
    assert not verdict.ok
    assert "dual" in verdict.reason.lower()


def test_and_expression_needs_every_part_allowed() -> None:
    """'MIT AND GPL' fails because both licenses apply."""
    assert not cl.evaluate(pkg("both", "(MIT AND GPL-3.0)"), POLICY).ok


@pytest.mark.parametrize("name", ["psycopg2-binary", "PyMuPDF", "litellm-enterprise", "chardet"])
def test_denied_packages_fail_even_with_an_allowed_license(name: str) -> None:
    """Packages 02 §3.1 names as not allowed fail whatever their metadata says."""
    verdict = cl.evaluate(pkg(name, "MIT"), POLICY)
    assert not verdict.ok
    assert name in cl.describe(verdict)


# --- exceptions ---------------------------------------------------------------


def test_dev_only_exception_passes_as_a_dev_dependency() -> None:
    """caniuse-lite (CC-BY-4.0) is allowed as a build tool."""
    verdict = cl.evaluate(pkg("caniuse-lite", "CC-BY-4.0", ecosystem="npm"), POLICY)
    assert verdict.ok
    assert "exception" in verdict.reason


def test_dev_only_exception_fails_if_it_ships() -> None:
    """The same package fails if it becomes a production (shipped) dependency."""
    verdict = cl.evaluate(
        pkg("caniuse-lite", "CC-BY-4.0", ecosystem="npm", production=True), POLICY
    )
    assert not verdict.ok


def test_exception_is_per_ecosystem() -> None:
    """An npm exception does not allow a Python package with the same name."""
    assert not cl.evaluate(pkg("caniuse-lite", "CC-BY-4.0"), POLICY).ok


# --- the policy file matches 02 §1 --------------------------------------------


def test_policy_allows_every_license_from_02_section_1() -> None:
    """Every license 02 §1 lists as allowed is in license_policy.yaml."""
    expected = {
        "MIT",
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "ISC",
        "PostgreSQL",
        "PSF-2.0",
        "Python-2.0",
        "Zlib",
        "0BSD",
        "Unlicense",
        "CC0-1.0",
        "HPND",
        "MIT-CMU",
    }
    assert expected <= set(POLICY.allowed)


# --- notices (the plan's second Check) ----------------------------------------


def test_notices_list_shipped_packages_with_license_text_and_copyright() -> None:
    """Notices contain package, version, license, copyright line and full text."""
    text = "MIT License\n\nCopyright (c) 2024 Example Corp\n\nPermission is hereby granted"
    packages = [
        pkg("react", "MIT", ecosystem="npm", production=True, text=text),
        pkg("pytest", "MIT", production=False, text="dev only"),
    ]
    models = [
        mn.Model(
            id="BAAI/bge-m3",
            use="Embeddings",
            license="MIT",
            card="https://huggingface.co/BAAI/bge-m3",
            shipped=True,
        )
    ]
    notices = mn.build_notices(packages, models, vendored=[])
    assert "react" in notices
    assert "1.0.0" in notices
    assert "Copyright (c) 2024 Example Corp" in notices
    assert "Permission is hereby granted" in notices
    assert "pytest" not in notices  # dev tools are not shipped
    assert "BAAI/bge-m3" in notices


def test_notices_include_vendored_licenses(tmp_path: Path) -> None:
    """Every _vendor/*/LICENSE file is copied into the notices."""
    license_file = tmp_path / "anythingllm-embed" / "LICENSE"
    license_file.parent.mkdir()
    license_file.write_text("MIT License\nCopyright (c) Mintplex Labs", encoding="utf-8")
    notices = mn.build_notices([], [], vendored=[license_file])
    assert "anythingllm-embed" in notices
    assert "Copyright (c) Mintplex Labs" in notices


def test_model_licenses_file_loads() -> None:
    """scripts/model_licenses.yaml loads and every model has a card URL."""
    models = mn.load_models(SCRIPTS / "model_licenses.yaml")
    assert models
    assert all(m.card.startswith("https://") for m in models)


# --- copyleft texts bundled inside shipped packages ---------------------------------

LGPL_TEXT = (
    "                  GNU LESSER GENERAL PUBLIC LICENSE\n       Version 2.1, February 1999\n..."
)
GPL_WITH_GCC = (
    "                    GNU GENERAL PUBLIC LICENSE\n...\n"
    "GCC RUNTIME LIBRARY EXCEPTION\nVersion 3.1, 31 March 2009\n"
)
MENTION_ONLY = "This license is GPL-compatible; see the GNU General Public License for details."


def make_dist(root: Path, name: str, files: dict[str, str]) -> Path:
    """An installed-package folder (.dist-info with RECORD) holding the given files."""
    info = root / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
    record = []
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        record.append(f"{relative},,")
    (info / "RECORD").write_text("\n".join(record) + "\n")
    return info


def test_copyleft_kinds() -> None:
    assert cl.copyleft_kinds(LGPL_TEXT) == {"LGPL"}
    assert cl.copyleft_kinds("GNU AFFERO GENERAL PUBLIC LICENSE\nVersion 3") == {"AGPL"}
    assert cl.copyleft_kinds("   GNU GENERAL PUBLIC LICENSE   \n") == {"GPL"}
    assert cl.copyleft_kinds(GPL_WITH_GCC) == set()  # allowed by 02 §1
    assert cl.copyleft_kinds(MENTION_ONLY) == set()  # a mention is not the license text


def test_scan_finds_lgpl_hidden_in_a_shipped_package(tmp_path: Path) -> None:
    """The OpenCV case: metadata says Apache 2.0, a bundled file is LGPL."""
    from importlib.metadata import Distribution

    info = make_dist(
        tmp_path,
        "hidden-lgpl",
        {
            "hidden_lgpl-1.0.dist-info/LICENSE-3RD-PARTY.txt": LGPL_TEXT,
            "hidden_lgpl/code.py": LGPL_TEXT,
        },
    )
    other = make_dist(tmp_path / "b", "clean", {"clean-1.0.dist-info/LICENSE": MENTION_ONLY})
    dists = [Distribution.at(info), Distribution.at(other)]
    found = cl.scan_bundled({"hidden-lgpl", "clean"}, dists)
    assert [(b.package, b.kind) for b in found] == [("hidden-lgpl", "LGPL")]
    assert (
        found[0].file == "hidden_lgpl-1.0.dist-info/LICENSE-3RD-PARTY.txt"
    )  # code files are not read


def test_scan_skips_packages_that_do_not_ship(tmp_path: Path) -> None:
    from importlib.metadata import Distribution

    info = make_dist(tmp_path, "dev-tool", {"dev_tool-1.0.dist-info/LICENSE": LGPL_TEXT})
    assert cl.scan_bundled(set(), [Distribution.at(info)]) == []


def test_unreviewed_bundled_copyleft_fails_and_names_the_file() -> None:
    found = [cl.Bundled("hidden-lgpl", "1.0", "x.dist-info/LICENSE", "LGPL")]
    problems = cl.bundled_problems(found, POLICY)
    assert len(problems) == 1
    assert (
        "hidden-lgpl" in problems[0]
        and "x.dist-info/LICENSE" in problems[0]
        and "LGPL" in problems[0]
    )


def test_reviewed_bundled_copyleft_passes() -> None:
    """opencv-python-headless (FFmpeg, LGPL) has a reviewed entry in the policy."""
    found = [cl.Bundled("opencv-python-headless", "5.1", "cv2/LICENSE-3RD-PARTY.txt", "LGPL")]
    assert cl.bundled_problems(found, POLICY) == []
    gpl = [cl.Bundled("opencv-python-headless", "5.1", "cv2/LICENSE-3RD-PARTY.txt", "GPL")]
    assert len(cl.bundled_problems(gpl, POLICY)) == 1  # only the reviewed kind is allowed
