"""Pruebas sin conexión para seguimientos de una búsqueda admitida."""

from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableLambda

from rag.core import agent, query_enricher
from rag.core.domain_scope import EnrichedQuery, _apply_domain_guard, clarification_reason

PRIOR = "¿Puedo alquilar catamaranes en el litoral?"
PLACE = "En Nuquí."
FOLLOWUP = "¿Puedo alquilar catamaranes en el litoral de Nuquí?"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _analysis(standalone, *, route="needs_clarification", doc_types=()):
    return EnrichedQuery(
        route=route,
        standalone_question=standalone,
        expanded_query="Frase expandida del modelo",
        doc_types=list(doc_types),
    )


@pytest.mark.parametrize(
    ("reply", "standalone", "route", "doc_types", "expected_docs"),
    [
        (PLACE, FOLLOWUP, "needs_clarification", [], ["jurisprudencia", "normativa"]),
        (
            "Soy guía turística.",
            "Como guia turistica, ¿puedo alquilar catamaranes en el litoral?",
            "conversation",
            [],
            ["jurisprudencia", "normativa"],
        ),
        (
            "A las 06:20.",
            "¿Puedo alquilar catamaranes a las 06:20 en el litoral?",
            "needs_clarification",
            [],
            ["jurisprudencia", "normativa"],
        ),
    ],
)
def test_admitted_followup_preserves_model_rewrite(
    reply, standalone, route, doc_types, expected_docs
):
    raw = _analysis(standalone, route=route, doc_types=doc_types)
    guarded = _apply_domain_guard(raw, reply, "", accepted_search=PRIOR)

    assert guarded.route == "in_scope"
    assert guarded.resolved_followup
    assert guarded.standalone_question == raw.standalone_question
    assert guarded.expanded_query == raw.expanded_query
    assert guarded.doc_types == expected_docs


@pytest.mark.parametrize(
    ("accepted", "reply", "standalone", "route"),
    [
        pytest.param(None, PLACE, FOLLOWUP, "needs_clarification", id="no-admitted-search"),
        pytest.param(
            PRIOR,
            PLACE,
            "¿Puedo alquilar motocicletas junto al litoral de Nuquí?",
            "needs_clarification",
            id="lost-activity",
        ),
        pytest.param(
            PRIOR,
            "A las 06:20.",
            "¿Puedo alquilar catamaranes a las 06:25 en el litoral?",
            "needs_clarification",
            id="changed-time",
        ),
        pytest.param(
            PRIOR,
            "Soy guía turística.",
            "¿Puedo alquilar catamaranes como guía turística?",
            "needs_clarification",
            id="no-coastal-signal",
        ),
        pytest.param(
            PRIOR,
            "¿Y con ese plan?",
            "¿Con ese plan puedo alquilar catamaranes en el litoral?",
            "needs_clarification",
            id="unidentified-plan",
        ),
        pytest.param(
            PRIOR,
            "Cambiando de tema, en Nuquí.",
            "Cambiando de tema, ¿puedo alquilar catamaranes en el litoral de Nuquí?",
            "conversation",
            id="topic-switch",
        ),
        pytest.param(
            PRIOR,
            "¿Cómo saco una cita para renovar mi pasaporte?",
            FOLLOWUP,
            "conversation",
            id="off-topic",
        ),
        pytest.param(PRIOR, "¿Qué puedes hacer, Atlas?", FOLLOWUP, "conversation", id="meta"),
        pytest.param(PRIOR, PLACE, FOLLOWUP, "out_of_scope", id="model-rejected"),
    ],
)
def test_admission_requires_actual_continuity(accepted, reply, standalone, route):
    history = f"Usuario: {PRIOR}\nAsistente: ¿En qué lugar?"
    guarded = _apply_domain_guard(
        _analysis(standalone, route=route), reply, history, accepted_search=accepted
    )

    assert not guarded.resolved_followup
    assert guarded.route != "in_scope"


def test_previous_search_does_not_supply_missing_notification_date():
    prior = "¿Qué plazo tengo para retirar una tarima de la playa?"
    reply = "¿Qué día vence si no sé la fecha de notificación del requerimiento?"
    standalone = (
        "¿Qué día vence el plazo para retirar una tarima de la playa "
        "si no sé la fecha de notificación del requerimiento?"
    )
    assert clarification_reason(standalone) == "start_date"
    guarded = _apply_domain_guard(_analysis(standalone), reply, "", accepted_search=prior)

    assert guarded.route == "needs_clarification"
    assert not guarded.resolved_followup


@pytest.mark.anyio
async def test_graph_only_promotes_in_thread_that_accepted_search(monkeypatch):
    searches = []

    async def retrieve(state, **kwargs):
        searches.append(state["standalone_question"])
        return {"sources": []}

    async def generate(state):
        return {"messages": [AIMessage(content="Aquí va la orientación.")]}

    def analyze(prompt):
        if PLACE in prompt.to_messages()[-1].content:
            return _analysis(FOLLOWUP)
        return _analysis(PRIOR, route="in_scope", doc_types=["normativa"])

    monkeypatch.setattr(agent, "LEGAL_RESOLUTION_PROVENANCE_PATH", None)
    monkeypatch.setattr(agent, "vigencia_scope", lambda: (None, None))
    monkeypatch.setattr(agent, "retrieve_forced_node", retrieve)
    monkeypatch.setattr(agent, "generate_node", generate)
    monkeypatch.setattr(query_enricher, "ENRICHMENT_ENABLED", True)
    monkeypatch.setattr(
        query_enricher,
        "get_active_provider",
        lambda: SimpleNamespace(supports_system_role=True, supports_structured_output=True),
    )
    monkeypatch.setattr(
        query_enricher,
        "get_enrichment_llm",
        lambda: SimpleNamespace(with_structured_output=lambda _schema: RunnableLambda(analyze)),
    )
    graph = agent.build_graph()
    same_thread = {"configurable": {"thread_id": "continua"}}
    other_thread = {"configurable": {"thread_id": "diferente"}}

    first = await graph.ainvoke(
        {"question": PRIOR, "messages": [HumanMessage(content=PRIOR)]}, same_thread
    )
    assert first["accepted_search"] == PRIOR
    second = await graph.ainvoke(
        {"question": PLACE, "messages": [HumanMessage(content=PLACE)]}, same_thread
    )
    isolated = await graph.ainvoke(
        {
            "question": PLACE,
            "messages": [
                HumanMessage(content=PRIOR),
                AIMessage(content="¿En qué lugar?"),
                HumanMessage(content=PLACE),
            ],
        },
        other_thread,
    )

    assert second["query_route"] == "in_scope"
    assert second["clarification_reason"] is None
    assert second["accepted_search"] == FOLLOWUP
    assert isolated["query_route"] == "needs_clarification"
    assert not isolated.get("accepted_search")
    assert searches == [PRIOR, FOLLOWUP]
