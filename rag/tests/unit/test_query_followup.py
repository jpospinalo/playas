"""Continuidad de la consulta con sustitutos locales del modelo."""

from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableLambda

from rag.core import agent, query_enricher
from rag.core.domain_scope import EnrichedQuery, _apply_domain_guard

_ACTIVITY = "¿Puedo instalar un parasol plegable en la playa?"
_LOCATION = "En Puerto Colombia."
_COMPLETE = "¿Puedo instalar un parasol plegable en la playa de Puerto Colombia?"
_HISTORY = f"Usuario: {_ACTIVITY}\nAsistente: ¿En qué municipio quieres instalarlo?"


def _analysis(standalone: str, expanded: str | None = None) -> EnrichedQuery:
    return EnrichedQuery(
        route="in_scope",
        standalone_question=standalone,
        expanded_query=expanded or standalone,
        doc_types=["normativa"],
    )


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("prior", "reply", "rewritten", "topic"),
    [
        pytest.param(_ACTIVITY, _LOCATION, _COMPLETE, "parasol plegable", id="location"),
        pytest.param(
            "¿Qué autorización hace falta para guiar inmersiones junto al litoral?",
            "Soy instructora de buceo.",
            "Como instructora de buceo, ¿qué autorización hace falta para guiar inmersiones junto al litoral?",
            "inmersiones",
            id="occupation",
        ),
        pytest.param(
            "¿Qué horario rige para nadar en la playa de Salgar?",
            "A las 06:30.",
            "¿El horario de la playa de Salgar permite nadar a las 06:30?",
            "nadar",
            id="time",
        ),
        pytest.param(
            "¿Hay restricciones para nadar al anochecer en la playa?",
            "En San Antero, desde las 7 p. m.",
            "¿Hay restricciones para nadar al anochecer desde las 7 pm en la playa de San Antero?",
            "nadar",
            id="location-and-time",
        ),
        pytest.param(
            _ACTIVITY,
            "Cambiando de tema, ¿quién autoriza dragar una dársena en el litoral?",
            "¿Quién autoriza dragar una dársena en el litoral?",
            "dragar una dársena",
            id="new-topic-in-scope",
        ),
    ],
)
async def test_contextual_rewrite_reaches_search(
    monkeypatch: pytest.MonkeyPatch, prior: str, reply: str, rewritten: str, topic: str
) -> None:
    expected = _analysis(rewritten)

    def analyze(prompt):
        messages = prompt.to_messages()
        instructions = messages[0].content
        assert "turno anterior" in instructions
        assert "lugar, oficio u hora" in instructions
        assert "cambia de tema" in instructions
        body = messages[-1].content
        assert body.index("`standalone_question`") < body.index("`route`")
        assert "clasifica la pregunta autosuficiente" in body
        assert prior in body and reply in body
        return expected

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
    monkeypatch.setattr(agent, "vigencia_scope", lambda: (None, None))
    state = {
        "question": reply,
        "messages": [
            HumanMessage(content=prior),
            AIMessage(content="¿Puedes precisar el dato que falta?"),
            HumanMessage(content=reply),
        ],
    }

    result = await agent.enrich_query_node(state)

    assert result["query_route"] == "in_scope"
    assert result["clarification_reason"] is None
    assert result["standalone_question"] == rewritten
    assert result["enriched_query"] == rewritten
    assert topic in agent._compose_retrieval_query({**state, **result})
    if reply.startswith("Cambiando"):
        assert "parasol" not in result["enriched_query"]


@pytest.mark.parametrize(
    ("history", "reply", "standalone", "expanded"),
    [
        pytest.param("", _LOCATION, _COMPLETE, _COMPLETE, id="place-without-antecedent"),
        pytest.param(
            "Asistente: ¿Quieres instalar un parasol plegable en la playa?",
            _LOCATION,
            _COMPLETE,
            _COMPLETE,
            id="assistant-only-antecedent",
        ),
        pytest.param(
            _HISTORY
            + "\nUsuario: ¿Cómo se cambia la rueda de una bicicleta?\nAsistente: Depende del modelo.",
            _LOCATION,
            _COMPLETE,
            _COMPLETE,
            id="stale-activity-after-switch",
        ),
        pytest.param(
            _HISTORY.replace("Usuario:", "Usuario (truncado):"),
            _LOCATION,
            _COMPLETE,
            _COMPLETE,
            id="truncated-antecedent",
        ),
        pytest.param(
            "Usuario: Un particular instaló una barrera que bloquea el acceso a la playa.\n"
            "Asistente: ¿En qué municipio ocurrió el bloqueo?",
            "En la playa.",
            _COMPLETE,
            _COMPLETE,
            id="vague-place-after-access-clarification",
        ),
        pytest.param(
            _HISTORY,
            _LOCATION,
            _COMPLETE,
            "Parasol plegable en una playa.",
            id="place-lost-in-query",
        ),
        pytest.param(
            _HISTORY,
            _LOCATION,
            "Playa en Puerto Colombia.",
            _COMPLETE,
            id="activity-missing-from-standalone",
        ),
        pytest.param(
            _HISTORY,
            _LOCATION,
            "¿Puedo vender mercancía en una playa de Puerto Colombia?",
            "¿Puedo vender mercancía en una playa de Puerto Colombia?",
            id="invented-activity",
        ),
    ],
)
def test_ambiguous_or_ungrounded_location_still_needs_clarification(
    history: str, reply: str, standalone: str, expanded: str
) -> None:
    result = _apply_domain_guard(_analysis(standalone, expanded), reply, history)

    assert result.route == "needs_clarification"
    assert result.doc_types == []


def test_model_schema_requests_rewrite_before_route() -> None:
    assert list(EnrichedQuery.model_json_schema()["properties"]) == [
        "standalone_question",
        "route",
        "expanded_query",
        "doc_types",
    ]


def test_location_guard_uses_activity_in_standalone_without_accents() -> None:
    history = (
        "Usuario: Necesito permiso para una pérgola en la playa.\n"
        "Asistente: ¿En qué lugar quieres ponerla?"
    )
    rewritten = _analysis(
        "¿Está permitida una pergola en la playa de Bahia Solano?",
        "Bahía Solano playa estructura desmontable autorización",
    )

    assert _apply_domain_guard(rewritten, "En Bahía Solano.", history) == rewritten


def test_new_off_topic_question_cannot_inherit_the_coastal_topic() -> None:
    reply = "¿Me recomiendas un hotel para el fin de semana en Cali?"
    result = _apply_domain_guard(_analysis(_COMPLETE), reply, _HISTORY)

    assert result.route == "out_of_scope"
    assert result.standalone_question == reply
    assert result.doc_types == []


def test_explicit_change_of_legal_topic_does_not_inherit_coast() -> None:
    reply = "Cambiando de tema, ¿qué licencia necesito para abrir una relojería?"
    rejected = EnrichedQuery(route="out_of_scope", standalone_question=reply, expanded_query=reply)

    assert _apply_domain_guard(rejected, reply, _HISTORY) == rejected


def test_existing_blocked_access_flow_keeps_its_authoritative_location_rule() -> None:
    first = "Un particular instaló una barrera y bloqueó el acceso a la playa."
    location = "Es en Palomino."
    history = f"Usuario: {first}\nAsistente: ¿En qué municipio ocurrió el bloqueo?"
    eager = _analysis(first)

    assert _apply_domain_guard(eager, first, "").route == "needs_clarification"
    resolved = _apply_domain_guard(eager, location, history)
    assert resolved.route == "in_scope"
    assert first in resolved.standalone_question and location in resolved.standalone_question
