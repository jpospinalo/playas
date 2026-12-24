"""Banco de preguntas con fecha; los registros imitan los intervalos de la r5."""

import asyncio
import json
from datetime import date
from pathlib import Path

import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableLambda

from rag.core import agent, vigencia
from rag.core.vigencia import CONTROL, END, OPEN_END, START, TemporalScope, scope_for_question

CUTOFF = 20261221
BANCO = json.loads(Path(__file__).with_name("vigencia_banco.json").read_text(encoding="utf-8"))


def _record(article, start, end, act, related=None):
    metadata = {
        "articulo": article,
        "vigencia_acto": act,
        "doc_type": "normativa",
        CONTROL: True,
        START: start,
        END: end,
    }
    if related:
        metadata["vigencia_articulo_relacionado"] = related
    return Document(page_content=f"{article}:{start}", metadata=metadata)


R0846 = "Resolución DIMAR 0846 de 2023"
MANAGED = (
    *(
        _record(article, start, end, R0846)
        for article in ("5.3.1.10", "5.3.1.11", "5.3.2.15")
        for start, end in ((20190530, 20231122), (20231122, OPEN_END))
    ),
    _record("5.3.2.16", 20190530, 20231122, R0846),
    _record("171", 19840918, 20191122, "Decreto Ley 2106 de 2019"),
    _record("66", 20191122, OPEN_END, "Decreto Ley 2106 de 2019", related="171"),
    _record("5.3.3.5", 20260209, OPEN_END, "Resolución DIMAR 0078 de 2026"),
    _record("5.3.6.17", 20210408, OPEN_END, "Resolución DIMAR 0240 de 2021"),
    _record("5.3.10.1", 20201202, 20230207, "Resolución DIMAR 0047 de 2023"),
)


def _outcome(scope):
    if scope.clarification:
        return "aclara"
    if scope.original:
        return "original"
    if scope.start == scope.end == scope.cutoff:
        return "aviso" if getattr(scope, "notice", None) == vigencia.UNDATED_PAST else "hoy"
    return "/".join(date.fromisoformat(f"{d:08d}").isoformat() for d in (scope.start, scope.end))


def _versions(scope, article):
    found = {
        "viejo" if doc.metadata[END] < OPEN_END else "nuevo"
        for doc in MANAGED
        if article in (doc.metadata["articulo"], doc.metadata.get("vigencia_articulo_relacionado"))
        and scope.permits(doc)
    }
    return "+".join(sorted(found)) or "ninguno"


def _conversation(questions):
    """Reproduce el historial: cada turno anterior con la respuesta que daría el filtro."""
    messages = []
    for index, question in enumerate(questions):
        messages.append(HumanMessage(content=question))
        temporal = agent._temporal_question({"question": question, "messages": list(messages)})
        if index < len(questions) - 1:
            scope = scope_for_question(temporal, CUTOFF, MANAGED)
            messages.append(AIMessage(content=scope.clarification or "Respuesta [doc1]"))
    return temporal


@pytest.mark.parametrize("case", BANCO, ids=[f"{c['grupo']}-{c['pregunta']}" for c in BANCO])
def test_question_bank(case):
    question = _conversation([*case.get("historial", []), case["pregunta"]])
    scope = scope_for_question(question, CUTOFF, MANAGED)
    assert _outcome(scope) == case["esperado"]
    if "articulo" in case:
        assert _versions(scope, case["articulo"]) == case["version"]


@pytest.mark.parametrize(
    ("question", "warns_coverage"),
    [
        ("¿Qué regía en 2005 sobre los comités locales de playas?", True),
        ("¿Qué decía la Ley 1 de 1991 sobre puertos?", False),
    ],
)
def test_instruction_reaches_model_without_controlled_fragments(
    monkeypatch, question, warns_coverage
):
    prompts = []

    def model(prompt):
        prompts.append(prompt.to_string())
        return "Respuesta [doc1]"

    scope = scope_for_question(question, CUTOFF, MANAGED)
    monkeypatch.setattr(agent, "vigencia_scope", lambda _: (scope, MANAGED))
    monkeypatch.setattr(agent, "get_generation_llm", lambda: RunnableLambda(model))
    monkeypatch.setattr(agent, "_get_fallback_prompt", lambda: agent.PROMPT_WITH_SYSTEM)
    legacy = Document(page_content="Comités locales.", metadata={"doc_type": "normativa"})
    asyncio.run(
        agent.generate_node(
            {
                "question": question,
                "messages": [HumanMessage(content=question)],
                "sources": [legacy],
            }
        )
    )
    assert ("no tiene vigencia verificada" in prompts[0]) is warns_coverage
    assert "pasado" in prompts[0] or "Referencia temporal" in prompts[0]


def test_plain_current_question_keeps_the_current_instruction():
    scope = scope_for_question("¿Qué exige el artículo 5.3.1.10?", CUTOFF, MANAGED)
    assert scope == TemporalScope(CUTOFF, CUTOFF, CUTOFF, articles=scope.articles)


@pytest.mark.parametrize(
    "question",
    [
        "Obtuve mi concesión en 2015. ¿Qué póliza exige el artículo 5.3.2.15?",
        "¿Cuál es la norma para kioscos? Me refiero a 2019.",
        "Con el censo de 2018 en la mano, ¿qué exige el artículo 5.3.1.10?",
        "Según la norma vigente en 2022, ¿qué debo presentar?",
    ],
)
def test_unused_date_is_never_dropped_in_silence(question):
    scope = scope_for_question(question, CUTOFF, MANAGED)
    assert scope.start == scope.end == CUTOFF
    assert scope.notice == vigencia.FACT_DATE


@pytest.mark.parametrize(
    "question", ["¿Qué exige un proyecto en 2027?", "Busco sentencias de 2015"]
)
def test_future_or_case_law_year_offers_no_past_rule(question):
    assert scope_for_question(question, CUTOFF, MANAGED).notice is None


def test_mixed_evidence_warns_about_unverified_rules():
    scope = scope_for_question("¿Qué regía en 2022 para marinas?", CUTOFF, MANAGED)
    assert "Parte de las normas" in vigencia.temporal_instruction(scope, partial=True)
    assert "Parte de las normas" not in vigencia.temporal_instruction(scope)
