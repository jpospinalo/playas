"""Completa pasajes normativos con el orden acreditado de sus fragmentos."""

from collections import Counter
from collections.abc import Iterable

from langchain_core.documents import Document

from .vigencia import CONTROL, TemporalScope

# Encabezados sin cuerpo revisados en el Gold. Se cotejan tanto el literal
# como la identidad para no clasificar como título una regla breve.
_TITLE_ONLY = {
    ("Decreto 1431 de 2024", "_s17_art12_c7"): "## Horario de las playas del Distrito de Turbo",
    ("Decreto 1431 de 2024", "_s20_art16_c15"): "## 17.2. Requisitos socioculturales",
    ("Decreto 1431 de 2024", "_s21_art18_c4"): "## PLAYA RURAL",
    ("Decreto 376 de 2015", "_s9_art9_c26"): "## ARTÍCULO 11.\nRequisitos ambientales.",
    ("Decreto 376 de 2015", "_s9_art9_c35"): "## ARTÍCULO 13.\nRequisitos económicos.",
}

_Position = tuple[str, int, int]


def is_title_only(doc: Document) -> bool:
    if doc.metadata.get("doc_type") != "normativa":
        return False
    norma = doc.metadata.get("norma")
    if not isinstance(norma, str):
        return False
    identifier = str(doc.metadata.get("chunk_id") or "")
    _, separator, suffix = identifier.rpartition("_s")
    return _TITLE_ONLY.get((norma, separator + suffix)) == doc.page_content.strip()


def _position(doc: Document) -> _Position | None:
    meta = doc.metadata
    if meta.get("doc_type") != "normativa":
        return None
    source, section, chunk = (meta.get(key) for key in ("source", "section_index", "chunk_index"))
    if (
        not isinstance(source, str)
        or not source
        or type(section) is not int
        or type(chunk) is not int
    ):
        return None
    return source, section, chunk


def normative_successors(docs: Iterable[Document]) -> dict[str, Document]:
    """Indexa un vecino inmediato solo con coordenadas inequívocas de la fuente."""
    counts: Counter[_Position] = Counter()
    indexed: dict[_Position, Document] = {}
    for doc in docs:
        if (position := _position(doc)) is not None:
            counts[position] += 1
            indexed[position] = doc

    result = {}
    for position, doc in indexed.items():
        if (
            counts[position] != 1
            or is_title_only(doc)
            or not doc.page_content.rstrip().endswith(":")
        ):
            continue
        source, section, chunk = position
        next_position = (source, section, chunk + 1)
        if counts[next_position] != 1:
            continue
        following = indexed[next_position]
        meta = doc.metadata
        next_meta = following.metadata
        identifier = meta.get("chunk_id")
        next_id = next_meta.get("chunk_id")
        if (
            not identifier
            or not next_id
            or identifier == next_id
            or not meta.get("norma")
            or not meta.get("articulo")
            or any(meta[key] != next_meta.get(key) for key in ("norma", "articulo"))
            or is_title_only(following)
            or not following.page_content.strip()
        ):
            continue
        result[identifier] = following
    return result


def attach_normative_continuations(
    selected: list[Document],
    successors: dict[str, Document],
    vigencia: TemporalScope | None,
) -> list[Document]:
    occupied = {doc.metadata.get("chunk_id") for doc in selected}
    result = []
    for doc in selected:
        following = successors.get(doc.metadata.get("chunk_id", ""))
        if following is not None:
            identifier = following.metadata["chunk_id"]
            eligible = (
                vigencia.permits(following)
                if vigencia is not None
                else following.metadata.get(CONTROL) is not True
            )
            if eligible and identifier not in occupied:
                occupied.add(identifier)
                doc = doc.model_copy(
                    update={
                        "page_content": f"{doc.page_content.rstrip()}\n\n{following.page_content.lstrip()}",
                        "metadata": {**doc.metadata, "continuacion_chunk_id": identifier},
                    }
                )
        result.append(doc)
    return result
