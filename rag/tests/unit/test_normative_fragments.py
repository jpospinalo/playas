import gzip
import json
from pathlib import Path

from langchain_core.documents import Document

from rag.api.query_support import _docs_to_source_groups
from rag.core.normative_fragments import (
    attach_normative_continuations,
    is_title_only,
    normative_successors,
)
from rag.core.retriever import HybridEnsembleRetriever
from rag.core.tools import build_context_block
from rag.core.vigencia import CONTROL, END, START, TemporalScope


def fragment(index, body, **metadata):
    return Document(
        page_content=body,
        metadata={
            "chunk_id": f"norma_s7_art3_c{index}",
            "doc_type": "normativa",
            "norma": "Decreto de prueba",
            "source": "decreto.md",
            "articulo": "3",
            "section_index": 7,
            "chunk_index": index,
            **metadata,
        },
    )


def test_title_classification_on_published_gold():
    root = Path(__file__).resolve().parents[3]
    payload = root / "data/chroma-releases/gold-a-f1f52a8d992d/GOLD_A.jsonl.gz"
    actual = set()
    with gzip.open(payload, "rt", encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            if "id" not in record:
                continue
            doc = Document(page_content=record["document"], metadata=record["metadata"])
            if is_title_only(doc):
                actual.add((doc.metadata["norma"], record["id"].rsplit("_s", 1)[1]))
    assert actual == {
        ("Decreto 1431 de 2024", "17_art12_c7"),
        ("Decreto 1431 de 2024", "20_art16_c15"),
        ("Decreto 1431 de 2024", "21_art18_c4"),
        ("Decreto 376 de 2015", "9_art9_c26"),
        ("Decreto 376 de 2015", "9_art9_c35"),
    }
    assert not is_title_only(fragment(0, "Prohíbese pescar."))


def test_title_yields_to_next_existing_ranked_candidate_only():
    title = fragment(
        0, "## PLAYA RURAL", norma="Decreto 1431 de 2024", chunk_id="turbo_s21_art18_c4"
    )
    brief = fragment(1, "Prohíbese pescar.")
    other = fragment(2, "El permiso se presenta por escrito.")
    ranker = HybridEnsembleRetriever(
        retrievers=[HybridEnsembleRetriever(retrievers=[], weights=[])],
        weights=[1.0],
        max_results=2,
    )
    assert ranker._fuse([[title, brief, other]]) == [brief, other]
    assert ranker._fuse([[title, brief]]) == [brief]


def test_continuation_stays_in_same_citation_and_source_without_mutating_snapshot():
    heading = fragment(0, "Artículo 3. Prohibiciones:")
    following = fragment(1, "1. Circular en vehículo.")
    another = fragment(2, "2. Encender fogatas.")
    successors = normative_successors([another, following, heading])
    selected = attach_normative_continuations([heading, another], successors, None)
    assert selected[0].metadata["continuacion_chunk_id"] == following.metadata["chunk_id"]
    assert "[doc1]" in build_context_block(selected[:1], include_source_identifiers=False)
    assert following.page_content in build_context_block(
        selected[:1], include_source_identifiers=False
    )
    source = _docs_to_source_groups(selected)[0].fragments[0]
    assert source.index == 1
    assert following.page_content in source.content
    assert heading.page_content == "Artículo 3. Prohibiciones:"
    assert attach_normative_continuations([heading, following], successors, None) == [
        heading,
        following,
    ]


def test_continuation_rejects_inactive_or_unverified_neighbor():
    heading = fragment(0, "Prohibiciones:")
    following = fragment(1, "1. Circular.", **{CONTROL: True, START: 20240101, END: 20261221})
    assert attach_normative_continuations(
        [heading], normative_successors([heading, following]), TemporalScope(20261221)
    ) == [heading]
    for other in (
        fragment(1, "Texto distinto.", articulo="4"),
        fragment(1, "Texto distinto.", source="otro.md"),
        fragment(1, "Texto distinto.", doc_type="jurisprudencia"),
        fragment(2, "Texto sin vecino inmediato."),
    ):
        assert normative_successors([heading, other]) == {}
    assert normative_successors([heading, following, fragment(1, "Texto ambiguo.")]) == {}
