"""Elegibilidad temporal de las versiones acreditadas del Gold normativo."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from langchain_core.documents import Document

CONTROL = "vigencia_controlada"
START = "vigencia_inicio_num"
END = "vigencia_fin_exclusivo_num"
OPEN_END = 100000000

_MONTHS = (
    "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre"
).split()
_MONTH_PATTERN = "|".join(_MONTHS)
_EXPLICIT_DATE = re.compile(
    rf"\b(?:en el ano|en|al|el|a fecha de)\s+(?:(\d{{1,2}}) de )?"
    rf"(?:(?:({_MONTH_PATTERN}) de )?((?:19|20)\d{{2}}))(?:-(\d{{2}})-(\d{{2}}))?\b"
)
_ARTICLE = re.compile(r"\barticulo\s+(\d+(?:\.\d+)*)(?!\d|\.\d)|\b(5\.\d+(?:\.\d+){2,})\b")
_FOLLOWUP_DATE = re.compile(r"^[¿? ]*(?:y +|para +)?(?:en |a fecha de |al )")


def parse_cutoff(value: str) -> int:
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("RAG_VIGENCIA_FECHA_CORTE requiere una fecha ISO AAAA-MM-DD")
    return parsed.year * 10000 + parsed.month * 100 + parsed.day


def validate_temporal_metadata(docs: Iterable[Document], cutoff: int | None) -> None:
    for doc in docs:
        meta = doc.metadata
        if CONTROL not in meta:
            continue
        start, end = meta.get(START), meta.get(END)
        if (
            meta[CONTROL] is not True
            or cutoff is None
            or type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= OPEN_END
        ):
            raise ValueError("Colección de vigencia sin fecha de corte o con intervalo inválido")


def _normalize(value: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", value.lower()) if not unicodedata.combining(c)
    )


@dataclass(frozen=True)
class TemporalScope:
    cutoff: int

    def permits(self, doc: Document) -> bool:
        meta = doc.metadata
        return meta.get(CONTROL) is not True or meta[START] <= self.cutoff < meta[END]

    def where(self) -> dict[str, Any]:
        eligible = {"$and": [{START: {"$lte": self.cutoff}}, {END: {"$gt": self.cutoff}}]}
        return {"$or": [{CONTROL: {"$ne": True}}, eligible]}


def question_with_temporal_reference(question: str, previous_question: str) -> str:
    """Solo hereda el artículo en un seguimiento que aporta una fecha."""
    current = _normalize(question)
    if (
        not _FOLLOWUP_DATE.search(current)
        or not _EXPLICIT_DATE.search(current)
        or _ARTICLE.search(current)
    ):
        return question
    articles = {a or b for a, b in _ARTICLE.findall(_normalize(previous_question))}
    if len(articles) != 1:
        return question
    return f"{question} (artículo {next(iter(articles))})"


def temporal_instruction(scope: TemporalScope) -> str:
    return (
        "\nLa pregunta se responde con las normas actuales. Si la pregunta menciona "
        "una fecha pasada o se refiere de otro modo al pasado (antes de una norma o "
        "reforma, un texto anterior o un verbo en pasado sobre la regla), explica al "
        "comienzo que la respuesta describe el régimen actual y no presentes el texto "
        "actual como la regla que regía entonces. Si los fragmentos no contienen la "
        "regla preguntada, dilo."
    )


def current_evidence_gap(
    question: str, scope: TemporalScope, managed_docs: Iterable[Document]
) -> str | None:
    """Identifica únicamente las brechas documentadas en el inventario."""
    if not managed_docs:
        return None
    text = _normalize(question)
    if "eolica costa afuera" in text and not any(
        doc.metadata.get("vigencia_grupo") == "eolica-costa-afuera" and scope.permits(doc)
        for doc in managed_docs
    ):
        return (
            "La colección no acredita el procedimiento aplicable a la energía eólica costa afuera."
        )
    if "5.3.2.16" in text and not any(
        doc.metadata.get("articulo") == "5.3.2.16" and scope.permits(doc) for doc in managed_docs
    ):
        return (
            "El artículo 5.3.2.16 del REMAC está derogado. "
            "No acredita una regla de transición aplicable para esa consulta."
        )
    return None
