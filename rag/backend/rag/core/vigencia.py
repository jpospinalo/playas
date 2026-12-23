"""Elegibilidad temporal de las versiones acreditadas del Gold normativo."""

from __future__ import annotations

import re
import unicodedata
from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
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
_ORIGINAL = re.compile(
    r"\b(?:(?:texto|redaccion|version) (?:original|anterior)|antes de la reforma de (?:19|20)\d{2})\b"
)
_BEFORE_MONTH = re.compile(
    rf"\b(?P<since>desde\s+)?antes de\s+({_MONTH_PATTERN}) de ((?:19|20)\d{{2}})\b"
)
_BEFORE_CHANGE = re.compile(
    r"\bantes de (?:la )?(?:modificacion|reforma|resolucion(?: dimar)?\s+(\d+))"
    r" de ((?:19|20)\d{2})\b"
)
_FOLLOWUP_DATE = re.compile(r"^[¿? ]*(?:y +|para +)?(?:en |a fecha de |al )")
_HISTORICAL = re.compile(
    r"\b(?:que decia|que preveia|describia|aplicaba|regia|otorgaban?|antes de la reforma)\b"
)
_CURRENT = re.compile(r"\b(?:hoy|ahora|actualmente|regla actual|vigente hoy)\b")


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
    start: int
    end: int
    original: bool = False
    clarification: str | None = None
    articles: tuple[str, ...] = ()

    def permits(self, doc: Document) -> bool:
        meta = doc.metadata
        if meta.get(CONTROL) is not True:
            return True
        if self.original:
            return meta[END] <= self.cutoff and (
                not self.articles
                or meta.get("articulo") in self.articles
                or meta.get("vigencia_articulo_relacionado") in self.articles
            )
        return meta[START] <= self.start and self.end < meta[END]

    def where(self) -> dict[str, Any]:
        if self.original:
            eligible: dict[str, Any] = {END: {"$lte": self.cutoff}}
            if self.articles:
                articles = {"$in": list(self.articles)}
                eligible = {
                    "$and": [
                        eligible,
                        {
                            "$or": [
                                {"articulo": articles},
                                {"vigencia_articulo_relacionado": articles},
                            ]
                        },
                    ]
                }
        else:
            eligible = {"$and": [{START: {"$lte": self.start}}, {END: {"$gt": self.end}}]}
        return {"$or": [{CONTROL: {"$ne": True}}, eligible]}


def _matches_article(meta: dict[str, Any], articles: set[str]) -> bool:
    return (
        str(meta.get("articulo")) in articles
        or meta.get("vigencia_articulo_relacionado") in articles
    )


def _before_change_scope(
    match: re.Match[str], articles: set[str], cutoff: int, managed_docs: Iterable[Document]
) -> TemporalScope | None:
    number, year = match.groups()
    if not articles:
        return None
    act = re.compile(rf"\bresolucion(?: dimar)? 0*{int(number)} de {year}\b") if number else None
    boundaries = {
        doc.metadata[END]
        for doc in managed_docs
        if _matches_article(doc.metadata, articles)
        and doc.metadata[END] // 10000 == int(year)
        and doc.metadata[END] <= cutoff
        and (act is None or act.search(_normalize(doc.metadata.get("vigencia_acto", ""))))
    }
    if len(boundaries) != 1:
        return TemporalScope(
            cutoff,
            cutoff,
            cutoff,
            clarification="¿Puedes indicar la fecha o el acto que modificó la disposición?",
        )
    boundary = date.fromisoformat(f"{boundaries.pop():08d}")
    day = parse_cutoff((boundary - timedelta(days=1)).isoformat())
    return TemporalScope(cutoff, day, day)


def scope_for_question(
    question: str, cutoff: int, managed_docs: Iterable[Document]
) -> TemporalScope:
    """Detecta una fecha consultada, separada del año que identifica un acto."""
    text = _normalize(question)
    if _CURRENT.search(text) and not _ORIGINAL.search(text):
        return TemporalScope(cutoff, cutoff, cutoff)
    articles = {a or b for a, b in _ARTICLE.findall(text)}
    # Una fecha en el relato previo a la pregunta describe un antecedente.
    # Solo fija el período si la propia pregunta la usa como referencia jurídica.
    request = text.rsplit("¿", 1)[-1]
    before_month = _BEFORE_MONTH.search(request)
    if (
        before_month is not None
        and before_month["since"] is None
        and (_ARTICLE.search(request) or _HISTORICAL.search(request) or _ORIGINAL.search(request))
    ):
        _, month, year = before_month.groups()
        first = date(int(year), _MONTHS.index(month) + 1, 1)
        previous_day = min(cutoff, parse_cutoff((first - timedelta(days=1)).isoformat()))
        return TemporalScope(cutoff, previous_day, previous_day)
    if (change := _BEFORE_CHANGE.search(text)) and not re.search(
        r"\b(?:texto|redaccion|version) original\b", text
    ):
        if scope := _before_change_scope(change, articles, cutoff, managed_docs):
            return scope
    match = _EXPLICIT_DATE.search(text)
    if match and (articles or _HISTORICAL.search(text) or _ORIGINAL.search(text)):
        day, month, year, iso_month, iso_day = match.groups()
        y = int(year)
        m = int(iso_month) if iso_month else _MONTHS.index(month) + 1 if month else None
        d = int(iso_day or day) if iso_day or day else None
        try:
            first = date(y, m or 1, d or 1)
            if d:
                last = first
            elif m:
                last = date(y, m, monthrange(y, m)[1])
            else:
                last = date(y, 12, 31)
        except ValueError:
            return TemporalScope(
                cutoff,
                cutoff,
                cutoff,
                clarification="¿Cuál es la fecha exacta que quieres consultar?",
            )
        start, end = parse_cutoff(first.isoformat()), parse_cutoff(last.isoformat())
        if start > cutoff or (end > cutoff and not _HISTORICAL.search(text)):
            return TemporalScope(cutoff, cutoff, cutoff)
        end = min(end, cutoff)
        for doc in managed_docs:
            meta = doc.metadata
            if _matches_article(meta, articles):
                if start < meta[END] <= end or start < meta[START] <= end:
                    return TemporalScope(
                        cutoff,
                        start,
                        end,
                        clarification="¿En qué fecha ocurrió el trámite? La versión de la disposición cambió durante ese período.",
                    )
        return TemporalScope(cutoff, start, end)
    return TemporalScope(
        cutoff,
        cutoff,
        cutoff,
        original=bool(_ORIGINAL.search(text)),
        articles=tuple(sorted(articles)),
    )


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
    if not scope.original and scope.start == scope.end == scope.cutoff:
        return (
            "\nLa pregunta se responde con las normas actuales. El sistema ya retiró los "
            "textos que consta que fueron derogados o sustituidos. No declares insuficiente "
            "la evidencia solo porque un fragmento no confirme su vigencia en una fecha, y no "
            "menciones la fecha de corte. Si los fragmentos no contienen la regla preguntada, dilo."
        )

    def iso(value: int) -> str:
        digits = str(value)
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:]}"

    if scope.original:
        request = f"versión histórica solicitada, con corte documental {iso(scope.cutoff)}"
    elif scope.start == scope.end:
        request = f"fecha consultada {iso(scope.start)}"
    else:
        request = f"período consultado del {iso(scope.start)} al {iso(scope.end)}"
    return (
        f"\nReferencia temporal para la respuesta: {request}. Identifica las citas marcadas como texto histórico "
        "y conserva su acto y fecha de cierre. Si la evidencia no acredita la regla para ese "
        "período, indica la falta de cobertura."
        + (
            " Los fragmentos marcados como texto histórico estuvieron vigentes en todo "
            "o parte del período consultado."
            if not scope.original
            else ""
        )
    )


def current_evidence_gap(
    question: str, scope: TemporalScope, managed_docs: Iterable[Document]
) -> str | None:
    """Identifica únicamente las brechas documentadas en el inventario."""
    if (
        not managed_docs
        or scope.original
        or scope.start != scope.cutoff
        or scope.end != scope.cutoff
    ):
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
            "La colección conserva el artículo 5.3.2.16 como texto histórico. "
            "No acredita una regla de transición aplicable para esa consulta."
        )
    return None
