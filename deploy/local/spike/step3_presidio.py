"""Step 3: run Presidio (spaCy en_core_web_lg) on the text extracted in step 2.

Also checks detection on a short text with planted, obviously fake personal data.

    uv run python step3_presidio.py
"""

from __future__ import annotations

from collections import Counter

from presidio_analyzer import AnalyzerEngine

import common

# Fake data only (reserved example domain, test card number, fictional name).
PLANTED = (
    "Please send the signed form to Priya Testperson at priya.testperson@example.com "
    "or call +44 20 7946 0958. Refund to card 4111 1111 1111 1111. "
    "Her manager, John Sampleton, approved it on 12 March 2026."
)
EXPECTED = {"PERSON", "EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD", "DATE_TIME"}


def main() -> None:
    """Analyze each extracted file and the planted sample; record time and findings."""
    extracted = sorted((common.WORK_DIR / "extracted").glob("*.md"))
    if not extracted:
        raise SystemExit("No extracted text: run step2_docling.py first.")

    with common.timer() as load:
        analyzer = AnalyzerEngine()  # loads spaCy en_core_web_lg
        analyzer.analyze(text="warm up", language="en")
    print(f"Presidio + spaCy loaded in {load['seconds']} s")

    files = []
    for path in extracted:
        text = path.read_text(encoding="utf-8")
        with common.timer() as t:
            findings = analyzer.analyze(text=text, language="en")
        counts = Counter(f.entity_type for f in findings)
        row = {
            "file": path.name,
            "characters": len(text),
            "seconds": t["seconds"],
            "characters_per_second": round(len(text) / max(t["seconds"], 0.001)),
            "findings": dict(counts.most_common()),
        }
        print(row)
        files.append(row)

    planted = {f.entity_type for f in analyzer.analyze(text=PLANTED, language="en")}
    common.save_result(
        "step3_presidio",
        {
            "load_seconds": load["seconds"],
            "files": files,
            "planted_expected": sorted(EXPECTED),
            "planted_found": sorted(planted),
            "planted_missed": sorted(EXPECTED - planted),
            "peak_memory_mb": common.peak_memory_mb(),
        },
    )


if __name__ == "__main__":
    main()
