"""Offline checks for optional citation observation at the generation boundary."""

from __future__ import annotations

import asyncio
import json
import logging
from copy import deepcopy
from types import SimpleNamespace

import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from starlette.types import Message

import rag.core.agent as agent
from rag.api import main
from rag.api.conversation_lock import ConversationLockRegistry
from rag.api.rate_limit import ConcurrencyBackpressure
from rag.api.schemas import QueryRequest
from rag.core.query_enricher import EnrichedQuery

QUESTION = "¿Qué disposición regula el PASAJE_OBSERVACION_PRIVADO?"
QUOTE = "CUERPO_OBSERVACION_PRIVADO: se respeta el acceso a la costa"
LINK = "https://observacion.example.invalid/enlace-privado"
ANSWER = (
    f"{'A' * 99}. Se transcribe: “{QUOTE}” [doc2]. "
    "Se lee: “Cita distinta” [doc2]. Se comprueba “Caso ambiguo” en el resultado [doc1]. "
    f"El término “etiqueta” se usa en el informe [doc1]. Véase [enlace]({LINK})."
)
USER = {"sub": "synthetic-observation-user"}
WAIT = 5.0
OBSERVED = {
    "citation_literal_status": "observed",
    "citation_literal_direct": "1",
    "citation_literal_unconfirmed": "2",
    "citation_literal_unconfirmed_mismatches": "1",
    "citation_literal_not_applicable": "1",
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _graph(monkeypatch, generate):
    docs = [
        Document(
            page_content=body,
            metadata={
                "chunk_id": f"obs-{index}",
                "source": source,
                "url": LINK,
                "doc_type": "normativa",
            },
        )
        for index, (body, source) in enumerate(
            [("Caso ambiguo en el cuerpo.", "a.md"), (QUOTE, "b.md"), ("Continuación.", "a.md")],
            start=1,
        )
    ]

    async def analyze(question, _history):
        return EnrichedQuery(
            route="in_scope",
            standalone_question=question,
            expanded_query=question,
            doc_types=["normativa"],
        )

    class Retriever:
        async def ainvoke(self, _query):
            return docs

    monkeypatch.setattr(agent, "LEGAL_RESOLUTION_PROVENANCE_PATH", None)
    monkeypatch.setattr(
        agent, "get_active_provider", lambda: SimpleNamespace(supports_system_role=True)
    )
    monkeypatch.setattr(agent, "enrich_query_async", analyze)
    monkeypatch.setattr(agent, "get_ensemble_retriever", lambda **_kwargs: Retriever())
    monkeypatch.setattr(agent, "get_generation_llm", lambda: RunnableLambda(generate))
    graph = agent.build_graph()
    monkeypatch.setattr(main, "_graph", graph)
    monkeypatch.setattr(main, "CONVERSATION_LOCKS", ConversationLockRegistry())
    monkeypatch.setattr(
        main, "backpressure", ConcurrencyBackpressure(mode="enforce", max_concurrent=1)
    )
    return graph, docs


async def _generate(_prompt):
    return AIMessage(content=ANSWER)


def _request() -> QueryRequest:
    return QueryRequest(question=QUESTION, k=3)


async def _read_stream(response, *, disconnect=None, first_token=None) -> list[str]:
    frames: list[bytes] = []

    async def receive() -> Message:
        if disconnect is None:
            await asyncio.Future()
        else:
            await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            body = message.get("body", b"")
            if first_token is not None and b'"type": "token"' in body:
                first_token.set()
                await asyncio.Future()
            frames.append(body)

    async with asyncio.timeout(WAIT):
        await response({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send)
    return [
        line[6:] for line in b"".join(frames).decode().splitlines() if line.startswith("data: ")
    ]


def _observation_logs(caplog) -> list[dict[str, str]]:
    messages = [
        record.getMessage()
        for record in caplog.records
        if "citation_literal_status=" in record.getMessage()
    ]
    assert all(message.startswith("stage=generate ") for message in messages)
    return [
        dict(field.split("=", 1) for field in line.split() if field.startswith("citation_literal_"))
        for line in messages
    ]


def _assert_resources_released(graph) -> None:
    assert main.backpressure.in_flight == 0
    assert main.ACTIVE_QUERIES.count == 0
    assert not main.CONVERSATION_LOCKS._entries
    assert not graph.checkpointer.storage


def _unexpected_observer(*_args, **_kwargs):
    pytest.fail("La generación no debía llamar al observador.")


@pytest.mark.anyio
async def test_observation_preserves_json_and_stream(monkeypatch, caplog):
    graph, docs = _graph(monkeypatch, _generate)
    original_docs = deepcopy([doc.model_dump() for doc in docs])
    baseline = None

    def fail_observation(*_args, **_kwargs):
        raise RuntimeError("EXCEPCION_OBSERVACION_PRIVADA")

    for mode in ("off", "on", "error"):
        monkeypatch.setattr(agent, "CITATION_LITERAL_OBSERVE", mode != "off")
        with monkeypatch.context() as override:
            if mode != "on":
                observer = _unexpected_observer if mode == "off" else fail_observation
                override.setattr(agent, "observe_citation_literals", observer)
            caplog.clear()
            with caplog.at_level(logging.INFO, logger="rag.observability"):
                response = await main.query(_request(), USER)
                frames = await _read_stream(await main.query_stream(_request(), USER))

        assert frames.count("[DONE]") == 1 and frames[-1] == "[DONE]"
        events = [json.loads(frame) for frame in frames[:-1]]
        assert {event["type"] for event in events} == {"status", "token", "sources"}
        chunks = [event["content"] for event in events if event["type"] == "token"]
        (source_event,) = [event for event in events if event["type"] == "sources"]
        assert response.answer == "".join(chunks) == ANSWER
        quote_start = ANSWER.index(QUOTE)
        assert quote_start < len(chunks[0]) < quote_start + len(QUOTE)
        assert source_event["query_route"] == response.query_route == "in_scope"
        sources = [source.model_dump() for source in response.sources]
        assert source_event["sources"] == sources
        fragments = [fragment for group in sources for fragment in group["fragments"]]
        assert [
            (f["index"], f["metadata"]["chunk_id"], f["metadata"]["url"]) for f in fragments
        ] == [(1, "obs-1", LINK), (3, "obs-3", LINK), (2, "obs-2", LINK)]
        snapshot = response.model_dump(), frames
        if baseline is None:
            baseline = snapshot
        else:
            assert snapshot == baseline

        expected = {
            "off": [],
            "on": [OBSERVED] * 2,
            "error": [{"citation_literal_status": "error"}] * 2,
        }
        assert _observation_logs(caplog) == expected[mode]
        for private in (
            QUESTION,
            QUOTE,
            LINK,
            "Cita distinta",
            "EXCEPCION_OBSERVACION_PRIVADA",
            "obs-2",
        ):
            assert private not in caplog.text
        assert [doc.model_dump() for doc in docs] == original_docs
        _assert_resources_released(graph)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("answer", "direct", "unconfirmed"),
    [
        pytest.param(f"Se lee: “{QUOTE}” [doc2], [doc1].", 0, 1, id="comma"),
        pytest.param(f"Se lee: “{QUOTE}” [doc2]; [doc1].", 0, 1, id="semicolon"),
        pytest.param(f"Se lee: “{QUOTE}” [doc2] y [doc1].", 0, 1, id="conjunction"),
        pytest.param(f"Se lee: “{QUOTE}” [doc2] e [doc1].", 0, 1, id="conjunction-e"),
        pytest.param(f"Se lee: “{QUOTE}” [doc2], y [doc1].", 0, 1, id="comma-and"),
        pytest.param(f"Se lee: “{QUOTE}” [doc2], [DOC02].", 0, 1, id="same-source-twice"),
        pytest.param(f"Se lee: “{QUOTE}” [doc2], [doc1](#detalle).", 1, 0, id="markdown-link"),
        pytest.param(
            f"Se lee: “{QUOTE}” [doc2], [doc1](#tema_(detalle)).",
            1,
            0,
            id="link-with-parentheses-next-to-citation",
        ),
        pytest.param(
            f"Se lee: “{QUOTE}” [doc2](#tema_(detalle)).",
            0,
            1,
            id="link-with-parentheses-alone",
        ),
        pytest.param(f"Se lee: “{QUOTE}” [doc2],\n- [doc1].", 1, 0, id="new-list-item"),
        pytest.param(f"Se lee: “{QUOTE}” [doc2], `[doc1]`.", 1, 0, id="inline-code"),
        pytest.param(
            f"Se lee: “{QUOTE}” [doc2]; se transcribe: “Caso ambiguo” [doc1].",
            2,
            0,
            id="separate-claims",
        ),
    ],
)
async def test_observation_distinguishes_citation_groups_in_both_channels(
    monkeypatch, caplog, answer, direct, unconfirmed
):
    async def generate(_prompt):
        return AIMessage(content=answer)

    graph, _ = _graph(monkeypatch, generate)
    monkeypatch.setattr(agent, "CITATION_LITERAL_OBSERVE", True)
    with caplog.at_level(logging.INFO, logger="rag.observability"):
        response = await main.query(_request(), USER)
        frames = await _read_stream(await main.query_stream(_request(), USER))

    assert frames[-1] == "[DONE]" and frames.count("[DONE]") == 1
    events = [json.loads(frame) for frame in frames[:-1]]
    assert (
        response.answer
        == "".join(event["content"] for event in events if event["type"] == "token")
        == answer
    )
    (source_event,) = [event for event in events if event["type"] == "sources"]
    assert source_event["sources"] == [source.model_dump() for source in response.sources]
    assert (
        _observation_logs(caplog)
        == [
            {
                "citation_literal_status": "observed",
                "citation_literal_direct": str(direct),
                "citation_literal_unconfirmed": str(unconfirmed),
                "citation_literal_unconfirmed_mismatches": "0",
                "citation_literal_not_applicable": "0",
            }
        ]
        * 2
    )
    _assert_resources_released(graph)


@pytest.mark.anyio
async def test_observation_skips_documentary_fallback_and_guard_rejections(monkeypatch, caplog):
    async def invalid_output(_prompt):
        return AIMessage(content="Se lee: “Cita inválida” [doc99].")

    _, docs = _graph(monkeypatch, invalid_output)
    monkeypatch.setattr(agent, "CITATION_LITERAL_OBSERVE", True)
    monkeypatch.setattr(agent, "observe_citation_literals", _unexpected_observer)
    with caplog.at_level(logging.INFO, logger="rag.observability"):
        documentary = await agent.generate_node(
            {"documentary_answer": "Respuesta documental [doc1]."}
        )
        no_evidence = await agent.generate_node({"sources": []})
        invalid = await main.query(_request(), USER)
        rejected_identity = await agent.generate_node(
            {
                "sources": docs,
                "question": QUESTION,
                "verified_docket": "12345678901234567890123",
                "verified_instance": "segunda instancia",
            }
        )

    assert documentary["messages"][0].content == "Respuesta documental [doc1]."
    assert no_evidence["messages"][0].content == agent._NO_EVIDENCE_RESPONSE
    assert invalid.answer == agent._INVALID_CITATIONS_RESPONSE
    assert invalid.sources
    assert rejected_identity["messages"][0].content == agent._INVALID_CITATIONS_RESPONSE
    assert rejected_identity["sources"] == []
    assert not _observation_logs(caplog)


@pytest.mark.anyio
@pytest.mark.parametrize("after_generation", [False, True])
async def test_sse_disconnect_releases_capacity(monkeypatch, caplog, after_generation):
    blocked = asyncio.Event()
    disconnect = asyncio.Event()
    cancelled = asyncio.Event()
    generations = 0

    async def generate(prompt):
        nonlocal generations
        generations += 1
        if generations == 1 and not after_generation:
            blocked.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
        return await _generate(prompt)

    graph, _ = _graph(monkeypatch, generate)
    monkeypatch.setattr(agent, "CITATION_LITERAL_OBSERVE", True)
    with caplog.at_level(logging.INFO, logger="rag.observability"):
        response = await main.query_stream(_request(), USER)
        first = asyncio.create_task(
            _read_stream(
                response, disconnect=disconnect, first_token=blocked if after_generation else None
            )
        )
        try:
            await asyncio.wait_for(blocked.wait(), WAIT)
            assert main.backpressure.in_flight == 1
            assert len(main.CONVERSATION_LOCKS._entries) == 1
            assert main.ACTIVE_QUERIES.count == 1
            disconnect.set()
            frames = await asyncio.wait_for(first, WAIT)
        finally:
            if not first.done():
                first.cancel()
            await asyncio.gather(first, return_exceptions=True)

        assert "[DONE]" not in frames
        assert cancelled.is_set() is (not after_generation)
        assert _observation_logs(caplog) == ([OBSERVED] if after_generation else [])
        _assert_resources_released(graph)

        again = await _read_stream(await main.query_stream(_request(), USER))
        assert again[-1] == "[DONE]"
        assert _observation_logs(caplog) == [OBSERVED] * (2 if after_generation else 1)
        _assert_resources_released(graph)
