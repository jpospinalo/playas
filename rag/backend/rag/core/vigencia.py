"""Elegibilidad temporal de las versiones acreditadas del Gold normativo."""

from __future__ import annotations

import re
import unicodedata
from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass, replace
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
_MONTH_PATTERN = "|".join([*_MONTHS, "setiembre"])
_YEAR = r"(?:19|20)\d{2}"
_DATE_PATTERN = (
    rf"(?:\d{{1,2}} (?:de )?(?:{_MONTH_PATTERN}) (?:de |del |del ano )?{_YEAR}"
    rf"|(?:{_MONTH_PATTERN}) \d{{1,2}} (?:de |del )?{_YEAR}"
    rf"|\d{{1,2}}[/-]\d{{1,2}}[/-]{_YEAR}|{_YEAR}-\d\d-\d\d"
    rf"|(?:(?:{_MONTH_PATTERN}) (?:de |del |del ano )?|\d{{1,2}}/)?{_YEAR})"
)
_DATE = re.compile(
    r"(?<![\w.,/$-])(?:"
    rf"(?P<day>\d{{1,2}}) (?:de )?(?P<month>{_MONTH_PATTERN}) (?:de |del |del ano )?(?P<year>{_YEAR})"
    rf"|(?P<month2>{_MONTH_PATTERN}) (?P<day2>\d{{1,2}}) (?:de |del )?(?P<year2>{_YEAR})"
    rf"|(?P<nday>\d{{1,2}})[/-](?P<nmonth>\d{{1,2}})[/-](?P<nyear>{_YEAR})"
    rf"|(?P<iyear>{_YEAR})-(?P<imonth>\d\d)-(?P<iday>\d\d)"
    rf"|(?:(?P<mname>{_MONTH_PATTERN}) (?:de |del |del ano )?|(?P<mnum>\d{{1,2}})/)?(?P<only>{_YEAR})"
    r")(?![\w/-]|[.,]\d)"
    r"(?!\s*(?:metros|mts|m2|m\b|km|kilometros|hectareas|pesos|salarios|smmlv|uvt|personas|toneladas)\b)"
)
# Años que identifican un radicado, una norma, un documento o una enmienda, no la fecha consultada.
_IDENTIFIER = re.compile(
    rf"\b(?:\d{{5}}-?\d\d-?\d\d-?\d{{3}}-?{_YEAR}-?\d{{5}}(?:-?\d\d)?|{_YEAR}-(?!{_YEAR}\b)\d{{4,6}}(?:-\d\d)?)\b"
    r"|\b(?:ley|decreto|resolucion|circular|acuerdo|concepto|sentencia|auto|fallo|providencia"
    r"|constitucion|codigo(?: \w+){0,2}?|ntc|iso|cpaca|conpes|pot|remac|reforma|modificacion)"
    # Calificativos («único», «externa», «MD-DIMAR») solo si les sigue el número.
    r"(?:(?: [a-z][a-z-]*){0,3}? (?:[a-z]{1,3}-)?\d[\d.]*)?"
    rf"(?:,? (?:de|del) (?:ano )?|/){_DATE_PATTERN}"
    rf"|\b[a-z]{{1,3}}-\d{{1,4}} (?:de|del) (?:ano )?{_DATE_PATTERN}"
    r"|\b(?:ley|decreto|resolucion|circular|sentencia|fallo|auto|providencia)\b"
    r"[^.,;:?¿]{0,30}?"
    rf"\b(?:proferid|dictad|emitid|expedid)[oa] (?:el |en |del )?{_DATE_PATTERN}"
    r"|\b(?:consejo de estado|corte|tribunal|juzgado)\b[^.,;:?¿]{0,30}?"
    rf"\b(?:en|el|del|de) {_DATE_PATTERN}"
    rf"|\b(?:modificad|adicionad|reformad)[oa]s? (?:en |el ){_DATE_PATTERN}"
    rf"|\bsirgas {_YEAR}"
)
_ARTICLE = re.compile(
    r"\b(?:articulos?|arts?\.?)\s*"
    r"(\d+(?:\.\d+)*(?:\s*(?:,|y|e|o)\s*(?!(?:19|20)\d\d\b)\d+(?:\.\d+)*)*)(?!\d|\.\d)"
    r"|\b(5\.\d+(?:\.\d+){2,})\b"
)
# Formas de escribir el mismo dato que se unifican antes de interpretar la pregunta.
_ACT_SHORT = re.compile(r"\bres\.? ?(?=(?:dimar )?(?:n[o°º]?\.? ?)?\d)")
_ACT_NUMBER = re.compile(
    r"\b((?:resolucion|decreto|ley|circular)(?: ley| dimar)?) (?:numero|nro\.?|n[o°º]?\.?) ?(?=\d)"
)
_YEAR_RANGE = re.compile(rf"(?<![\w./-])({_YEAR}) ?[-–] ?({_YEAR})(?![\w/-])")
_CASE_LAW = re.compile(r"\b(?:sentencias?|jurisprudencia|fallos?|providencias?)\b")
_ORIGINAL_TEXT = re.compile(r"\b(?:texto|redaccion|version) original\b")
_VERSION = r"\b(?:texto|redaccion|version) (?:original|anterior)\b"
# «Original» o «anterior» solo piden historia si se refieren a una norma, no a un documento.
_ORIGINAL = re.compile(
    rf"{_VERSION}\s+(?:de|del|de la|de los|de las)\s+(?:(?:la|el|los|las|ese|esa|dicho|dicha) )?"
    r"(?:art(?:iculos?\b|s?\.)|norma|disposicion|regla|decreto|ley\b|resolucion|codigo|remac"
    r"|reglamento|titulo|paragrafo|numeral|inciso|\d)"
    rf"|\bantes de la reforma de {_YEAR}\b"
)
_BARE_VERSION = re.compile(rf"{_VERSION}(?=\s*(?:[?.,;:]|$|y\b))")
_OWN_DOCUMENT = re.compile(
    r"\b(?:tengo|entregar|entrego|adjuntar|enviar|pierdo|perdi|presentar|copia)\b[^.?,;]{0,15}"
    rf"{_VERSION}"
)
_BEFORE_CHANGE = re.compile(
    r"\bantes (?:de|del)(?: la| el)? (?:modificacion|reforma|"
    r"(?P<kind>resolucion|decreto|ley)(?:[ -]ley| dimar)?\s+(?P<number>\d+))"
    rf" (?:de|del) (?P<year>{_YEAR})\b"
)
_FOLLOWUP_DATE = re.compile(
    r"^[¿? ]*(?:y|para|en|a fecha de|al|el|durante|antes|desde|hasta|entre)\b"
)
# Verbos con los que se pregunta por una regla pasada; «quería», «podía» o «estaba» son cortesía.
_PAST_VERB = re.compile(
    r"\b(?:(?:exigi|regi|deci|prevei|estableci|disponi|expedi|pedi|requeri|existi|correspondi"
    r"|permiti|prohibi|describi|debi|resolvi|concedi|conteni|poni|inclui|defini)an?"
    r"|tenian?(?! (?:una? )?(?:duda|pregunta|consulta|inquietud))"
    r"|(?!(?:acab|grab|trab|alab|recab|estab|dese|necesit|busc|pens|and)an?\b)\w+aban?"
    r"|habia(?! \w+[ai]do\b)|era(?! (?:para|por) )|eran|rigio|exigio"
    r"|(?:me|se|nos) (?:aplico|evaluo)|se (?:tramito|decidio|resolvio))\b"
)
# Referencias al pasado que no se pueden convertir en una fecha.
_RELATIVE = re.compile(
    r"\b(?:el (?:ano|mes) pasado|anos atras|en el pasado|en (?:ese|aquel) entonces|en esa epoca"
    r"|hace (?:\d+|un|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|varios|muchos|unos)"
    r" (?:anos?|meses)|dos mil \w+|los (?:anos )?(?:ochenta|noventa)|los anos \d0|pandemia)\b"
    r"|\b\d{1,2}[/-]\d{1,2}[/-]\d\d\b"
)
_OLD_RULE = re.compile(
    r"\b(?:originalmente|anteriormente|antiguamente"
    r"|(?:texto|redaccion|version) (?:previ[oa]|derogad[oa]))\b"
)
# «Antes de la reforma» solo es historia si se pregunta en pasado: también hay reformas de obra.
_BEFORE_REFORM = re.compile(
    r"\bantes (?:de|del)(?: la| el)? (?:modificacion|reforma|cambio|derogatoria|decreto|ley"
    r"|resolucion)\b"
)
_BEFORE_ALONE = re.compile(r"\bantes\b(?!\s+del?\b)")
# Una fecha en la misma frase que estas expresiones describe un hecho, no la norma consultada.
_FACT = re.compile(
    r"\b(?:obtuve|obtuvimos|compre|compramos|presente (?:la|el|mi|una?)|presentamos|radique"
    r"|radicamos|solicite|solicitamos|inicie|construi|abri|firme|recibi|herede|pague"
    r"|me (?:multaron|multo|negaron|nego|otorgaron|otorgo|notificaron|notifico|sancionaron"
    r"|aprobaron|concedieron|dieron|entregaron)"
    r"|se (?:construyo|abrio|inicio|otorgo|radico|presento|firmo)"
    r"|construyo|compro|instalo|monto|levanto|adquirio|heredo|solicito|radico"
    r"|(?:tiene|tengo|tenemos|existe|funciona|opera|ocup[oa]|ocupamos|viv[eo]|vivimos)\b[^,;?]{0,40}?\bdesde"
    r"|desde antes|mi [\w ]{0,30}?(?:es|data) de|que (?:inicia|inicie|empieza|vence|termina)"
    r"|(?:concesion|permiso|licencia|solicitud|multa|sancion|plano|censo) (?:de|del) (?=19|20)"
    r"|(?:obtenid|otorgad|concedid|construid|radicad|presentad)[oa]s?"
    # Lo hecho en una fecha es un antecedente; lo exigido o permitido en ella, no.
    r"|(?:hech|(?!(?:permit|exig|prohib|requer|establec|ped|aplic)id)(?!aplicad)\w+[ai]d)[oa]s?"
    r" (?:antes de|despues de|desde|hasta|en) (?:el ano )?(?=(?:19|20)\d\d)"
    r"|(?:19|20)\d\d (?:[oy] )?(?:anterior|posterior)(?:es)?)\b"
)
# En presente, «embarcaciones de 1984» describe la cosa; «la norma de 1984» pide una versión.
_OF_A_THING = re.compile(
    r"\b(?!(?:antes|despues|partir|fecha|ano|mes|dia|periodo|vigencia|normas?|normativa|reglas?"
    r"|regimen|version(?:es)?|texto|redaccion|requisitos?|disposicion(?:es)?|articulos?|x)\b)"
    r"[a-z]+ (?:de|del) (?:ano )?$"
)
_CLAUSE_END = re.compile(r"[,;:?¿!]|\.(?!\d)")
_SENTENCE_END = re.compile(r"(?<!\bart)(?<!\barts)(?<!\bno)[.;!?]\s+")
_ASKS = re.compile(
    r"[¿?]|^(?:y |entonces |pero )?(?:que|cual|cuales|quien|quienes|como|cuando|cuanto|cuanta"
    r"|cuantos|donde|puedo|podemos|debo|debemos|necesito|necesitamos|hay|se puede|se debe|dime"
    r"|muestrame|indica|explica|quiero saber|quisiera saber)\b"
)
# Lo que suele contestarse a una aclaración, permita o no fijar la fecha.
_DATE_REPLY = re.compile(
    rf"\d|\b(?:no (?:se|recuerdo|tengo|me acuerdo|estoy segur[oa])|ni idea|cuando|ayer|pasad[oa]"
    rf"|antepasado|anos?|mes(?:es)?|fecha|epoca|entonces|pandemia|principios|mediados|finales"
    rf"|antes|resolucion|decreto|ley|{_MONTH_PATTERN})\b"
)
# Quien pide otra cosa no está contestando la aclaración.
_NEW_TOPIC = re.compile(
    r"\b(?:olvid\w+|expli(?:ca|que)\w*|resum\w+|compar[ae]\w*|busc[ao]\w*|muestr\w+|hablame"
    r"|cuentame|dime|dame|otra (?:cosa|pregunta|duda)|cambiando de tema)\b"
)
# Un seguimiento sin verbo («¿y el artículo 5.3.1.11?») continúa la consulta anterior.
_ELLIPSIS = re.compile(
    r"^[¿? ]*y (?:el|la|los|las|para|en|su|sus)\b(?:\s+\S+){0,3}[\s?]*$|^[¿? ]*y si\b"
)
# Un seguimiento que habla del presente o del futuro no hereda la fecha anterior.
_NOW = re.compile(
    r"\b(?:hoy|ahora|actual|actuales|actualmente|actualidad|vigentes?|este ano|todavia|manana)\b"
)
# Palabras que pueden enmarcar una fecha antes de «¿» sin contar un hecho.
_FRAME = re.compile(
    r"(?:[\s,]|\b(?:y|en|para|durante|a|al|el|la|de|del|antes|desde|hasta|entre|ano|fecha)\b)*"
)
_CURRENT = re.compile(r"\b(?:hoy|ahora|actualmente|actualidad|regla actual|vigente hoy)\b")

ASK_PROCEDURE_DATE = (
    "¿En qué fecha ocurrió el trámite? La versión de la disposición cambió durante ese período."
)
ASK_CHANGE = "¿Puedes indicar la fecha o el acto que modificó la disposición?"
ASK_EXACT_DATE = "¿Cuál es la fecha exacta que quieres consultar?"
ASK_PAST_DATE = "¿Para qué fecha quieres consultar la norma? No pude determinarla con la pregunta."
_CLARIFICATIONS = (ASK_PROCEDURE_DATE, ASK_CHANGE, ASK_EXACT_DATE, ASK_PAST_DATE)

UNDATED_PAST = (
    "La pregunta menciona el pasado sin una fecha que permita consultarlo. Aclara en una frase "
    "que respondes con las normas actuales y ofrece consultar la regla de una fecha concreta."
)
FACT_DATE = (
    "La fecha que menciona la pregunta se tomó como un antecedente, no como el período "
    "consultado. Indica que respondes con las normas actuales y ofrece consultar la regla de "
    "esa fecha."
)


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
    text = "".join(
        c for c in unicodedata.normalize("NFD", value.lower()) if not unicodedata.combining(c)
    )
    text = _ACT_NUMBER.sub(r"\1 ", _ACT_SHORT.sub("resolucion ", text))
    return _YEAR_RANGE.sub(r"\1 y \2", text)


@dataclass(frozen=True)
class TemporalScope:
    cutoff: int
    start: int
    end: int
    original: bool = False
    clarification: str | None = None
    articles: tuple[str, ...] = ()
    notice: str | None = None

    @property
    def is_current(self) -> bool:
        return not (self.original or self.notice) and self.start == self.end == self.cutoff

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
        return meta[START] <= self.end and self.start < meta[END]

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
            eligible = {"$and": [{START: {"$lte": self.end}}, {END: {"$gt": self.start}}]}
        return {"$or": [{CONTROL: {"$ne": True}}, eligible]}


def _matches_article(meta: dict[str, Any], articles: set[str]) -> bool:
    return (
        str(meta.get("articulo")) in articles
        or meta.get("vigencia_articulo_relacionado") in articles
    )


def _articles(text: str) -> set[str]:
    return {
        number
        for listed, remac in _ARTICLE.findall(text)
        for number in re.findall(r"\d+(?:\.\d+)*", listed or remac)
    }


def _split_request(text: str) -> tuple[str, str]:
    """Separa las oraciones que solo relatan de las que preguntan."""
    sentences = [s for s in _SENTENCE_END.split(text) if s]
    request = " . ".join(s for s in sentences if _ASKS.search(s))
    if not request:
        return "", text
    return " . ".join(s for s in sentences if not _ASKS.search(s)), request


def _is_fact(text: str, match: re.Match[str]) -> bool:
    start = max((m.end() for m in _CLAUSE_END.finditer(text, 0, match.start())), default=0)
    end = _CLAUSE_END.search(text, match.end())
    return bool(_FACT.search(text[start : end.start() if end else len(text)]))


def _date_bounds(match: re.Match[str]) -> tuple[date, date] | None:
    part = match.groupdict()
    year = int(part["year"] or part["year2"] or part["nyear"] or part["iyear"] or part["only"])
    name = part["month"] or part["month2"] or part["mname"]
    if name:
        month = _MONTHS.index(name.replace("setiembre", "septiembre")) + 1
    else:
        month = int(part["nmonth"] or part["imonth"] or part["mnum"] or 0)
    day = int(part["day"] or part["day2"] or part["nday"] or part["iday"] or 0)
    try:
        first = date(year, month or 1, day or 1)
        if day:
            return first, first
        if month:
            return first, date(year, month, monthrange(year, month)[1])
        return first, date(year, 12, 31)
    except ValueError:
        return None


def _asked(request: str) -> str:
    """La pregunta sin el contexto que la precede antes de «¿»."""
    return request[max(request.find("¿"), 0) :]


def _consulted_dates(narrative: str, request: str, past: bool) -> list[re.Match[str]]:
    """Fechas por las que se pregunta; las que solo cuentan un hecho quedan fuera."""
    if not past and _CASE_LAW.search(_asked(request)):
        # «Sentencias de 2019» filtra providencias; no pide la norma de ese año.
        return []
    found = list(_DATE.finditer(request))
    context = request[: max(request.find("¿"), 0)]
    frame = bool(_FRAME.fullmatch(_DATE.sub("", context)))
    if past:
        inside = [m for m in found if m.start() >= len(context)]
        # «Presenté en 2022. ¿Qué exigía entonces?» toma la fecha del relato.
        return inside or found or list(_DATE.finditer(narrative))
    return [
        m
        for m in found
        if not _is_fact(request, m)
        and not _OF_A_THING.search(request[: m.start()])
        and (frame or m.start() >= len(context))
    ]


def _day_number(value: date) -> int:
    return parse_cutoff(value.isoformat())


def _clarify(cutoff: int, question: str) -> TemporalScope:
    return TemporalScope(cutoff, cutoff, cutoff, clarification=question)


def _before_change_scope(
    match: re.Match[str], articles: set[str], cutoff: int, managed_docs: Iterable[Document]
) -> TemporalScope | None:
    kind, number, year = match.group("kind", "number", "year")
    if not articles and not number:
        return None
    act = re.compile(rf"\b{kind}(?: ley| dimar)? 0*{int(number)} de {year}\b") if number else None
    boundaries: set[int] = set()
    for doc in managed_docs:
        meta = doc.metadata
        name = _normalize(meta.get("vigencia_acto", ""))
        if (articles and not _matches_article(meta, articles)) or (act and not act.search(name)):
            continue
        edges = [meta[END]]
        # El inicio solo marca un cambio si la versión nace con un acto del año pedido.
        if name.endswith(f" de {year}"):
            edges.append(meta[START])
        boundaries.update(e for e in edges if e // 10000 == int(year) and e <= cutoff)
    if len(boundaries) != 1:
        return _clarify(cutoff, ASK_CHANGE)
    boundary = date.fromisoformat(f"{boundaries.pop():08d}")
    day = _day_number(boundary - timedelta(days=1))
    return TemporalScope(cutoff, day, day)


def scope_for_question(
    question: str, cutoff: int, managed_docs: Iterable[Document]
) -> TemporalScope:
    """Detecta la fecha consultada, separada del año que identifica un acto o un hecho.

    Una marca de pasado sin fecha utilizable pide aclaración o deja un aviso: no se
    responde en silencio con la norma de hoy.
    """
    text = _normalize(question)
    articles = _articles(text)
    masked = _IDENTIFIER.sub(" x ", text)
    narrative, request = _split_request(masked)
    asked = _asked(request)
    past = bool(_PAST_VERB.search(asked))
    current = bool(_CURRENT.search(request))
    original = bool(_ORIGINAL.search(text)) or bool(
        articles and _BARE_VERSION.search(text) and not _OWN_DOCUMENT.search(text)
    )

    change = _BEFORE_CHANGE.search(text)
    if change and not _ORIGINAL_TEXT.search(text) and (past or not _is_fact(text, change)):
        if scope := _before_change_scope(change, articles, cutoff, managed_docs):
            return replace(scope, end=cutoff) if current and not scope.clarification else scope

    dates = _consulted_dates(narrative, request, past)
    if dates:
        bounds = [b for m in dates if (b := _date_bounds(m))]
        if len(bounds) != len(dates):
            return _clarify(cutoff, ASK_EXACT_DATE)
        first, last = min(b[0] for b in bounds), max(b[1] for b in bounds)
        prefix = dates[0].string[: dates[0].start()]
        before = re.search(
            r"\b(?:antes (?:de|del)|previo al?|con anterioridad al?) (?:el )?(?:ano )?$", prefix
        )
        since = re.search(
            r"\b(?:desde|despues de|con posterioridad a|a partir del?) (?:el )?(?:ano )?$", prefix
        )
        if before and len(dates) == 1:
            first = last = first - timedelta(days=1)
            start = end = min(cutoff, _day_number(first))
        else:
            start, end = _day_number(first), _day_number(last)
        # Una sola fecha pide una versión; un rango o «y hoy» piden las que lo crucen.
        single = len(dates) == 1 and not current and not since
        if current or (since and len(dates) == 1):
            end = max(end, cutoff)
        if start > cutoff or (end > cutoff and not past):
            return TemporalScope(cutoff, cutoff, cutoff)
        end = min(end, cutoff)
        if single:
            for doc in managed_docs:
                meta = doc.metadata
                if _matches_article(meta, articles) and (
                    start < meta[END] <= end or start < meta[START] <= end
                ):
                    return _clarify(cutoff, ASK_PROCEDURE_DATE)
        return TemporalScope(cutoff, start, end)
    if original:
        return TemporalScope(
            cutoff, cutoff, cutoff, original=True, articles=tuple(sorted(articles))
        )

    relative = [m for m in _RELATIVE.finditer(request) if past or not _is_fact(request, m)]
    old_rule = any(past or not _is_fact(request, m) for m in _OLD_RULE.finditer(request))
    bare = bool(_BEFORE_ALONE.search(asked))
    earlier = bare or bool(_BEFORE_REFORM.search(asked))
    changed_article = any(_matches_article(doc.metadata, articles) for doc in managed_docs)
    if (
        old_rule
        or (past and (relative or earlier))
        or ((past or bare) and changed_article and not current)
    ):
        return _clarify(cutoff, ASK_PAST_DATE)
    notice = None
    if _PAST_VERB.search(masked) or relative or bare:
        notice = UNDATED_PAST
    elif not _CASE_LAW.search(asked) and any(
        (period := _date_bounds(m)) is None or _day_number(period[0]) <= cutoff
        for m in _DATE.finditer(masked)
    ):
        # Una fecha que no fijó el período nunca se descarta sin decirlo.
        notice = FACT_DATE
    return TemporalScope(cutoff, cutoff, cutoff, notice=notice)


def question_with_temporal_reference(
    question: str, previous_question: str, previous_answer: str | None = None
) -> str:
    """Completa un turno corto con el artículo o la fecha del turno anterior."""
    current, previous = _normalize(question), _normalize(previous_question)
    articles = sorted(_articles(previous)) if not _articles(current) else []
    suffix = f" (artículo {articles[0]})" if len(articles) == 1 else ""
    if previous_answer in _CLARIFICATIONS:
        # «Cuando empezó la pandemia» responde a la aclaración; no es una pregunta nueva.
        asks = "?" in current or (_ASKS.search(current) and not current.startswith("cuando "))
        asks = asks or (
            _NEW_TOPIC.search(current) and not _DATE.search(_IDENTIFIER.sub(" x ", current))
        )
        if not asks and _DATE_REPLY.search(current):
            act = re.search(r"\b(?:resolucion|decreto|ley)\b", current)
            lead = "antes de " if act and "antes" in previous and "antes" not in current else ""
            return f"{lead}{question} — ¿qué aplicaba entonces?{suffix}"
    if _DATE.search(_IDENTIFIER.sub(" x ", current)):
        return f"{question}{suffix}" if _FOLLOWUP_DATE.search(current) else question
    asked = _asked(current)
    past_turn = bool(_PAST_VERB.search(asked) or _BEFORE_ALONE.search(asked))
    if _NOW.search(current) or not (past_turn or _ELLIPSIS.match(current)):
        return question
    if change := _BEFORE_CHANGE.search(previous):
        reference = change.group(0)
    else:
        narrative, request = _split_request(_IDENTIFIER.sub(" x ", previous))
        past = bool(_PAST_VERB.search(_asked(request)))
        dates = _consulted_dates(narrative, request, past)
        if not dates:
            # «¿Y antes?» sigue hablando del mismo artículo.
            return f"{question}{suffix}" if past_turn else question
        opening = re.search(
            r"\b(?:antes (?:de|del)|desde(?: el)?) $", dates[0].string[: dates[0].start()]
        )
        reference = opening.group(0) if opening else "en "
        reference += " y ".join(m.group(0) for m in dates)
    return f"{reference}, {question}{suffix}"


def temporal_instruction(
    scope: TemporalScope, *, verified: bool = True, partial: bool = False
) -> str:
    if not scope.original and scope.start == scope.end == scope.cutoff:
        return (
            "\nLa pregunta se responde con las normas actuales. El sistema ya retiró los "
            "textos que consta que fueron derogados o sustituidos. No declares insuficiente "
            "la evidencia solo porque un fragmento no confirme su vigencia en una fecha, y no "
            "menciones la fecha de corte. Si los fragmentos no contienen la regla preguntada, dilo."
        ) + (f" {scope.notice}" if scope.notice else "")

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
        + (
            " Parte de las normas recuperadas no tiene vigencia verificada para ese período: "
            "adviértelo si te apoyas en ellas."
            if verified and partial
            else ""
            if verified
            else " El material recuperado no tiene vigencia verificada para ese período: "
            "adviértelo y no presentes su contenido como la regla que regía entonces."
        )
    )


def current_evidence_gap(
    question: str, scope: TemporalScope, managed_docs: Iterable[Document]
) -> str | None:
    """Identifica únicamente las brechas documentadas en el inventario."""
    if (
        not managed_docs
        or scope.original
        or scope.clarification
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
