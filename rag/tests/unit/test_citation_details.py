import pytest

from rag.core.agent import _validate_citations
from rag.core.tools import normalize_citation_details


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        ("Regla [doc1 | Artículo 21].", "Regla [doc1]."),
        ("Regla [doc1, Decreto 376].", "Regla [doc1]."),
        ("Regla [doc1: artículo 2].", "Regla [doc1]."),
        ("Regla [doc1 — artículo 2].", "Regla [doc1]."),
        ("Regla [doc1, doc2].", "Regla [doc1][doc2]."),
        ("Regla [doc1, artículo 5, doc9].", "Regla [doc1][doc9]."),
        ("Regla [doc1, artículo 5, doc2].", "Regla [doc1][doc2]."),
        ("Regla [doc1, artículo 5, doc2–doc3].", "Regla [doc1, artículo 5, doc2–doc3]."),
        ("Regla [DOC1; doc2 | Artículo].", "Regla [doc1][doc2]."),
        ("Regla [doc1–doc2].", "Regla [doc1–doc2]."),
        ("Regla [doc1 - 3].", "Regla [doc1 - 3]."),
        ("Regla [doc1 a doc2].", "Regla [doc1 a doc2]."),
        ("Regla [doc1, doc2–doc3].", "Regla [doc1, doc2–doc3]."),
        ("Regla [doc1x].", "Regla [doc1x]."),
        ("Regla [doc1] y [DOC2].", "Regla [doc1] y [DOC2]."),
    ],
)
def test_normalize_citation_details(original, expected):
    assert normalize_citation_details(original) == expected


@pytest.mark.parametrize(
    "answer",
    [
        "[doc1, doc9]",
        "[doc1, artículo 5, doc9]",
        "[doc1][doc9 | artículo]",
        "[doc0, Decreto de prueba]",
    ],
)
def test_nonexistent_index_still_fails(answer):
    assert not _validate_citations(normalize_citation_details(answer), 4)


def test_existing_index_after_detail_still_passes():
    assert _validate_citations(normalize_citation_details("[doc1, artículo 5, doc2]"), 4)
