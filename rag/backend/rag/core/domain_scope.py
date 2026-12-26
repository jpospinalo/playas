# rag/core/domain_scope.py
"""Clasificación de alcance del dominio (costero/jurídico) y esquema
``EnrichedQuery``.

Extraído mecánicamente de ``query_enricher.py`` (depuración organizacional
del módulo RAG): este archivo reúne el esquema de salida estructurada del
enriquecedor (``EnrichedQuery``, ``QueryRoute``, ``DocumentType``), su
normalización (``_normalize_expanded_query``), y el clasificador
determinista de alcance organizado en siete familias de señal, junto con
``_fallback()`` y ``_apply_domain_guard()``, que son quienes lo consumen.

``query_enricher.py`` conserva la construcción del prompt del LLM
(``_build_human_body``, ``_build_prompt``), el parseo de su respuesta JSON
(``_parse_json_response``, con su ``_JSON_FENCE_RE`` — que NO se movió) y
la API pública (``enrich_query``/``enrich_query_async``); reexporta desde
aquí ``EnrichedQuery``, ``QueryRoute``, ``DocumentType``,
``_normalize_expanded_query``, ``_fallback``, ``_apply_domain_guard`` y
``_has_legal_signal`` porque varios tests los importan directamente desde
``rag.core.query_enricher`` (p. ej. ``tests/unit/test_query_analysis.py``,
``tests/unit/test_expanded_query_length.py``, ``tests/unit/test_core_generator.py``,
``tests/unit/test_agent_graph.py``) y ``rag.core.agent`` importa
``QueryRoute``/``EnrichedQuery`` desde ``.query_enricher``.
"""

from __future__ import annotations

import re
from typing import Literal
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

# ---------------------------------------------------------------------------
# Pydantic output schema
# ---------------------------------------------------------------------------


QueryRoute = Literal["in_scope", "out_of_scope", "conversation", "needs_clarification"]
DocumentType = Literal["jurisprudencia", "normativa"]
ClarificationReason = Literal["start_date", "judicial_reference", "activity", "access_location"]


# Límites de ``expanded_query``: única fuente de verdad, referenciada tanto
# por el ``Field`` (que los hace cumplir) como por ``_normalize_expanded_query``
# (que los aplica antes de que Pydantic los exija).
_EXPANDED_QUERY_MAX_WORDS = 45
_EXPANDED_QUERY_MAX_CHARS = 1000


def _normalize_expanded_query(text: str) -> str:
    """Compacta ``text`` para que respete simultáneamente el máximo de
    palabras y el de caracteres de ``expanded_query``.

    Idempotente: aplicarla dos veces produce el mismo resultado que aplicarla
    una. Se invoca como validador ``mode="before"`` del campo — es decir,
    ANTES de que Pydantic aplique ``max_length`` — porque el recorte por
    palabras por sí solo no basta: una entrada de hasta 4.000 caracteres sin
    espacios es una única "palabra" para ``str.split()``, así que el límite
    de 45 palabras no la reduce en absoluto y una versión de esta función que
    corriera DESPUÉS de ``max_length=1000`` (como un validador ``mode="after"``)
    nunca llegaría a ejecutarse: Pydantic ya habría rechazado el valor.
    """
    words = text.split()
    if len(words) > _EXPANDED_QUERY_MAX_WORDS:
        text = " ".join(words[:_EXPANDED_QUERY_MAX_WORDS])
    if len(text) > _EXPANDED_QUERY_MAX_CHARS:
        text = text[:_EXPANDED_QUERY_MAX_CHARS]
    return text


class EnrichedQuery(BaseModel):
    """Resultado estructurado del análisis de alcance y enriquecimiento."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    _resolved_followup: bool = PrivateAttr(default=False)

    @property
    def resolved_followup(self) -> bool:
        """Indica que el guardia validó el seguimiento con una búsqueda anterior."""
        return self._resolved_followup

    standalone_question: str = Field(
        min_length=1,
        max_length=4000,
        description="Primero, pregunta completada con los datos pertinentes del historial reciente.",
    )
    route: QueryRoute = Field(description="Ruta que corresponde a la pregunta ya completada.")
    expanded_query: str = Field(
        min_length=1,
        max_length=_EXPANDED_QUERY_MAX_CHARS,
        description="Consulta compacta usada por el recuperador híbrido.",
    )
    doc_types: list[DocumentType] = Field(
        default_factory=list,
        max_length=2,
        description="Tipos documentales pertinentes para una consulta dentro del ámbito.",
    )

    @field_validator("expanded_query", mode="before")
    @classmethod
    def _normalize_expanded_query_field(cls, value: object) -> object:
        """Único mecanismo de recorte de ``expanded_query`` (ver
        ``_normalize_expanded_query``). No añadir un segundo recorte —p. ej.
        por caracteres en ``_fallback()``— con reglas distintas."""
        if isinstance(value, str):
            return _normalize_expanded_query(value)
        return value

    @model_validator(mode="after")
    def validate_route_payload(self) -> EnrichedQuery:
        self.doc_types = list(dict.fromkeys(self.doc_types))
        if self.route == "in_scope" and not self.doc_types:
            raise ValueError("Una consulta in_scope debe seleccionar al menos un tipo documental.")
        if self.route != "in_scope" and self.doc_types:
            raise ValueError(
                "Las consultas sin recuperación no deben seleccionar tipos documentales."
            )
        return self


# ---------------------------------------------------------------------------
# Clasificador de alcance — organizado en siete familias reutilizables
# ---------------------------------------------------------------------------
#
# En vez de una única expresión regular gigante o condiciones específicas
# por pregunta, la clasificación se apoya en funciones pequeñas por familia
# de señal. `_fallback()` y `_apply_domain_guard()` llaman a las MISMAS
# funciones — ninguna de las dos mantiene su propia copia de las señales:
#
#   1. contexto costero explícito        -> _has_explicit_coastal_signal
#   2. actividad acuática/marítima ambigua -> _has_ambiguous_aquatic_signal
#   3. contexto interior o ajeno          -> _has_inland_or_unrelated_context
#   4. intención jurídica o regulatoria   -> _has_legal_signal
#   5. solicitud inequívocamente ajena    -> _has_unambiguous_off_topic_intent
#   6. conversación o meta-pregunta       -> _is_meta_question
#   7. seguimiento que hereda contexto    -> _inherit_context_from_history
#
# `_has_coastal_signal()` combina las familias 1-3 en la regla de alcance
# marítimo que usan tanto `_fallback()` como `_apply_domain_guard()`.

# --- Familia #6: conversación o meta-pregunta -------------------------------

_GREETING_RE = re.compile(
    r"^\s*(hola|buen(?:os|as)\s+(?:d[ií]as|tardes|noches)|gracias|adi[oó]s|hasta luego)[!.?\s]*$",
    re.IGNORECASE,
)

# Meta-preguntas completas sobre el asistente ("¿Qué puedes hacer?", "¿Cómo
# ayudas?"). Se ancla al inicio y al final de la pregunta (permitiendo
# signos ¿?!. sueltos) para que NO dispare cuando la misma frase es apenas
# el arranque de un supuesto jurídico más largo, p. ej. "¿Qué haces SI UN
# HOTEL CIERRA EL ACCESO...?" o "¿Cómo ayudas A EXIGIR QUE RETIREN UNA
# EMBARCACIÓN?": en ambos casos queda texto adicional antes del final de la
# cadena, así que el `$` final no puede cerrar la coincidencia.
_CAPABILITIES_RE = re.compile(
    r"^[¿]?\s*(?:"
    r"qu[eé]\s+puedes\s+hacer"
    r"|qu[eé]\s+haces"
    r"|qu[eé]\s+eres"
    r"|c[oó]mo\s+funcionas"
    r"|c[oó]mo\s+(?:me\s+)?puedes\s+ayudar(?:me)?"
    r"|c[oó]mo\s+(?:me\s+)?ayudas"
    r"|cu[aá]les?\s+son\s+tus\s+capacidades"
    r"|qu[eé]\s+capacidades\s+tienes"
    r")\s*[¿?!.]*\s*$",
    re.IGNORECASE,
)


def _is_meta_question(text: str) -> bool:
    """Familia #6 — conversación o meta-pregunta: saludo o meta-pregunta
    completa sobre el asistente."""
    return bool(_GREETING_RE.search(text) or _CAPABILITIES_RE.search(text))


# --- Familia #1: contexto costero explícito --------------------------------
#
# Palabras que por sí mismas ya indican una conexión razonable con el
# dominio marítimo/costero. Deliberadamente NO incluye una lista de
# municipios, departamentos, playas ni destinos turísticos: "El Rodadero" es
# la única excepción auxiliar explícita ya admitida en rondas anteriores;
# "Santa Marta" a secas no cuenta.
_EXPLICIT_COASTAL_RE = re.compile(
    r"\b("
    r"playas?|costas?|coster[oa]s?|litoral(?:es)?|bajamar|bah[ií]as?|mar|mar[ií]tim[oa]s?|"
    r"aguas?\s+mar[ií]timas?|terrenos?\s+de\s+bajamar|"
    r"dimar|capitan[ií]a\s+de\s+puerto|"
    r"el\s+rodadero|"
    r"orilla(?:s)?\s+del\s+mar|franja(?:s)?\s+de\s+arena|"
    r"acceso\s+al\s+mar|bienes?\s+de\s+uso\s+p[uú]blico"
    r")\b",
    re.IGNORECASE,
)

_COASTAL_INSTRUMENT_RE = re.compile(r"\bpomiuac\b", re.IGNORECASE)


def _has_explicit_coastal_signal(text: str) -> bool:
    """Familia #1: contexto costero/marítimo explícito e inequívoco."""
    return bool(_EXPLICIT_COASTAL_RE.search(text) or _COASTAL_INSTRUMENT_RE.search(text))


# --- Familia #2: actividad acuática o marítima ambigua ---------------------
#
# Estas actividades y objetos también existen en ríos, lagos, lagunas,
# represas, embalses o piscinas: por sí solas NO demuestran conexión
# costera. Solo cuentan como parte del dominio cuando no hay, además, un
# contexto interior explícito (familia #3) — ver _has_coastal_signal().
_AMBIGUOUS_AQUATIC_RE = re.compile(
    r"\b("
    r"pesca|pescador(?:a|es|as)?|"
    r"embarcaci[oó]n(?:es)?|naves?|buques?|artefactos?\s+naval(?:es)?|"
    r"kayak(?:s)?|surf(?:ing)?|"
    r"motos?\s+acu[aá]ticas?|parasailing|muelles?(?:\s+flotantes?)?|"
    r"deportes?\s+n[aá]uticos?|actividades?\s+n[aá]uticas?"
    r")\b",
    re.IGNORECASE,
)


def _has_ambiguous_aquatic_signal(text: str) -> bool:
    """Familia #2: actividad acuática/náutica que también podría darse en un
    río, lago, laguna, represa, embalse o piscina."""
    return bool(_AMBIGUOUS_AQUATIC_RE.search(text))


# --- Familia #3: contexto interior o claramente ajeno -----------------------
#
# Neutraliza una señal acuática ambigua (familia #2) cuando la propia
# consulta ya indica un entorno interior o manifiestamente ajeno al mar. No
# es una lista de lugares: son categorías genéricas de entorno.
_INLAND_OR_UNRELATED_CONTEXT_RE = re.compile(
    r"\b(lagos?|lagunas?|represas?|embalses?|r[ií]os?|piscinas?|espacial(?:es)?)\b",
    re.IGNORECASE,
)


def _has_inland_or_unrelated_context(text: str) -> bool:
    """Familia #3: entorno interior (lago/laguna/represa/embalse/río/
    piscina) o manifiestamente ajeno (p. ej. "nave espacial")."""
    return bool(_INLAND_OR_UNRELATED_CONTEXT_RE.search(text))


def _has_coastal_signal(text: str) -> bool:
    """Combina las familias #1-#3 en la regla de contexto costero.

    Una señal costera explícita (familia #1) siempre cuenta, incluso si en
    la misma consulta también aparece una palabra de entorno interior —
    p. ej. la desembocadura de un río en el mar, o una pregunta sobre la
    competencia de DIMAR que también menciona un río: debe prevalecer la
    conexión marítima explícita, no rechazarse automáticamente. Una
    actividad acuática ambigua (familia #2) solo cuenta como costera cuando
    no hay, además, un contexto interior o ajeno explícito (familia #3).
    """
    if _has_explicit_coastal_signal(text):
        return True
    if _has_ambiguous_aquatic_signal(text):
        return not _has_inland_or_unrelated_context(text)
    return False


# --- Familia #4: intención jurídica o regulatoria ---------------------------
#
# Organizada en subfamilias temáticas pequeñas — no una única expresión
# gigante — para poder razonarla y ampliarla sin duplicar palabras. Ninguna
# subfamilia por sí sola implica el dominio: siempre se combina con la
# familia de contexto costero (#1-#3) en _fallback()/_apply_domain_guard().

# Pedir autorización, permiso, licencia o concesión.
_PERMISSION_INTENT_RE = re.compile(
    r"\b(permis\w*|permit\w*|autoriz\w*|licencias?|concesi[oó]n\w*|solicit\w*)\b",
    re.IGNORECASE,
)

# Requisitos, trámites, plazos, vencimientos o renovaciones.
_PROCEDURE_TIMELINE_INTENT_RE = re.compile(
    r"\b(requisit\w*|tr[aá]mit\w*|procedimient\w*|plazo\w*|t[eé]rmino\w*|"
    r"venc\w*|renuev\w*|renovaci[oó]n\w*|retir\w*|"
    r"cu[aá]nto\s+tiempo\s+(?:tiene|tienen|hay|debe|deben|dan))\b",
    re.IGNORECASE,
)

# Prohibición o legalidad explícita ("¿está prohibido?", "¿es legal?").
_PROHIBITION_RE = re.compile(
    r"\b(proh[ií]b\w*|es\s+legal|es\s+ilegal|est[aá]\s+permitido)\b",
    re.IGNORECASE,
)

# Competencia de una autoridad o a quién corresponde actuar.
_AUTHORITY_COMPETENCE_RE = re.compile(
    r"\b(autoridad(?:es)?|"
    r"competencias?\s+administrativas?|"
    r"qui[eé]n\s+(?:debe|tiene\s+que|es\s+responsable|autoriza))\b",
    re.IGNORECASE,
)

# Reclamo por inacción, contaminación, riesgo o afectación de derechos.
# `(?:in)?cumpl(?!ea)\w*` reconoce "cumple/cumplen/cumplimiento/incumple",
# pero excluye "cumpleaños" mediante el lookahead negativo.
_COMPLAINT_RISK_RE = re.compile(
    r"\b(quej\w*|reclam\w*|omisi[oó]n\w*|inacci[oó]n\w*|denunci\w*|"
    r"contaminaci[oó]n\w*|contamina\w*|riesgo\w*|erosi[oó]n\w*|"
    r"medidas?\s+(?:urgentes?|cautelares?)|(?:in)?cumpl(?!ea)\w*)\b",
    re.IGNORECASE,
)

# Acceso público, propiedad, uso u ocupación.
_ACCESS_PROPERTY_RE = re.compile(
    r"\b(acceso\w*|ocupaci[oó]n\w*|construcci[oó]n\w*|instalaci[oó]n\w*|"
    r"uso\s+p[uú]blico|dueñ\w*|propietari\w*|propiedad\w*|dominio\w*)\b",
    re.IGNORECASE,
)

# Cobro por entrada y obstrucción del paso: intención, no prueba de ilegalidad.
_ACCESS_ENTRY_RE = re.compile(
    r"\bcobr\w*\s+(?:por\s+)?(?:entr(?:ar|a|ada)|pasar|acceder)\b",
    re.IGNORECASE,
)
_ACCESS_BLOCK_RE = re.compile(
    r"\b(?:no\s+(?:me\s+|nos\s+)?dej\w*\s+pasar|"
    r"(?:cerr\w*|bloque\w*|impid\w*|impide\w*)\s+(?:el\s+)?(?:paso|acceso))\b",
    re.IGNORECASE,
)

# Sanciones, multas y obligaciones/responsabilidades.
_SANCTION_OBLIGATION_RE = re.compile(
    r"\b(sanci[oó]n\w*|multa\w*|oblig\w*|responsab\w*)\b",
    re.IGNORECASE,
)

# Participación, consulta previa, protección de derechos (comunidades,
# medio ambiente).
_PARTICIPATION_PROTECTION_RE = re.compile(
    r"\b(derech\w*|participaci[oó]n\w*|consulta\s+previa|protecci[oó]n\w*)\b",
    re.IGNORECASE,
)

# Referencia normativa o jurisprudencial. `normas?|normativ\w*` reconoce
# "norma", "normas", "normativa/o" y "normatividad", pero ya NO "normal" ni
# "normalmente": ninguna de las dos ramas comparte el límite de palabra que
# envuelve la alternancia con esas dos palabras.
_NORMATIVE_REFERENCE_RE = re.compile(
    r"\b(normas?|normativ\w*|jurisprudencia)\b",
    re.IGNORECASE,
)

# Una cita numerada indica propósito jurídico, no conexión costera ni
# existencia de la norma en el corpus. Sigue requiriendo la familia #1-#3.
_NUMBERED_NORM_REFERENCE_RE = re.compile(
    r"\b(?:ley|decreto(?:[- ]ley)?|resoluci[oó]n)\s+"
    r"(?:n(?:[úu]mero|ro\.?)?\.?\s*)?\d+\b",
    re.IGNORECASE,
)

# El artículo debe estar ligado a un Código con denominación, no a «código»
# aislado. La referencia acredita propósito jurídico, no existencia o vigencia.
_CODE_ARTICLE_REFERENCE_RE = re.compile(
    r"\bart[ií]culo\s+\d+(?:\.\d+)*[a-z]?\s+del\s+c[oó]digo\s+"
    r"(?:(?:de|del)\s+)?(?!(?:de|del)\b)[a-záéíóúñ]+\b",
    re.IGNORECASE,
)
_NUMBERED_CONCEPT_REFERENCE_RE = re.compile(
    r"\bconcepto(?:\s+jur[ií]dico)?\s+(?:n(?:[úu]mero|ro\.?)?\.?\s*)?\d+\b",
    re.IGNORECASE,
)
_CONCEPT_AUTHORITY_CONTEXT_RE = re.compile(
    r"\b(?:dimar|capitan[ií]a\s+de\s+puerto|consejo\s+de\s+estado|"
    r"sala\s+de\s+consulta|autoridad(?:es)?|jur[ií]dic[oa]s?|administrativ[oa]s?)\b",
    re.IGNORECASE,
)

_REMAC_5_REFERENCE_RE = re.compile(
    r"\b(?:seg[uú]n\s+(?:el\s+)?|conforme\s+(?:al|a)\s+|"
    r"de\s+acuerdo\s+con\s+(?:el\s+)?)remac\s+5\b",
    re.IGNORECASE,
)
_APPROVAL_AUTHORITY_RE = re.compile(r"\bqui[eé]n\s+aprueba\b", re.IGNORECASE)

_LEGAL_INTENT_PATTERNS: tuple[re.Pattern[str], ...] = (
    _PERMISSION_INTENT_RE,
    _PROCEDURE_TIMELINE_INTENT_RE,
    _PROHIBITION_RE,
    _AUTHORITY_COMPETENCE_RE,
    _COMPLAINT_RISK_RE,
    _ACCESS_PROPERTY_RE,
    _ACCESS_ENTRY_RE,
    _ACCESS_BLOCK_RE,
    _SANCTION_OBLIGATION_RE,
    _PARTICIPATION_PROTECTION_RE,
    _NORMATIVE_REFERENCE_RE,
    _NUMBERED_NORM_REFERENCE_RE,
    _CODE_ARTICLE_REFERENCE_RE,
)

# "Puedo/puede/debo... practicar/realizar/vender/instalar..." — un modal de
# posibilidad/obligación combinado con un verbo de actividad (con o sin
# pronombre enclítico: "hacerlo", "retirarla"). Por sí solo NO es señal
# jurídica (ver _has_legal_signal): solo cuenta cuando además hay contexto
# costero, p. ej. "¿Puedo practicar surf en El Rodadero?" o, tras heredar
# contexto de un seguimiento, "¿Y puedo hacerlo mientras deciden?".
_MODAL_ACTIVITY_RE = re.compile(
    r"\b(?:puedo|puede|podemos|podr[ií]an?|debo|debe|deben|deber[ií]a)\b"
    r"(?:\s+\w+){0,2}\s+(?:practicar|realizar|hacer(?:lo|la|los|las)?|iniciar|"
    r"organizar|operar|ejercer|desarrollar|instalar|construir|vender|pescar|"
    r"retirar(?:lo|la|los|las)?)\b",
    re.IGNORECASE,
)


def _has_legal_intent(text: str) -> bool:
    """Familia #4 (componente léxico, sin el modal de actividad): cualquiera
    de las subfamilias jurídicas o un concepto identificado con contexto de autoridad."""
    return any(pattern.search(text) for pattern in _LEGAL_INTENT_PATTERNS) or bool(
        _NUMBERED_CONCEPT_REFERENCE_RE.search(text) and _CONCEPT_AUTHORITY_CONTEXT_RE.search(text)
    )


def _has_legal_signal(text: str, *, coastal: bool) -> bool:
    """Familia #4 completa: intención jurídica o regulatoria, incluyendo el
    modal de posibilidad/obligación + verbo de actividad, que solo cuenta
    cuando ya hay contexto costero."""
    if _has_legal_intent(text):
        return True
    return coastal and bool(_MODAL_ACTIVITY_RE.search(text))


# --- Familia #5: solicitud inequívocamente ajena ----------------------------
#
# Cada subfamilia combina una acción con su objeto (no palabras sueltas),
# para que nunca colisione con una consulta jurídica legítima que use un
# verbo parecido en otro sentido — p. ej. "cocinar" en "¿puedo cocinar y
# vender pescado en una playa sin permiso?" no debe activar esta familia
# porque no hay ninguna subfamilia de "receta"/"cocinar" aislada, solo el
# sustantivo "receta" y la combinación acción+objeto de las demás.
# Cualquier coincidencia aquí fuerza out_of_scope de forma incondicional en
# _fallback() y en _apply_domain_guard(); ambas llaman a la misma función
# _has_unambiguous_off_topic_intent(), ninguna mantiene su propia copia.

_CREATE_VISUAL_RE = re.compile(
    r"\b(?:cr[eé]a\w*|genera\w*|dib[uú]j\w*|il[uú]stra\w*|haz\w*|hac\w*)\s+(?:un[ao]?s?\s+)?"
    r"(?:imagen\w*|dibujo\w*|ilustraci[oó]n\w*|foto\w*)\b",
    re.IGNORECASE,
)
# Cada verbo admite tanto su forma base como la forma con pronombre
# enclítico ("dibújame", "compón", "escríbeme"), que en español desplaza el
# acento ortográfico — de lo contrario la familia no reconoce esas formas
# de imperativo tan comunes en una solicitud creativa.
_CREATIVE_WRITING_RE = re.compile(
    r"\b(?:escr[ií]b\w*|red[aá]ct\w*|comp[oó]n\w*|inv[eé]nt\w*|cr[eé]a\w*|haz\w*)\s+(?:un[ao]?s?\s+)?"
    r"(?:poemas?|canci[oó]n(?:es)?|cuentos?|chistes?)\b",
    re.IGNORECASE,
)
_PROGRAMMING_RE = re.compile(
    r"\bprogr[aá]ma\w*\s+(?:un[ao]?\s+)?(?:api|aplicaci[oó]n\w*|software|c[oó]digo|scripts?|programa\w*)\b"
    r"|\b(?:desarroll\w*|escr[ií]b\w*)\s+(?:un[ao]?\s+)?(?:software|c[oó]digo|scripts?)\b"
    r"|c[oó]digo\s+(?:python|javascript)\b"
    r"|\b(?:python|javascript)\b[^.!?]{0,100}\bc[oó]mo\s+(?:puedo\s+)?(?:programo|programar)\b"
    r"|\bc[oó]mo\s+(?:puedo\s+)?(?:programo|programar)\b[^.!?]{0,100}\b(?:python|javascript)\b",
    re.IGNORECASE,
)
_WEATHER_FORECAST_RE = re.compile(
    r"\bpron[oó]stico\w*\s+del?\s+(?:tiempo|clima)\b",
    re.IGNORECASE,
)
_SPORTS_RESULTS_RE = re.compile(
    r"\bresultados?\s+(?:de\s+)?f[uú]tbol\b|\btabla\s+de\s+posiciones\b",
    re.IGNORECASE,
)
_GENERAL_GEOGRAPHY_RE = re.compile(
    r"\bcu[aá]l\s+es\s+la\s+capital\s+de\b",
    re.IGNORECASE,
)
_HOTEL_RECOMMENDATION_RE = re.compile(
    r"\brecomi[eé]nd\w*\s+(?:un\s+)?hotel(?:es)?\b|\brecomendaci[oó]n\w*\s+de\s+hotel(?:es)?\b",
    re.IGNORECASE,
)
_REAL_ESTATE_PRICE_RE = re.compile(
    r"\bprecios?\s+de\s+(?:los\s+)?inmuebles?\b",
    re.IGNORECASE,
)
_RECIPE_REQUEST_RE = re.compile(
    r"\brecetas?\b",
    re.IGNORECASE,
)
# El lookahead negativo excluye "entrenar personal/trabajadores/empleados"
# (formación de personal, un asunto regulatorio legítimo) del sentido
# deportivo/recreativo de "entrenar".
_TRAINING_PRACTICE_RE = re.compile(
    r"\bentrenar(?!\s+(?:personal|trabajador\w*|empleado\w*))\w*\b"
    r"|\baprender\w*\s+a\s+(?:usar|manejar|montar|navegar)\w*\b",
    re.IGNORECASE,
)
_RECREATIONAL_SHOPPING_RE = re.compile(
    r"\bd[oó]nde\s+(?:puedo\s+)?comprar\w*\b",
    re.IGNORECASE,
)

_UNAMBIGUOUS_OFF_TOPIC_PATTERNS: tuple[re.Pattern[str], ...] = (
    _CREATE_VISUAL_RE,
    _CREATIVE_WRITING_RE,
    _PROGRAMMING_RE,
    _WEATHER_FORECAST_RE,
    _SPORTS_RESULTS_RE,
    _GENERAL_GEOGRAPHY_RE,
    _HOTEL_RECOMMENDATION_RE,
    _REAL_ESTATE_PRICE_RE,
    _RECIPE_REQUEST_RE,
    _TRAINING_PRACTICE_RE,
    _RECREATIONAL_SHOPPING_RE,
)


def _has_unambiguous_off_topic_intent(text: str) -> bool:
    """Familia #5: solicitud inequívocamente ajena (contenido creativo,
    programar software, clima, deportes, geografía general, recomendar
    hoteles, precios de inmuebles, recetas, entrenar/aprender por ocio,
    comprar por ocio). Nunca se convierte en in_scope, sin importar qué
    señales costeras o jurídicas también estén presentes."""
    return any(pattern.search(text) for pattern in _UNAMBIGUOUS_OFF_TOPIC_PATTERNS)


# --- Familia #7: seguimiento que hereda contexto del historial -------------
#
# Marcadores anafóricos "fuertes" (se refieren explícitamente al mismo tema
# ya discutido: "también", "aplica", "eso", "lo mismo", "mencionado") ceden
# tanto el contexto costero como la intención jurídica desde el historial
# combinado. Un marcador "débil" (una "y" inicial genérica, que también
# podría introducir un tema nuevo y no relacionado) solo hereda el contexto
# costero; la intención jurídica se vuelve a evaluar sobre la pregunta
# ACTUAL, ya con ese contexto disponible — así "¿Y puedo hacerlo mientras
# deciden?" cuenta el modal "puedo hacerlo" en cuanto hay contexto costero,
# sin heredar ciegamente la intención jurídica de un historial no
# relacionado (lo que evitaría, p. ej., que "¿Y qué hora es en Bogotá?"
# se cuele como in_scope solo por aparecer después de una consulta costera).
_STRONG_FOLLOW_UP_RE = re.compile(
    r"\b(ese|esa|eso|esos|esas|all[ií]|tambi[eé]n|lo\s+mismo|eso\s+mismo|"
    r"anterior|mencionad[oa]s?|dich[oa]s?|aplica(?:r[ií]a)?)\b",
    re.IGNORECASE,
)
_WEAK_FOLLOW_UP_RE = re.compile(r"^\s*[¿?¡!]*\s*y\b", re.IGNORECASE)
_TOPIC_SWITCH_RE = re.compile(
    r"^[¿?¡!\s]*(?:cambiando\s+de\s+tema|otro\s+tema|otra\s+pregunta)\b",
    re.IGNORECASE,
)
_PLAN_REFERENCE_RE = re.compile(r"\b(?:ese|dicho)\s+plan\b", re.IGNORECASE)
_EXPLICIT_PLAN_NAME_RE = re.compile(
    r"\b(?:ese|dicho)\s+plan\s+(?:"
    r"(?:denominado|llamado|titulado)\s+(?:[«\"“']\s*)?\w"
    r"|[«\"“']\s*\w[^»\"”'\n]*[»\"”']"
    r"|(?-i:de\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+"
    r"(?:\s+(?:de|del|la|el|las|los|y))*\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)\b"
    r")",
    re.IGNORECASE,
)


def _is_contextual_plan_reference(question: str) -> bool:
    """Detecta el seguimiento acotado que necesita identificar un plan.

    La cita normativa o el instrumento nombrado en la propia pregunta
    permiten buscar evidencia sin exigir un historial anterior. No se
    interpreta cualquier demostrativo como una referencia ambigua.
    """
    return bool(
        _PLAN_REFERENCE_RE.search(question)
        and not _NUMBERED_NORM_REFERENCE_RE.search(question)
        and not _COASTAL_INSTRUMENT_RE.search(question)
        and not _EXPLICIT_PLAN_NAME_RE.search(question)
    )


def _inherit_context_from_history(
    clean_question: str,
    history_context: str,
    *,
    coastal: bool,
    legal: bool,
) -> tuple[bool, bool]:
    """Familia #7: si la pregunta es un seguimiento y el historial reciente
    contiene una consulta costera válida, hereda el contexto costero y/o
    jurídico que falte. Devuelve el par ``(coastal, legal)`` actualizado.

    Una pregunta expresamente ajena nunca llega aquí: las familias #5 y #6
    ya se evalúan antes en _fallback() y retornan de inmediato.
    """
    if coastal and legal:
        return coastal, legal
    if not history_context or _TOPIC_SWITCH_RE.match(clean_question):
        return coastal, legal

    strong_marker = bool(_STRONG_FOLLOW_UP_RE.search(clean_question))
    weak_marker = bool(_WEAK_FOLLOW_UP_RE.search(clean_question))
    if not (strong_marker or weak_marker or legal):
        return coastal, legal

    combined = f"{history_context}\n{clean_question}"
    if not coastal:
        coastal = _has_coastal_signal(combined)

    if not legal and coastal:
        if strong_marker:
            # Marcador fuerte: el historial completo puede aportar tanto el
            # contexto como la intención jurídica ("¿también aplica a los
            # pescadores?" hereda el "necesito autorización..." anterior).
            legal = _has_legal_signal(combined, coastal=True)
        else:
            # Marcador débil o señal jurídica propia: solo se reevalúa la
            # pregunta actual, ya con el contexto costero disponible.
            legal = _has_legal_signal(clean_question, coastal=True)

    return coastal, legal


_CALENDAR_DEADLINE_RE = re.compile(
    r"\b(?:qu[eé]\s+d[ií]a|(?:en\s+)?qu[eé]\s+fecha|fecha\s+exacta|"
    r"fecha(?=\s+de\s+vencimiento))\b[^?.!]{0,100}"
    r"\b(?:vence|vencimiento|expira|termina)\b",
    re.IGNORECASE,
)
_MISSING_START_DATE_RE = re.compile(
    r"\b(?:no\s+(?:tengo|conozco|recuerdo|s[eé])|desconozco)\s+la\s+fecha\s+"
    r"(?:de(?:l|\s+(?:ese|este|dicho))?\s+requerimiento|"
    r"de\s+(?:la\s+)?notificaci[oó]n\s+"
    r"de(?:l|\s+(?:ese|este|dicho))?\s+requerimiento)\b",
    re.IGNORECASE,
)
_JUDICIAL_REFERENCE_RE = re.compile(
    r"\b(?:aquell[ao]|es[ae]|dich[oa]|mencionad[oa])\s+"
    r"(?:acci[oó]n\s+popular|sentencia|providencia|fallo)\b",
    re.IGNORECASE,
)
_JUDICIAL_ORDER_RE = re.compile(
    r"\b(?:orden(?:[oó]|[ea]s?)?|imparti[oó]|plazo|mandat[oa]s?)\b", re.IGNORECASE
)
# Identificadores aportados, no prueba de identidad o instancia documental.
_FULL_JUDICIAL_DOCKET_RE = re.compile(r"(?<![\w-])\d(?:[- ]?\d){21,22}(?![\w-])")
_NAMED_JUDICIAL_DECISION_RE = re.compile(
    r"\b(?:sentencia|fallo|providencia)\s+de\s+"
    r"(?!(?:la\s+)?(?:(?:primera|segunda|[uú]nica)\s+instancia|"
    r"apelaci[oó]n|casaci[oó]n|revisi[oó]n|fecha)\s+del?\s+\d{1,2}\b)"
    r"[^\n.?!;]{3,160}?\s+"
    r"del?\s+\d{1,2}\s+de\s+[a-záéíóú]+\s+de\s+\d{4}\b",
    re.IGNORECASE,
)
_ATTACHED_DOCKET_LABEL_RE = re.compile(
    r"\s*[,;(]?\s*(?:con\s+)?(?:el\s+)?radicado\s*:?\s*", re.IGNORECASE
)


def _judicial_reference_keys(text: str) -> set[str]:
    """Cuenta referencias aportadas, uniendo sólo el radicado adjunto explícito."""
    dockets = list(_FULL_JUDICIAL_DOCKET_RE.finditer(text))
    references = {re.sub(r"[- ]", "", match.group()) for match in dockets}
    for named in _NAMED_JUDICIAL_DECISION_RE.finditer(text):
        attached = any(
            docket.start() >= named.end()
            and _ATTACHED_DOCKET_LABEL_RE.fullmatch(text[named.end() : docket.start()])
            for docket in dockets
        )
        if not attached:
            references.add(" ".join(named.group().casefold().split()))
    return references


# Estos intercambios son locales: no heredan hechos del asistente ni de una
# expansión. El serializador del grafo mantiene cada cuerpo en una sola línea.
_UNSPECIFIED_ACTIVITY_RE = re.compile(
    r"^[¿?¡!\s]*(?:(?:hola|ola)[,\s]+)?(?:puedo|podemos|se\s+puede)\s+"
    r"(?:hacer|aser|realizar)\s+(?:esto|eso|aquello)"
    r"(?:\s+en\s+(?:la|una|esa)\s+(?:playa|zona\s+costera))?[?!.\s]*$",
    re.IGNORECASE,
)
_CONCRETE_ACCESS_RE = re.compile(
    r"^[¿?\s]*(?:(?:hola|ola)[,\s]+)?(?:un|una|el|la|mi)\s+"
    r"(?:hotel|particular|empresa|vecino|propietario)\b.*"
    r"\b(?:puso|coloc[oó]|instal[oó]|cerr[oó]|bloque[oó]|no\s+deja|impide)\b",
    re.IGNORECASE,
)
_ACCESS_PLACE_REPLY_RE = re.compile(
    r"^\s*(?:(?:es|est[aá]|ocurre|sucede)\s+)?en\s+([^?\n]{2,100}?)[.!]?\s*$",
    re.IGNORECASE,
)
_ACCESS_PLACE_REQUEST_RE = re.compile(
    r"(?:en\s+qu[eé]\s+(?:municipio|playa|lugar)|"
    r"d[oó]nde\s+(?:ocurre|est[aá]|se\s+encuentra)|ubicaci[oó]n)",
    re.IGNORECASE,
)
_ACCESS_FOLLOWUP_RE = re.compile(
    r"^[¿?\s]*(?:y\s+)?(?:qu[eé]\s+puedo\s+hacer|qu[eé]\s+hago)"
    r"(?:\s+si\s+no\s+(?:la|lo|las|los)\s+(?:quitan|retiran|abren)|"
    r"\s+(?:con|sobre)\s+(?:esa|la)\s+(?:cerca|barrera))?[?!.\s]*$",
    re.IGNORECASE,
)
_ACCESS_CASE_PLACE_RE = re.compile(
    r"\b(?:en|(?:playa|municipio|ciudad|distrito)\s+de)\s+([^?!.\n]+?)"
    r"(?=\s+(?:puso|coloc[oó]|instal[oó]|cerr[oó]|bloque[oó]|(?:y\s+)?no\s+deja|impide)\b|"
    r"\s*(?:[,;]\s*)?¿|[,;]\s*(?:qu[eé]|c[oó]mo|d[oó]nde|qui[eé]n|cu[aá]l(?:es)?)\b|"
    r"[?!.\n]|$)",
    re.IGNORECASE,
)
_MULTIPLE_ACCESS_CASES_RE = re.compile(
    r"\b(?:otro|otra|dos|ambos|ambas)\s+(?:hoteles?|playas?|casos?|cercas?|barreras?|"
    r"particulares?|empresas?|vecinos?|propietarios?)\b",
    re.IGNORECASE,
)


def _history_turns(history_context: str) -> list[tuple[str, str]]:
    return [
        ("Truncado" if truncated else role, text)
        for role, truncated, text in re.findall(
            r"^(Usuario|Asistente)( \(truncado\))?: ([^\n]*)", history_context, re.MULTILINE
        )
    ]


_EXPLANATORY_ACTION_PATTERN = r"explic\w*|interpret\w*|analiz\w*|compar\w*|resum\w*|describ\w*"
_ACCESS_NEW_QUERY_RE = re.compile(
    rf"\b(?:{_EXPLANATORY_ACTION_PATTERN}|dime|dinos|indica\w*|aclara\w*|"
    r"quiero|quisiera|pued[eo]|podemos|debo|debe|necesit\w*)\b",
    re.IGNORECASE,
)
_ARTICLE_NUMBER_RE = re.compile(r"\bart[ií]culo\s+\d+(?:\.\d+)*\b", re.IGNORECASE)
_GENERAL_NORMATIVE_EFFECT_RE = re.compile(
    rf"\b(?:{_EXPLANATORY_ACTION_PATTERN}|dice|establece|dispone|prev[eé]|permite|"
    r"proh[ií]be|conced\w*|otorg\w*|signific\w*|mencion\w*|puede(?:n)?|"
    r"derech\w*|propiedad|dominio|efect\w*|alcance)\b",
    re.IGNORECASE,
)
_LOCAL_PROCEDURE_NOUN_PATTERN = (
    r"(?:tr[aá]mites?|requisitos?|procedimientos?)\s+(?:municipal\w*|local\w*)"
)
# These are current request frames, not past descriptions embedded in prose.
_LOCAL_PROCEDURE_REQUEST_RE = re.compile(
    r"(?:^|[¿?!;.,\n]|\by\b)\s*"
    r"(?:(?:dime|dinos|indica(?:me)?)\s+(?:(?:qu[eé]|cu[aá]l(?:es)?)\s+(?:(?:es|son)\s+)?)?|"
    r"(?:qu[eé]|cu[aá]l(?:es)?)\s+(?:(?:es|son)\s+)?|"
    r"(?:necesito|quiero|quisiera|debo)\s+(?:(?:conocer|saber|cumplir|seguir|iniciar|presentar|realizar)\s+)?"
    r"(?:(?:qu[eé]|cu[aá]l(?:es)?)\s+(?:(?:es|son)\s+)?)?|"
    r"c[oó]mo\s+(?:se\s+)?(?:(?:debo|debe|puedo|puede)\s+)?"
    r"(?:iniciar|inicio|inicia|inician|cumplir|cumplo|cumple|cumplen|"
    r"presentar|presento|presenta|presentan|realizar|realizo|realiza|realizan)\s+|"
    r"(?:explica|explique|interpreta|interprete|analiza|analice|compara|compare|"
    r"resume|resuma|describe|describa)\s+(?:(?:qu[eé]|cu[aá]les\s+son)\s+)?)"
    rf"(?:(?:el|la|los|las|un|una|unos|unas)\s+)?{_LOCAL_PROCEDURE_NOUN_PATTERN}\b",
    re.IGNORECASE,
)
_LOCAL_ACCESS_ACTION_RE = re.compile(
    r"\b(?:(?:ante|a)\s+(?:qu[eé]\s+(?:autoridad|entidad|oficina)|qui[eé]n)|"
    r"(?:d[oó]nde|c[oó]mo)\s+(?:(?:debo|puedo|hay\s+que)\s+)?"
    r"(?:denunci\w*|reclam\w*|present\w*|retir\w*|quit\w*)|"
    r"qu[eé]\s+(?:puedo|debo)\s+hacer|"
    r"(?:qui[eé]n|qu[eé]\s+(?:autoridad|entidad))\s+"
    r"(?:(?:debe|puede|tiene\s+que)\s+)?(?:retirar|quitar|intervenir|"
    r"ordenar\s+(?:que\s+(?:la|lo|las|los)\s+(?:quite[n]?|retire[n]?|abra[n]?)|"
    r"(?:el|la)\s+(?:retiro|retirada|apertura))))\b",
    re.IGNORECASE,
)


_ACCESS_NON_LOCATION_VALUES = frozenset(
    [
        "la playa",
        "una playa",
        "el hotel",
        "un hotel",
        "ese lugar",
        "el otro caso",
        "general",
        "particular",
        "este caso",
        "temporada alta",
        "temporada baja",
        "vacaciones",
    ]
)


def _general_normative_access_question(question: str) -> bool:
    """A named rule/effect does not need a town; a request for local action can."""
    return bool(
        (_NUMBERED_NORM_REFERENCE_RE.search(question) or _ARTICLE_NUMBER_RE.search(question))
        and _GENERAL_NORMATIVE_EFFECT_RE.search(question)
        and not (
            _LOCAL_PROCEDURE_REQUEST_RE.search(question) or _LOCAL_ACCESS_ACTION_RE.search(question)
        )
    )


def _access_place_value(place: str) -> str | None:
    """Validate only a location value, not an entire case or new request."""
    place = place.strip(" .!")
    if (
        _has_inland_or_unrelated_context(place)
        or _has_legal_intent(place)
        or _ACCESS_NEW_QUERY_RE.search(place)
        or re.search(
            r"\b(?:ley|decreto|resoluci[oó]n|sentencia|providencia|fallo|radicado|art[ií]culo|concepto)\b",
            place,
            re.IGNORECASE,
        )
        or re.fullmatch(
            r"(?:pocas\s+palabras|palabras\s+(?:sencillas?|simples?|claras?)|"
            r"t[eé]rminos\s+(?:sencillos?|simples?|generales?))",
            place,
            re.IGNORECASE,
        )
        or not re.search(r"[a-záéíóúñ]", place, re.IGNORECASE)
        or place.casefold() in _ACCESS_NON_LOCATION_VALUES
    ):
        return None
    return place


def _access_place_reply(question: str) -> str | None:
    """A complete reply must contain only the supplied location."""
    match = _ACCESS_PLACE_REPLY_RE.fullmatch(question)
    return _access_place_value(match[1]) if match else None


def _concrete_access_case(question: str) -> bool:
    return bool(
        _CONCRETE_ACCESS_RE.search(question)
        and _ACCESS_BLOCK_RE.search(question)
        and _has_coastal_signal(question)
        and not _MULTIPLE_ACCESS_CASES_RE.search(question)
    )


def _has_access_place(question: str) -> bool:
    """A request tail does not erase a place already present in the case."""
    for candidate in _ACCESS_CASE_PLACE_RE.findall(question):
        request = _ACCESS_NEW_QUERY_RE.search(candidate)
        if request is not None:
            prefix = candidate[: request.start()].rstrip()
            if not prefix.endswith((",", ";")):
                continue
            candidate = prefix.rstrip(",; ")
        if _access_place_value(candidate) is not None:
            return True
    return False


def _pending_access_case(turns: list[tuple[str, str]]) -> str | None:
    """Walk only a contiguous chain of complete location clarifications."""
    end = len(turns)
    while end >= 2:
        prior = turns[end - 2 : end]
        if [role for role, _ in prior] != [
            "Usuario",
            "Asistente",
        ] or not _ACCESS_PLACE_REQUEST_RE.search(prior[1][1]):
            return None
        question = prior[0][1]
        if _MULTIPLE_ACCESS_CASES_RE.search(question):
            return None
        if _concrete_access_case(question):
            return question
        reply = _ACCESS_PLACE_REPLY_RE.fullmatch(question)
        if reply is None or reply[1].strip(" .!").casefold() not in _ACCESS_NON_LOCATION_VALUES:
            return None
        end -= 2
    return None


def _is_access_place_fragment(question: str, history_context: str) -> bool:
    if _access_place_reply(question) is not None:
        return True
    match = _ACCESS_PLACE_REPLY_RE.fullmatch(question)
    return bool(
        match
        and _pending_access_case(_history_turns(history_context))
        and (
            match[1].strip(" .!").casefold() in _ACCESS_NON_LOCATION_VALUES
            or _has_inland_or_unrelated_context(match[1])
        )
    )


def _access_contextual_question(question: str, history_context: str) -> str | None:
    """Resolve a place or follow-up through contiguous clarification replies."""
    turns = _history_turns(history_context)
    if _access_place_reply(question) is not None:
        if prior_case := _pending_access_case(turns):
            contextual = prior_case + "\nUbicación indicada por el usuario: " + question
            return contextual if len(contextual) <= 4000 else None
    elif _ACCESS_FOLLOWUP_RE.fullmatch(question):
        prior = turns[-2:]
        if (
            len(prior) == 2
            and [role for role, _ in prior] == ["Usuario", "Asistente"]
            and _access_place_reply(prior[0][1]) is not None
            and (prior_case := _pending_access_case(turns[:-2])) is not None
        ):
            contextual = prior_case + "\n" + prior[0][1] + "\nSeguimiento: " + question
            return contextual if len(contextual) <= 4000 else None
    return None


# El lugar no acredita por sí solo la actividad. Excluye las palabras
# genéricas que podrían coincidir aunque la reformulación cambiara el asunto.
_LOCATION_GENERIC_WORDS = frozenset(
    "ahora ante antes costa costera costero cual cuales cuando donde "
    "despues esta este esto hacer hace lugar mar municipio para permiso playa playas "
    "puede pueden puedo quiero saber sobre tengo tiene una zona zonas".split()
)


def _location_words(text: str) -> set[str]:
    # Una tilde de acentuación o la puntuación de la hora no cambian el dato.
    folded = normalize("NFC", normalize("NFD", text.casefold()).replace("\u0301", ""))
    text = re.sub(r"\b([ap])\.?\s*m\b\.?", r"\1m", folded)
    return set(re.findall(r"[^\W_]+", text))


def _location_completes_coastal_question(
    result: EnrichedQuery, place: str, turns: list[tuple[str, str]]
) -> bool:
    """Acredita una reformulación de lugar con el último turno del usuario."""
    if result.route != "in_scope" or not turns:
        return False
    recent = turns[:-1] if turns[-1][0] == "Asistente" else turns
    if not recent or recent[-1][0] != "Usuario":
        return False
    previous = recent[-1][1]
    if (
        not _has_coastal_signal(previous)
        or _has_unambiguous_off_topic_intent(previous)
        or _MULTIPLE_ACCESS_CASES_RE.search(previous)
        or not _has_coastal_signal(result.standalone_question)
    ):
        return False

    place_words = _location_words(place)
    activity_words = {
        word
        for word in _location_words(previous) - place_words - _LOCATION_GENERIC_WORDS
        if word.isalpha() and len(word) >= 4
    }
    standalone_words = _location_words(result.standalone_question)
    return (
        place_words <= standalone_words
        and bool(activity_words & standalone_words)
        and place_words <= _location_words(result.expanded_query)
    )


def clarification_reason(
    question: str, history_context: str = "", *, analysis: EnrichedQuery | None = None
) -> ClarificationReason | None:
    """Pide sólo datos explícitamente ausentes en preguntas jurídico-costeras.

    La pregunta original conserva precedencia sobre expansiones e historial.
    Sólo una reformulación de ubicación acreditada puede resolver una aclaración
    con el análisis. No calcula plazos ni acredita que exista una providencia.
    """
    if _has_unambiguous_off_topic_intent(question) or _is_meta_question(question):
        return None
    contextual = _access_contextual_question(question, history_context)
    turns = _history_turns(history_context)
    if _is_access_place_fragment(question, history_context) and contextual is None:
        place = _access_place_reply(question)
        if (
            analysis is not None
            and place is not None
            and _location_completes_coastal_question(analysis, place, turns)
        ):
            return None
        return (
            "access_location"
            if _pending_access_case(turns) and not _has_inland_or_unrelated_context(question)
            else "activity"
        )
    if _ACCESS_FOLLOWUP_RE.fullmatch(question) and any(
        role == "Truncado" for role, _ in turns[-4:]
    ):
        return "activity"
    previous_activity = bool(
        turns
        and any(
            role == "Usuario"
            and _has_coastal_signal(text)
            and _MODAL_ACTIVITY_RE.search(text)
            and not _UNSPECIFIED_ACTIVITY_RE.fullmatch(text)
            and not re.search(r"\b(?:o|u|dos|ambos|ambas)\b", text, re.IGNORECASE)
            for role, text in turns[-2:]
        )
    )
    if (
        _has_coastal_signal(question)
        and _UNSPECIFIED_ACTIVITY_RE.fullmatch(question)
        and not previous_activity
    ):
        return "activity"
    effective_question = contextual or question
    if (
        contextual is None
        and _concrete_access_case(effective_question)
        and not _has_access_place(effective_question)
        and not _general_normative_access_question(effective_question)
    ):
        return "access_location"
    coastal = _has_coastal_signal(question)
    legal = _has_legal_signal(question, coastal=coastal)
    coastal, legal = _inherit_context_from_history(
        question, history_context, coastal=coastal, legal=legal
    )
    if not (coastal and legal):
        return None
    if _CALENDAR_DEADLINE_RE.search(question) and _MISSING_START_DATE_RE.search(question):
        return "start_date"
    if not (_JUDICIAL_REFERENCE_RE.search(question) and _JUDICIAL_ORDER_RE.search(question)):
        return None
    references = _judicial_reference_keys(question)
    if references:
        return None if len(references) == 1 else "judicial_reference"
    references = _judicial_reference_keys(history_context)
    return None if len(references) == 1 else "judicial_reference"


def _is_deterministic_terminal(question: str) -> bool:
    """``True`` cuando ``_fallback()`` produce, para ``question`` sola, una
    ruta terminal determinista que NO depende del historial: familia #5
    (solicitud inequívocamente ajena -> ``out_of_scope``) o familia #6
    (conversación/meta-pregunta -> ``conversation``).

    ``_fallback()`` evalúa estas dos familias sobre ``clean_question`` en
    solitario, ANTES de invocar ``_inherit_context_from_history()`` — ningún
    historial, por extenso que sea, puede cambiar su resultado. Por eso (y
    solo por eso) es seguro que ``enrich_query``/``enrich_query_async``
    salten la llamada al LLM en estos dos casos exclusivamente: para
    cualquier otra ruta (``in_scope``, ``needs_clarification``, o un
    ``out_of_scope`` que no venga de la familia #5) el historial sí puede
    cambiar el resultado, así que el LLM debe seguir evaluándose.
    """
    clean_question = question.strip()
    return _has_unambiguous_off_topic_intent(clean_question) or _is_meta_question(clean_question)


def _fallback(question: str, history_context: str = "") -> EnrichedQuery:
    """Clasificación conservadora usada si el LLM falla o está deshabilitado.

    Política de precedencia, expresada sobre las siete familias descritas
    arriba:
    1. solicitud inequívocamente ajena (familia #5) -> ``out_of_scope``
       SIEMPRE, sin excepción por combinación costera+jurídica.
    2. saludo/meta-pregunta completa (familia #6) -> ``conversation``.
    3. referencia a un plan sin identificación propia ni historial
       jurídico-costero pertinente -> ``needs_clarification``.
    4. consulta regulatoria referida al REMAC 5 -> ``in_scope``, con normativa.
    5. seguimiento que hereda contexto del historial (familia #7).
    6. contexto costero (familias #1-#3) + intención jurídica/regulatoria
       (familia #4) -> ``in_scope``.
    7. una sola señal (costera o jurídica, sin la otra) ->
       ``needs_clarification``.
    8. ausencia de cualquier señal pertinente -> ``out_of_scope``.
    """
    clean_question = question.strip()

    if _has_unambiguous_off_topic_intent(clean_question):
        return EnrichedQuery(
            route="out_of_scope",
            standalone_question=clean_question,
            expanded_query=clean_question,
            doc_types=[],
        )

    if _is_meta_question(clean_question):
        return EnrichedQuery(
            route="conversation",
            standalone_question=clean_question,
            expanded_query=clean_question,
            doc_types=[],
        )

    if _is_contextual_plan_reference(clean_question):
        # El historial pertinente permite al analizador resolver la
        # referencia; no acredita por sí mismo un plan o un plazo únicos.
        history_coastal = _has_coastal_signal(history_context)
        history_legal = _has_legal_signal(history_context, coastal=history_coastal)
        if not (history_coastal and history_legal):
            return EnrichedQuery(
                route="needs_clarification",
                standalone_question=clean_question,
                expanded_query=clean_question,
                doc_types=[],
            )

    if clarification_reason(clean_question, history_context) is not None:
        return EnrichedQuery(
            route="needs_clarification",
            standalone_question=clean_question,
            expanded_query=clean_question,
            doc_types=[],
        )

    if (
        _REMAC_5_REFERENCE_RE.search(clean_question)
        and not _has_inland_or_unrelated_context(clean_question)
        and (_has_legal_intent(clean_question) or _APPROVAL_AUTHORITY_RE.search(clean_question))
    ):
        return EnrichedQuery(
            route="in_scope",
            standalone_question=clean_question,
            expanded_query=clean_question,
            doc_types=["normativa"],
        )

    contextual = _access_contextual_question(clean_question, history_context)
    effective_question = contextual or clean_question
    coastal = _has_coastal_signal(effective_question)
    legal = _has_legal_signal(effective_question, coastal=coastal)
    coastal, legal = _inherit_context_from_history(
        clean_question, history_context, coastal=coastal, legal=legal
    )

    if coastal and legal:
        route: QueryRoute = "in_scope"
    elif coastal or legal:
        route = "needs_clarification"
    else:
        route = "out_of_scope"

    return EnrichedQuery(
        route=route,
        standalone_question=effective_question,
        expanded_query=effective_question,
        doc_types=["jurisprudencia", "normativa"] if route == "in_scope" else [],
    )


_FOLLOWUP_FILLER = frozenset(
    "a al de del el la los las en por para con un una unos unas y o si hay es soy "
    "somos fue me nos se mi mis su sus que cual cuales como donde cuando quien esto "
    "eso ese esa lo le te mismo misma".split()
)
_ACTIVITY_TIME_WORDS = frozenset(
    "dia dias manana tarde noche nocturna nocturno horario horas am pm".split()
)
_INFINITIVE_WITH_PRONOUN_RE = re.compile(r"(\w{2,}(?:ar|er|ir))(?:me|te|se|nos|os|lo|la|los|las)")


def _followup_terms(text: str) -> set[str]:
    return {
        _INFINITIVE_WITH_PRONOUN_RE.sub(r"\1", word, count=1)
        if _INFINITIVE_WITH_PRONOUN_RE.fullmatch(word)
        else word
        for word in _location_words(text) - _FOLLOWUP_FILLER
    }


def _resolve_accepted_followup(
    result: EnrichedQuery, question: str, accepted_search: str | None
) -> EnrichedQuery | None:
    """Promueve solo una reformulación fundada en un turno admitido por el grafo."""
    if not accepted_search or result.route not in {"needs_clarification", "conversation"}:
        return None

    standalone = result.standalone_question
    if (
        _TOPIC_SWITCH_RE.match(question)
        or _is_contextual_plan_reference(question)
        or _is_contextual_plan_reference(standalone)
        or _is_deterministic_terminal(standalone)
        or not _has_coastal_signal(standalone)
        or clarification_reason(standalone) is not None
    ):
        return None

    previous_places = _location_words(" ".join(_ACCESS_CASE_PLACE_RE.findall(accepted_search)))
    activity = {
        word
        for word in _followup_terms(accepted_search)
        - previous_places
        - _LOCATION_GENERIC_WORDS
        - _ACTIVITY_TIME_WORDS
        if word.isalpha()
    }
    new_data = _followup_terms(question)
    rewritten = _followup_terms(standalone)
    if (
        not activity
        or not new_data - _LOCATION_GENERIC_WORDS
        or not (activity | new_data) <= rewritten
    ):
        return None

    promoted = EnrichedQuery(
        route="in_scope",
        standalone_question=standalone,
        expanded_query=result.expanded_query,
        doc_types=result.doc_types or ["jurisprudencia", "normativa"],
    )
    promoted._resolved_followup = True
    return promoted


def _apply_domain_guard(
    result: EnrichedQuery,
    question: str,
    history_context: str,
    *,
    accepted_search: str | None = None,
) -> EnrichedQuery:
    """Corrige errores evidentes del clasificador sin sustituir el análisis
    semántico del LLM salvo en los casos deterministas cubiertos por la
    heurística. Reutiliza exactamente las mismas funciones de familia que
    ``_fallback()``: ninguna regla de aquí abajo mantiene su propia copia de
    las señales.

    La ubicación de seguimiento puede acreditar una reformulación del modelo
    cuando la pregunta autosuficiente conserva la actividad y ambos campos
    incluyen el lugar aportado.

    Precedencia:
    1. Conversación/meta-pregunta completa (familia #6) fuerza
       ``conversation``.
    2. Solicitud inequívocamente ajena (familia #5) fuerza ``out_of_scope``,
       incluso si el modelo dijo ``in_scope`` — y nunca al revés: esta regla
       ni siquiera examina ``result.route``, así que la mera aparición de
       términos jurídicos o costeros dentro de una solicitud creativa no
       puede anular un ``out_of_scope`` correcto del modelo.
    3. Una referencia a un plan sin contexto suficiente solicita aclaración;
       con historial pertinente conserva la aclaración del modelo.
    4. Una combinación de alta confianza entre contexto costero (familias
       #1-#3) y propósito jurídico (familia #4) corrige un falso negativo
       del modelo a ``in_scope``.
    5. Una actividad acuática ambigua con contexto interior (familias #2+#3)
       nunca produce ``in_scope`` en la heurística — por construcción de
       ``_has_coastal_signal()`` — así que la regla 4 nunca puede forzar
       ``in_scope`` en ese caso.
    6. Si la heurística no tiene suficiente certeza (``needs_clarification``
       o un ``out_of_scope`` que no proviene de una señal ajena
       inequívoca), se conserva el análisis semántico del LLM tal cual,
       incluyendo un ``in_scope`` del modelo para un caso ambiguo que la
       heurística no pudo resolver por sí sola.
    """
    heuristic = _fallback(question, history_context)
    clean_question = question.strip()

    if heuristic.route == "conversation":
        return heuristic

    if _has_unambiguous_off_topic_intent(clean_question):
        return heuristic

    if promoted := _resolve_accepted_followup(result, clean_question, accepted_search):
        return promoted

    if clarification_reason(clean_question, history_context, analysis=result) is not None:
        return heuristic

    if _is_contextual_plan_reference(clean_question) and heuristic.route == "needs_clarification":
        return heuristic
    if _PLAN_REFERENCE_RE.search(clean_question) and result.route == "needs_clarification":
        return result

    if contextual := _access_contextual_question(question, history_context):
        return EnrichedQuery(
            route=heuristic.route,
            standalone_question=contextual,
            expanded_query=contextual,
            doc_types=(result.doc_types or heuristic.doc_types)
            if heuristic.route == "in_scope"
            else [],
        )
    if heuristic.route == "in_scope" and result.route != "in_scope":
        return EnrichedQuery(
            route="in_scope",
            standalone_question=result.standalone_question,
            expanded_query=result.expanded_query,
            doc_types=result.doc_types or heuristic.doc_types,
        )

    return result
