"""Controles de vigencia adicionales al verificador de huellas del paquete."""
import argparse
import collections
import gzip
import json
import unicodedata
from datetime import date
from pathlib import Path

OPEN_END = 100_000_000
CLOSED = {"derogado", "sustituido", "compilado", "apartado", "vigencia_no_verificada"}


def normalized(value):
    return " ".join(unicodedata.normalize("NFC", str(value)).casefold().split())


def parse_date_number(value):
    if type(value) is not int or not 10_000_000 <= value <= 99_999_999:
        raise ValueError("fecha inválida")
    parsed = date(value // 10000, value // 100 % 100, value % 100)
    return parsed


def check(records, policy):
    cutoff = int(date.fromisoformat(policy["fecha_corte"]).strftime("%Y%m%d"))
    permitted_empty = {normalized(s) for s in policy["fuentes_sin_norma"]}
    permitted_versions = {
        (normalized(row["norma"]), normalized(row["articulo"]))
        for row in policy["articulos_con_copia_vigente_permitida"]
    }
    grouping = policy.get("identidad_articulo_por_id", {})
    versioning = policy.get("version_por_id", {})
    versions = collections.defaultdict(set)
    all_ids = set()
    failures = []
    for row in records:
        identifier, meta = row["id"], row["metadata"]
        all_ids.add(identifier)
        if meta.get("doc_type") != "normativa":
            continue
        norm = normalized(meta.get("norma") or "")
        article = normalized(meta.get("articulo") or "")
        source = normalized(meta.get("source") or "")
        if not norm and source not in permitted_empty:
            failures.append({"regla":"norma_vacia","id":identifier})
        controlled = meta.get("vigencia_controlada") is True
        status = meta.get("vigencia_estado")
        start = meta.get("vigencia_inicio_num")
        end = meta.get("vigencia_fin_exclusivo_num")
        closed = status in CLOSED
        if (closed or "vigencia_controlada" in meta) and not controlled:
            failures.append({"regla":"control_de_vigencia_ausente","id":identifier})
            continue
        if controlled:
            try:
                parse_date_number(start)
                if end != OPEN_END:
                    parse_date_number(end)
                if start >= end:
                    raise ValueError("intervalo invertido")
            except ValueError:
                failures.append({"regla":"intervalo_invalido","id":identifier})
                continue
            if closed and end > cutoff:
                failures.append({"regla":"cierre_activo_al_corte","id":identifier})
        if norm and article and (not controlled or start <= cutoff < end):
            identity = (norm, normalized(grouping.get(identifier, article)))
            # Los fragmentos de una misma fuente, artículo e intervalo forman una versión.
            version = versioning.get(identifier, f"{source}|{start}|{end}")
            versions[identity].add(version)
    for (norm, article), items in sorted(versions.items()):
        if len(items) > 1 and (norm, article) not in permitted_versions:
            failures.append({"regla":"versiones_vigentes_duplicadas","norma":norm,"articulo":article,
                             "versiones":sorted(items)})
    for relation in policy["reemplazos"]:
        for target in relation["ids_reemplazo"]:
            if target not in all_ids:
                failures.append({"regla":"reemplazo_ausente","id":target,"relacion":relation["relacion"]})
    for identifier in sorted((set(grouping) | set(versioning)) - all_ids):
        failures.append({"regla":"identidad_de_version_sin_fragmento","id":identifier})
    return {"conforme":not failures,"registros":len(all_ids),"incidencias":failures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path)
    parser.add_argument("politica", type=Path)
    parser.add_argument("recibo", type=Path)
    args = parser.parse_args()
    policy = json.loads(args.politica.read_bytes())
    with gzip.open(args.payload, "rt", encoding="utf-8") as stream:
        records = (row for line in stream if line.strip() and "id" in (row := json.loads(line)))
        result = check(records, policy)
    args.recibo.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return 0 if result["conforme"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
