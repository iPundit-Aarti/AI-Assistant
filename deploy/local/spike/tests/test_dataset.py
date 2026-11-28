"""The spike dataset (eval/datasets/spike) is complete and usable for the bake-off."""

import re

import pytest

import common

DOCS = common.load_documents()
QUESTIONS = common.load_questions()
DOC_IDS = {d.id for d in DOCS}


def test_has_300_documents_and_60_questions() -> None:
    """Task 0.4 asks for 300 company-style documents and 60 questions."""
    assert len(DOCS) == 300
    assert len(QUESTIONS) == 60


def test_ids_are_unique() -> None:
    """No duplicate document or question ids."""
    assert len(DOC_IDS) == len(DOCS)
    assert len({q.id for q in QUESTIONS}) == len(QUESTIONS)


def test_every_question_points_to_an_existing_document() -> None:
    """Each question's answer document is in the corpus."""
    missing = [q.id for q in QUESTIONS if q.answer_doc not in DOC_IDS]
    assert missing == []


@pytest.mark.parametrize("doc", DOCS, ids=lambda d: d.id)
def test_documents_have_a_title_and_reasonable_length(doc: common.Document) -> None:
    """Documents are short company-style texts (about 120-350 words)."""
    assert doc.title.strip()
    assert 80 <= len(doc.text.split()) <= 450


def test_no_real_looking_email_addresses() -> None:
    """Only the reserved .example domain is used for contact addresses."""
    emails = {e for d in DOCS for e in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", d.text)}
    assert all(e.endswith(".example") for e in emails), emails


def test_questions_do_not_copy_the_answer_title() -> None:
    """Questions are reworded, so the title is not simply repeated."""
    by_id = {d.id: d for d in DOCS}
    copied = [
        q.id
        for q in QUESTIONS
        if by_id[q.answer_doc].title.lower().strip(" .") in q.question.lower()
    ]
    assert copied == []
