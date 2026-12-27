"""Coteja el payload con Gold, Silver y Bronze usando la prueba de localización."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import unicodedata


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def compact(text):
    return "".join(char for char in unicodedata.normalize("NFC", text) if char.isalnum())


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def jsonl(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def check(payload, catalogue, proof, layers):
    with gzip.open(payload, "rt", encoding="utf-8") as stream:
        header = json.loads(next(stream))["__manifest__"]
        ordered = list(map(json.loads, stream))
    rows = {record["id"]: record for record in ordered}
    require(len(rows) == len(ordered) == header["records"], "IDs duplicados o conteo del payload distinto")
    sources = catalogue["fuentes"]
    traces = {source["fuente"]: source for source in proof["fuentes"]}
    require(len(traces) == len(proof["fuentes"]) == len(sources), "Fuentes del catálogo y de la prueba distintas")
    seen = set()
    for source in sources:
        trace = traces[source["fuente"]]
        files = {}
        require(set(source["capas"]) == {"gold", "silver", "bronze"}, f"Capas incompletas: {source['fuente']}")
        for layer, entry in source["capas"].items():
            relative = Path(entry["ruta"])
            require(not relative.is_absolute() and ".." not in relative.parts and relative.parts[0] == layer,
                    f"Ruta de capa inválida: {relative}")
            path = layers / relative
            require(sha256(path) == entry["sha256"], f"Huella distinta: {relative}")
            files[layer] = path

        silver = {}
        for section in jsonl(files["silver"]):
            metadata = section["metadata"]
            index = metadata.get("section_index")
            key = ("indice", str(index)) if index is not None else ("articulo", str(metadata.get("articulo", "")))
            silver.setdefault(key, []).append(compact(section["page_content"]))
        bronze = compact(files["bronze"].read_text(encoding="utf-8"))
        locations = {key: (tuple(section["seccion"]), offset) for section in trace["secciones"]
                     for key, offset in (section.get("localizadores") or {}).items()}
        source_ids = set()
        for record in jsonl(files["gold"]):
            identifier = record["metadata"]["chunk_id"]
            require(identifier not in seen and identifier in rows, f"ID inesperado o repetido: {identifier}")
            body = record["page_content"]
            require(record["metadata"] == rows[identifier]["metadata"] and body == rows[identifier]["document"],
                    f"Gold difiere del payload: {identifier}")
            text = compact(body)
            require(bool(text), f"Fragmento sin ancla textual: {identifier}")
            key, (begin, end) = locations[identifier]
            require(0 <= begin < end and any(end <= len(value) and value[begin:end] == text for value in silver[key]),
                    f"Silver difiere: {identifier}")
            begin, end = trace["bronze"]["localizadores"][identifier]
            require(0 <= begin < end <= len(bronze) and bronze[begin:end] == text, f"Bronze difiere: {identifier}")
            source_ids.add(identifier)
            seen.add(identifier)
        require(source_ids == set(source["ids"]) == locations.keys() == trace["bronze"]["localizadores"].keys(),
                f"IDs de capa o localizadores distintos: {source['fuente']}")
    require(seen == rows.keys(), "Gold no cubre todos los IDs del payload")
    return {"conforme": True, "registros": len(seen), "fuentes": len(sources), "capas": ["gold", "silver", "bronze"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("payload", "catalogo", "prueba", "capas"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        result = check(args.payload, json.loads(args.catalogo.read_bytes()), json.loads(args.prueba.read_bytes()), args.capas)
    except (ValueError, KeyError, OSError) as error:
        print(json.dumps({"conforme": False, "incidencia": str(error)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
