"""Ámbito documentado de las normas del Gold, para presentar las fuentes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from unicodedata import normalize

_REGISTRY_PATH = Path(__file__).with_name("ambitos_normativos.v1.json")


_LOCAL_ACTS = frozenset(
    {
        "Decreto 075 de 2013",
        "Decreto 1431 de 2024",
        "Decreto 1811 de 2015",
        "Decreto 2319 de 2025",
        "Decreto 376 de 2015",
        "Decreto 415 de 2017",
        "Decreto 803 de 2004",
    }
)


@dataclass(frozen=True)
class TerritorialScope:
    label: str
    local: bool


def _identity_part(value: str) -> str:
    return normalize("NFC", value.replace("\ufffd", "")).strip()


@cache
def _territorial_registry() -> dict[tuple[str, str], TerritorialScope]:
    registry: dict[tuple[str, str], TerritorialScope] = {}
    with _REGISTRY_PATH.open(encoding="utf-8") as handle:
        for entry in json.load(handle)["actos"]:
            act = _identity_part(entry["acto"])
            scope = entry["ambito"].strip()
            if not act or not scope or scope.casefold() == "no verificado":
                raise ValueError(
                    "El registro territorial contiene una identidad o un ámbito vacío."
                )
            for source in entry["fuentes"]:
                key = (act, _identity_part(source))
                if not key[1] or key in registry:
                    raise ValueError(f"Identidad duplicada o incompleta en el registro: {act}")
                registry[key] = TerritorialScope(
                    scope.removesuffix(" (distrital)"), act in _LOCAL_ACTS
                )
    return registry


def territorial_scope(act: object, source: object) -> TerritorialScope | None:
    """Resuelve por identidad de acto y fuente. Omite el rótulo si falta respaldo."""
    if not isinstance(act, str) or not isinstance(source, str):
        return None
    return _territorial_registry().get((_identity_part(act), _identity_part(source)))
