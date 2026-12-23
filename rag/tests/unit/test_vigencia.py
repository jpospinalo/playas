"""Controles sintéticos del filtro temporal, sin modelos ni datos sellados."""

import asyncio

import chromadb
import numpy as np
import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage

from rag.core import agent, retriever
from rag.core.tools import build_context_block
from rag.core.vigencia import (
    CONTROL,
    END,
    OPEN_END,
    START,
    TemporalScope,
    current_evidence_gap,
    scope_for_question,
    temporal_instruction,
    validate_temporal_metadata,
)

CUTOFF = 20261221
NOW = TemporalScope(CUTOFF, CUTOFF, CUTOFF)


def record(key, article, start, end, group=""):
    return Document(
        page_content=key,
        metadata={
            "chunk_id": key,
            "doc_type": "normativa",
            "articulo": article,
            CONTROL: True,
            START: start,
            END: end,
            "vigencia_grupo": group,
            "vigencia_cita": "Texto histórico · Resolución 0846 de 2023 · 2023-11-22",
        },
    )


TRANSITION = record("transicion", "5.3.2.16", 20190530, 20231122)
WIND = record("eolica", "5.3.10.1", 20201202, 20230207, "eolica-costa-afuera")
OLD_171 = record("viejo-171", "171", 19840918, 20191122)
NEW_66 = record("nuevo-66", "66", 20191122, OPEN_END)
NEW_66.metadata["vigencia_articulo_relacionado"] = "171"
MANAGED = [TRANSITION, WIND, OLD_171, NEW_66]


@pytest.mark.parametrize(
    ("question", "eligible", "asks_date", "gap"),
    [
        (
            "¿Qué regla de transición aplica hoy al trámite del artículo 5.3.2.16?",
            {"nuevo-66"},
            False,
            True,
        ),
        (
            "¿Qué decía el artículo 5.3.2.16 del REMAC 5 en 2022?",
            {"transicion", "eolica", "nuevo-66"},
            False,
            False,
        ),
        (
            "¿Qué procedimiento rige hoy para energía eólica costa afuera?",
            {"nuevo-66"},
            False,
            True,
        ),
        (
            "¿Qué procedimiento describía el Título 10 en 2021 para energía eólica costa afuera?",
            {"transicion", "eolica", "nuevo-66"},
            False,
            False,
        ),
        (
            "¿Cuál es la regla actual de publicidad del artículo 171 del Decreto Ley 2324 de 1984?",
            {"nuevo-66"},
            False,
            False,
        ),
        (
            "¿Qué preveía el texto original del artículo 171 del Decreto Ley 2324 de 1984 antes de la reforma de 2019?",
            {"viejo-171"},
            False,
            False,
        ),
        (
            "¿Qué regla de transición aplicaba a mi trámite del artículo 5.3.2.16 en 2023?",
            {"nuevo-66"},
            True,
            False,
        ),
        (
            "¿Qué debo publicar antes de presentar la solicitud de concesión marítima?",
            {"nuevo-66"},
            False,
            False,
        ),
    ],
)
def test_temporal_routes(question, eligible, asks_date, gap):
    scope = scope_for_question(question, CUTOFF, MANAGED)
    assert bool(scope.clarification) is asks_date
    assert {doc.page_content for doc in MANAGED if scope.permits(doc)} == eligible
    assert bool(current_evidence_gap(question, scope, MANAGED)) is gap


def test_boundary_is_exclusive():
    scope = scope_for_question("¿Qué regía para el artículo 171 al 2019-11-22?", CUTOFF, MANAGED)
    assert not scope.permits(OLD_171)
    assert scope.permits(NEW_66)
    assert not scope.clarification


def test_missing_cutoff_and_malformed_interval_block():
    with pytest.raises(ValueError):
        validate_temporal_metadata(MANAGED, None)
    with pytest.raises(ValueError):
        validate_temporal_metadata([record("malo", "2", 20, 10)], CUTOFF)
    validate_temporal_metadata(MANAGED, CUTOFF)
    validate_temporal_metadata([Document(page_content="Legado")], None)


def test_bm25_fills_eligible_quota_before_ranking():
    docs = [TRANSITION, WIND, OLD_171, NEW_66]
    docs.extend(
        Document(page_content=f"doc {i}", metadata={"doc_type": "normativa"}) for i in range(35)
    )
    docs.append(Document(page_content="Otra clase", metadata={"doc_type": "jurisprudencia"}))

    class Scorer:
        corpus_size = len(docs)

        def get_scores(self, query):
            return np.array([100.0, 99.0, 98.0, 97.0] + list(range(60, 25, -1)) + [200.0])

    lexical = retriever.BM25Retriever(vectorizer=Scorer(), docs=docs, k=32, vigencia=NOW)
    result = retriever._FilteredRetriever(inner=lexical, doc_types=["normativa"]).invoke("consulta")
    assert len(result) == 31
    assert result[0] is NEW_66
    assert result[-1].page_content == "doc 29"


def test_native_chroma_fills_eligible_quota(monkeypatch):
    client = chromadb.EphemeralClient()
    collection = client.create_collection("prueba-vigencia")
    historic = [record(f"old{i}", "1", 20010101, 20200101) for i in range(10)]
    legacy = [
        Document(page_content=f"norma{i}", metadata={"doc_type": "normativa"}) for i in range(10)
    ]
    case = Document(page_content="fallo", metadata={"doc_type": "jurisprudencia"})
    docs = [*historic, case, *legacy]
    collection.add(
        ids=[doc.page_content for doc in docs],
        documents=[doc.page_content for doc in docs],
        metadatas=[doc.metadata for doc in docs],
        embeddings=[[float(i + 1), 0.0] for i in range(len(docs))],
    )

    class Store:
        def as_retriever(self, *, search_kwargs):
            return collection.query(
                query_embeddings=[[1.0, 0.0]],
                where=search_kwargs["filter"],
                n_results=search_kwargs["k"],
            )

    monkeypatch.setattr(retriever, "_get_chroma_vectorstore", Store)
    actual = retriever.get_vector_retriever(k=8, doc_types=["normativa"], vigencia=NOW)
    assert actual["ids"][0] == [doc.page_content for doc in legacy[:8]]
    historical = TemporalScope(CUTOFF, 20190101, 20190101)
    earlier = retriever.get_vector_retriever(k=8, doc_types=["normativa"], vigencia=historical)
    assert earlier["ids"][0] == [doc.page_content for doc in historic[:8]]


def test_fusion_and_selector_do_not_see_ineligible_docs():
    lexical = retriever.BM25Retriever(vectorizer=None, docs=[])
    hybrid = retriever.HybridEnsembleRetriever(retrievers=[lexical], weights=[1.0], vigencia=NOW)
    captured = []

    def selector(top, pool):
        captured.extend(pool)
        return top

    assert hybrid._fuse([[OLD_171, NEW_66]], candidate_selector=selector) == [NEW_66]
    assert captured == [NEW_66]


def test_context_and_presentation_preserve_historical_mark():
    from rag.api.query_support import _docs_to_source_groups

    assert f"Vigencia: {TRANSITION.metadata['vigencia_cita']}" in build_context_block([TRANSITION])
    group = _docs_to_source_groups([TRANSITION])[0]
    assert group.fragments[0].metadata["vigencia_cita"] == TRANSITION.metadata["vigencia_cita"]


def test_agent_no_evidence_for_current_gap(monkeypatch):
    monkeypatch.setattr(agent, "vigencia_scope", lambda question: (NOW, tuple(MANAGED)))

    def must_not_invoke(*args, **kwargs):
        pytest.fail("Una cobertura conocida como ausente no debe lanzar una búsqueda")

    monkeypatch.setattr(agent, "get_ensemble_retriever", must_not_invoke)
    result = asyncio.run(
        agent.retrieve_forced_node({"question": "¿Qué regla rige hoy en 5.3.2.16?"})
    )
    assert result["sources"] == []
    assert "texto histórico" in result["documentary_answer"]


def test_agent_filters_snapshot_before_direct_selector(monkeypatch):
    monkeypatch.setattr(agent, "vigencia_scope", lambda question: (NOW, tuple(MANAGED)))

    class Index:
        snapshot_verified = True

    def selector(question, types, docs, k):
        assert docs == (NEW_66,)
        return list(docs)

    monkeypatch.setattr(agent, "select_verified_article_context", selector)
    result = asyncio.run(
        agent.retrieve_forced_node(
            {"question": "Regla de publicidad", "requested_doc_types": ["normativa"]},
            verify_docket=True,
            resolution_index=Index(),
            verified_documents=(OLD_171, NEW_66),
        )
    )
    assert result["sources"] == [NEW_66]


def test_combined_keeps_scope_disabled_with_cutoff(monkeypatch):
    monkeypatch.setattr(retriever, "VIGENCIA_FECHA_CORTE", "2026-12-21")
    monkeypatch.setattr(retriever, "bm25_documents", lambda: [Document(page_content="sin marca")])
    assert retriever.vigencia_scope("¿Qué regula la eólica costa afuera?") == (None, ())


def test_factory_rejects_unscoped_managed_collection_on_first_call(monkeypatch):
    monkeypatch.setattr(retriever, "_bm25_base", None)
    monkeypatch.setattr(retriever, "VIGENCIA_FECHA_CORTE", "2026-12-21")
    monkeypatch.setattr(retriever, "load_all_docs_from_chroma", lambda: MANAGED)
    with pytest.raises(ValueError, match="requiere un ámbito de vigencia"):
        retriever.get_ensemble_retriever()


@pytest.mark.parametrize("year", (2026, 2027))
def test_start_of_project_does_not_set_future_legal_regime(year):
    scope = scope_for_question(
        f"¿Qué obligaciones establece el artículo 5.3.1.11 para una concesión que inicia en {year}?",
        CUTOFF,
        MANAGED,
    )
    assert scope.start == scope.end == CUTOFF
    assert not scope.clarification
    instruction = temporal_instruction(scope)
    assert "normas actuales" in instruction
    assert "2026-12-21" not in instruction


@pytest.mark.parametrize(
    "expression", ("versión anterior", "antes de la reforma de 2023", "en el año 2022")
)
def test_historical_intent(expression):
    scope = scope_for_question(f"¿Qué decía el artículo 5.3.2.16 {expression}?", CUTOFF, MANAGED)
    assert scope.permits(TRANSITION)
    assert not scope.clarification


def test_followup_inherits_article_but_not_year_of_prior_question():
    current = "¿y en 2022?"
    state = {
        "question": current,
        "messages": [
            HumanMessage(content="¿Qué regla aplica al artículo 5.3.2.16 en 2026?"),
            AIMessage(content="Respuesta"),
            HumanMessage(content=current),
        ],
    }
    question = agent._temporal_question(state)
    scope = scope_for_question(question, CUTOFF, MANAGED)
    assert scope.start == 20220101
    assert scope.permits(TRANSITION)


@pytest.mark.parametrize(
    ("expression", "expected_day"),
    [
        ("antes de noviembre de 2023", 20231031),
        ("antes de la modificación de 2023", 20231121),
        ("antes de la Resolución 0846 de 2023", 20231121),
        ("antes de la Resolución DIMAR 846 de 2023", 20231121),
    ],
)
def test_before_known_temporal_boundary(expression, expected_day):
    previous = record("anterior", "5.3.1.10", 20190530, 20231122)
    previous.metadata["vigencia_acto"] = "Resolución DIMAR 0846 de 2023"
    replacement = record("actual", "5.3.1.10", 20231122, OPEN_END)
    scope = scope_for_question(
        f"¿Qué decía el artículo 5.3.1.10 {expression}?", CUTOFF, (previous, replacement)
    )
    assert scope.start == scope.end == expected_day
    assert scope.permits(previous) and not scope.permits(replacement)
    assert not scope.clarification


def test_unknown_change_act_requires_clarification():
    question = "¿Qué decía el artículo 5.3.2.16 antes de la Resolución 0892 de 2023?"
    assert scope_for_question(question, CUTOFF, MANAGED).clarification


def test_historical_question_without_article():
    scope = scope_for_question("¿Quién otorgaba la concesión en 2022?", CUTOFF, MANAGED)
    assert (scope.start, scope.end, scope.clarification) == (20220101, 20221231, None)


@pytest.mark.parametrize(
    "question",
    [
        "Un hotel tiene concesión desde antes de marzo de 2020. ¿Puede impedir el paso por la playa?",
        "Mi kiosco funciona en la playa desde antes de enero de 2022. ¿Qué permiso necesito?",
        "Presenté la solicitud de concesión antes de noviembre de 2023. ¿Quién decide ahora?",
        "Presenté la solicitud antes de noviembre de 2023. ¿Qué exige el artículo 5.3.1.10?",
        "¿Qué exige el artículo 5.3.1.10 si la concesión existe desde antes de noviembre de 2023?",
        "Mi concesión es de antes de marzo de 2020. ¿Quién decide el permiso?",
    ],
)
def test_past_fact_does_not_change_current_legal_date(question):
    scope = scope_for_question(question, CUTOFF, MANAGED)
    assert scope.start == scope.end == CUTOFF
    assert not scope.clarification and not scope.original
    assert not scope.permits(TRANSITION)
