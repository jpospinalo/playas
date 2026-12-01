"""Cotejo literal conservador de citas, solo para conteos de observación."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from langchain_core.documents import Document

from .tools import CITATION_RE, sanitize_replacement_chars

_MAX_ANALYSIS_CHARS = 80_000
_MAX_QUOTE_OCCURRENCES = 64
# Una marca seguida por un destino de enlace no se usa como referencia.
_MARKER = rf"{CITATION_RE.pattern}(?!\()"
# Los separadores consumen solo enumeraciones en la misma línea.
_REF_SEPARATOR = r"[ \t]*(?:[,;][ \t]*)?(?:[ye][ \t]+)?"
_TOKENS = re.compile(
    r"(?P<omit>^[ ]{0,3}(?>\x60{3,}|~{3,})[^\n]*(?:\n|\Z).*?"
    r"(?:^[ ]{0,3}(?:\x60{3,}|~{3,})[^\n]*(?:\n|$)|\Z)"
    r"|\x60[^\x60\n]+\x60|\[[^\[\]\n]+\]\([^\n()]*\))"
    r'|(?P<quote>“[^“”]+”|«[^«»]+»|(?<!\\)"(?:[^"\\\n]|\\.)+")'
    rf"|(?P<refs>{_MARKER}(?:{_REF_SEPARATOR}{_MARKER})*)"
    r"|(?P<boundary>\n[ \t]*\n|\n(?=[ \t]*(?:[-*+] |\d+[.)] |#{1,6} |\x60{3,}|~{3,}))"
    r"|[.!?](?=[ \t\n]+(?![ \t\n]|\[doc)[^\s])"
    r"|;(?![ \t]*(?:(?:y|e)[ \t]+)?(?:[ivxlcdm]+|\d+)[.)] )"
    r"|,[ \t]*(?:pero|sin embargo|por otra parte|en cambio)\b)",
    re.MULTILINE | re.DOTALL | re.IGNORECASE,
)
_TERM_PREFIX = re.compile(r"\b(?:numeral|término|palabra|etiqueta|rótulo|pregunta)\s*[*_]*$", re.I)
_EDITORIAL = re.compile(r"\[[^\[\]\n]+\]")
_INTRO = re.compile(
    r"\b(?:dijo|dice|se lee|se transcribe|es este|literalmente es)\s*:?\s*[*_]*$", re.I
)
_LABEL_CUE = re.compile(
    r"\b(?:título|rótulo|denominación|denominad[oa]|titulad[oa]|nombre)\b", re.I
)
_BULLET = re.compile(r"^[ \t]*[-*+][ \t]+[*_]*$")
_HEADING = re.compile(r"(?m)^(?:\*\*([^*\n]+):\*\*[ \t]*|[ ]{0,3}#{1,6}[ \t]+[^\n]+)$")
_BULLET_EVIDENCE = re.compile(
    r"[ \t]+—[ \t]+(?:este (?:pasaje|fragmento)|esto (?:indica|sugiere))\b", re.I
)


@dataclass
class _Quote:
    start: int
    end: int
    is_term: bool
    indices: tuple[int, ...] = ()
    contiguous: bool = False
    citation_end: int = 0


def _numeric_index(value: str) -> int:
    try:
        return int(value)
    except ValueError:
        # Un índice demasiado largo para int() queda sin fuente válida.
        return 0


def _collect_quotes(answer: str) -> list[_Quote] | None:
    quotes: list[_Quote] = []
    pending: list[_Quote] = []
    for token in _TOKENS.finditer(answer):
        kind = token.lastgroup
        if kind in ("boundary", "omit"):
            pending.clear()
        elif kind == "quote":
            if len(quotes) == _MAX_QUOTE_OCCURRENCES:
                return None
            start, end = token.span()
            is_term = bool(_TERM_PREFIX.search(answer[max(0, start - 48) : start]))
            quote = _Quote(start, end, is_term)
            quotes.append(quote)
            if not is_term:
                pending.append(quote)
        elif pending:
            indices = tuple(_numeric_index(value) for value in CITATION_RE.findall(token[0]))
            for quote in pending:
                quote.indices = indices
                quote.citation_end = token.end()
                quote.contiguous = len(pending) == 1 and answer[quote.end : token.start()].strip(
                    " \t*_"
                ) in ("", ".", ",", ":")
            pending.clear()
    return quotes


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def _explicitly_presented(answer: str, start: int, citation_end: int) -> bool:
    prefix = answer[max(0, start - 90) : start]
    if intro := _INTRO.search(prefix):
        clause = re.split(r"[.!?;\n]", prefix[: intro.start()])[-1]
        return not _LABEL_CUE.search(clause)
    line_start = answer.rfind("\n", 0, start) + 1
    evidence = _BULLET_EVIDENCE.match(answer, citation_end)
    if not _BULLET.fullmatch(answer[line_start:start]) or not evidence:
        return False
    gloss = re.split(r"[.!?;\n]", answer[evidence.end() : evidence.end() + 90], maxsplit=1)[0]
    if _LABEL_CUE.search(gloss):
        return False
    heading = None
    for candidate_heading in _HEADING.finditer(answer, 0, line_start):
        heading = candidate_heading
    return bool(heading and heading[1] == "Pasajes pertinentes y alcance")


def _is_word(char: str) -> bool:
    return char.isalnum() or char == "_"


def _contains_quote(quote: str, bodies: list[str]) -> bool:
    starts_word = _is_word(quote[0])
    ends_word = _is_word(quote[-1])
    pattern = None
    for body in bodies:
        start = body.find(quote)
        if start < 0:
            continue
        end = start + len(quote)
        left_ok = not starts_word or start == 0 or not _is_word(body[start - 1])
        right_ok = not ends_word or end == len(body) or not _is_word(body[end])
        if left_ok and right_ok:
            return True
        # Otras apariciones pueden coincidir aun si la primera corta una palabra.
        if pattern is None:
            left = r"(?<!\w)" if starts_word else ""
            right = r"(?!\w)" if ends_word else ""
            pattern = re.compile(left + re.escape(quote) + right)
        if pattern.search(body, start + 1):
            return True
    return False


def _compare_literal(text: str, bodies: list[str]) -> bool | None:
    quote = _normalize(text)
    if not quote or _EDITORIAL.search(quote) or any(not body for body in bodies):
        return None
    if _contains_quote(quote, bodies):
        return True
    # Solo se admite un recorte continuo con elipsis final.
    quote = re.sub(r"(?:\.{3}|…)$", "", quote).rstrip()
    if not quote or re.search(r"\.{3}|…", quote):
        return None
    return _contains_quote(quote, bodies)


def observe_citation_literals(
    answer: str, docs: Sequence[Document], *, context_chars: int
) -> dict[str, int | str]:
    """Coteja cuerpos en el orden del prompt y devuelve solo campos de log seguros.

    Una coincidencia literal no acredita autoría, modalidad ni alcance jurídico.
    Los grupos y asociaciones ambiguas quedan sin confirmar aun si el texto coincide.
    """
    if len(answer) + context_chars > _MAX_ANALYSIS_CHARS:
        return {"citation_literal_status": "skipped_chars"}
    quotes = _collect_quotes(answer)
    if quotes is None:
        return {"citation_literal_status": "skipped_occurrences"}

    direct = mismatches = not_applicable = 0
    normalized: dict[int, str] = {}
    for quote in quotes:
        if quote.is_term:
            not_applicable += 1
            continue
        indices = quote.indices
        if not indices or any(not 1 <= index <= len(docs) for index in indices):
            continue
        bodies = []
        for index in dict.fromkeys(indices):
            if index not in normalized:
                normalized[index] = _normalize(
                    sanitize_replacement_chars(docs[index - 1].page_content or "")
                )
            bodies.append(normalized[index])
        literal = _compare_literal(answer[quote.start + 1 : quote.end - 1], bodies)
        if literal is False:
            mismatches += 1
        if (
            literal is True
            and quote.contiguous
            and len(indices) == 1
            and _explicitly_presented(answer, quote.start, quote.citation_end)
        ):
            direct += 1
    return {
        "citation_literal_status": "observed",
        "citation_literal_direct": direct,
        "citation_literal_unconfirmed": len(quotes) - direct - not_applicable,
        "citation_literal_unconfirmed_mismatches": mismatches,
        "citation_literal_not_applicable": not_applicable,
    }
