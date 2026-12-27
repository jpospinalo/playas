"""La evaluación recupera con el mismo corte de vigencia que producción.

``get_ensemble_retriever`` rechaza una colección con versiones controladas si no
recibe ``vigencia``; los runners de recuperación deben pasarle el ámbito de
``vigencia_scope()``, como hace el agente. Sin Chroma ni Ollama.
"""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.documents import Document
from pydantic import BaseModel

from evaluation import metricas_sin_llm, retrieval_baseline
from rag import config
from rag.core import retriever
from rag.core.vigencia import TemporalScope, parse_cutoff

_SCOPE = TemporalScope(parse_cutoff("2026-12-21"))
_CASO = {
    "id": "caso-1",
    "tipo": "directa",
    "revisado": "sí",
    "pregunta": "¿Qué plazo tiene la concesión?",
    "respuesta": "",
    "ubicacion_evidencia": "",
    "documentos_esperados": ["decreto-2324-de-1984"],
}


class _Retriever(BaseModel):
    def invoke(self, _consulta: str) -> list[Document]:
        return [Document(page_content="texto", metadata={"title": "decreto-2324-de-1984"})]


@pytest.mark.parametrize(
    "medir",
    [
        lambda: retrieval_baseline.run([_CASO]),
        lambda: metricas_sin_llm.correr_recuperacion([_CASO]),
    ],
    ids=["retrieval_baseline", "metricas_sin_llm"],
)
def test_los_retrievers_de_la_evaluacion_reciben_la_vigencia(monkeypatch, medir):
    recibidos: list[Any] = []

    def fabrica(**kwargs: Any) -> _Retriever:
        recibidos.append(kwargs.get("vigencia"))
        return _Retriever()

    monkeypatch.setattr(retriever, "init_retrievers", lambda: None)
    monkeypatch.setattr(retriever, "vigencia_scope", lambda: (_SCOPE, ()))
    monkeypatch.setattr(retriever, "get_ensemble_retriever", fabrica)
    medir()
    assert recibidos == [_SCOPE, _SCOPE]


def test_el_reporte_registra_el_corte_usado(monkeypatch):
    monkeypatch.setattr(config, "VIGENCIA_FECHA_CORTE", "2026-12-21")
    reporte = metricas_sin_llm.configuracion_corpus()
    assert reporte["recuperacion"]["vigencia"] == "2026-12-21"
