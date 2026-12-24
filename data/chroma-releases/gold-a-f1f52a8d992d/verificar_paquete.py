"""Verifica el paquete lógico Gold definitivo por lectura, sin red ni inferencia."""
from __future__ import annotations

from collections import Counter
from datetime import date
import gzip
import hashlib
import json
import math
from pathlib import Path
import stat
import struct
import sys
from typing import Any

FILES = {"manifest.json", "verificar_paquete.py", "README.md", "GOLD_A.jsonl.gz", "PROCEDENCIA_GOLD_A.json"}
PAYLOAD_SHA256 = "f1f52a8d992dba8f764a939b59da61cfe53d7f6cbab90f60c5a2b6cefbb0f1d0"
PROVENANCE_SHA256 = "e3e03939f3e389037aa8335a7b4542e9fa117a4d26e2920ddda5407b0cc3dc57"
RECORDS = 5449
CUTOFF = "2026-12-21"
OPEN_END = 100_000_000


def require(ok, category):
    if not ok:
        raise ValueError(category)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def strict_json(raw):
    def pairs(items):
        out = {}
        for key, value in items:
            require(key not in out, "duplicate_json_key")
            out[key] = value
        return out
    def finite(text):
        value = float(text)
        require(math.isfinite(value), "nonfinite_json")
        return value
    def reject(_):
        raise ValueError("nonfinite_json")
    return json.loads(raw, object_pairs_hook=pairs, parse_float=finite,
                      parse_constant=reject)


def _build_embedding_text(text: str, meta: dict[str, Any]) -> str:
    """
    Construye el texto aumentado para embedding combinando metadatos clave
    con el contenido del chunk (Contextual Chunk Headers).

    El vector resultante captura tanto el contenido semántico como el
    contexto documental (sección, tema, keywords, resumen). El texto
    original se almacena por separado en ChromaDB para que el LLM lo reciba limpio.
    """
    parts: list[str] = []
    if meta.get("doc_type") == "normativa":
        norma = meta.get("title") or meta.get("norma")
        articulo = meta.get("articulo")
        if norma and articulo:
            parts.append(f"Norma: {norma} — Artículo {articulo}")
        elif norma:
            parts.append(f"Norma: {norma}")
        elif articulo:
            parts.append(f"Artículo {articulo}")
    if kw := meta.get("keywords_str", ""):
        parts.append(f"Palabras clave: {kw}")
    if summary := meta.get("summary", ""):
        parts.append(f"Resumen: {summary}")
    if parts:
        return "\n".join(parts) + "\n\n" + text
    return text


def validate_vector(vector):
    require(type(vector) is list and len(vector) == 768, "vector_dimension")
    require(all(type(v) in (int, float) and math.isfinite(v) for v in vector),
            "vector_number")
    require(math.isfinite(math.hypot(*vector)) and math.hypot(*vector) > 0,
            "vector_norm")
    rounded = struct.unpack("<768f", struct.pack("<768f", *vector))
    require(all(math.isfinite(v) for v in rounded) and math.hypot(*rounded) > 0,
            "vector_float32")
    return sha(canonical(vector))


def date_number(value):
    require(type(value) is int and 10_000_000 <= value <= 99_999_999, "date_number")
    return date(value // 10_000, value // 100 % 100, value % 100)


def verify_package(root):
    require(root.is_dir() and not root.is_symlink(), "package_directory")
    require({path.name for path in root.iterdir()} == FILES, "package_files")
    for name in FILES:
        path = root / name
        require(stat.S_ISREG(path.lstat().st_mode) and path.resolve().parent == root.resolve(), "file_type")
    manifest_path = root / "manifest.json"
    manifest = strict_json(manifest_path.read_bytes())
    require(manifest["schema_version"] == 1 and manifest["kind"] == "gold_logical_input_backup"
            and manifest["version"] == "gold-a-" + PAYLOAD_SHA256[:12]
            and manifest["collection"] == "rag_playas_gold_a_" + PAYLOAD_SHA256[:12]
            and manifest["vigencia_fecha_corte"] == CUTOFF, "manifest_identity")
    require(set(manifest["files"]) == FILES - {"manifest.json"}, "manifest_files")
    for name, entry in manifest["files"].items():
        path = root / name
        require(path.stat().st_size == entry["bytes"] and file_hash(path) == entry["sha256"], "file_hash")
    require(manifest["files"]["GOLD_A.jsonl.gz"]["sha256"] == PAYLOAD_SHA256
            and manifest["files"]["PROCEDENCIA_GOLD_A.json"]["sha256"] == PROVENANCE_SHA256, "pinned_data")
    content = manifest["content"]
    identity = content["payload_manifest"]
    require(content["records"] == identity["records"] == RECORDS and content["dimension"] == 768, "records")
    require(all(identity[k] == v for k, v in manifest["embedding"].items()), "embedding_profile")
    sidecar = strict_json((root / "PROCEDENCIA_GOLD_A.json").read_bytes())
    require(sidecar["identity"] == identity and sidecar["partial_sources"] == [], "provenance_identity")
    refs = sidecar["vector_records"]
    require(len(refs) == RECORDS, "provenance_count")
    ids = set()
    classes = Counter()
    origins = Counter()
    states = Counter()
    historical_origins = 0
    cutoff = date.fromisoformat(CUTOFF)
    with gzip.open(root / "GOLD_A.jsonl.gz", "rb") as stream:
        require(strict_json(stream.readline()) == {"__manifest__": identity}, "gzip_header")
        for line, ref in zip(stream, refs, strict=True):
            require(line.endswith(b"\n"), "record_termination")
            row = strict_json(line)
            require(set(row) == {"id", "document", "metadata", "embedding"}, "record_fields")
            identifier, body, meta = row["id"], row["document"], row["metadata"]
            require(type(identifier) is str and identifier and identifier not in ids
                    and meta["chunk_id"] == identifier == ref["id"]
                    and type(body) is str and body.strip(), "record_identity")
            require(all(type(k) is str and k and type(v) in (str, int, float, bool)
                        and (type(v) is not float or math.isfinite(v)) for k, v in meta.items()), "metadata_scalar")
            require(meta["doc_type"] in {"normativa", "jurisprudencia"}, "doc_type")
            expected = (
                sha(body.encode("utf-8")), sha(canonical(meta)),
                sha(_build_embedding_text(body, meta).encode("utf-8")), validate_vector(row["embedding"])
            )
            require(expected == tuple(ref[k] for k in ("page_content_sha256", "metadata_payload_sha256",
                          "embedding_input_sha256", "vector_sha256")), "record_provenance")
            origin = ref["vector_source"]
            if origin.get("vector_sha256", expected[3]) != expected[3]:
                # Estos campos internos señalan la procedencia histórica previa al delta de 49
                # resúmenes. La huella exterior corresponde al vector del combinado heredado por r5.
                previous_hash = origin["vector_sha256"]
                require(ref["origin"] == "reused_parent" and origin["kind"] == "parent_package"
                        and origin["id"] == identifier and len(previous_hash) == 64
                        and all(ch in "0123456789abcdef" for ch in previous_hash), "vector_provenance")
                historical_origins += 1
            if ref["origin"] in {"new_remac5_version", "new_lote_cierre", "reembedded_lote_cierre",
                                  "new_lote_final", "reembedded_lote_final", "reembedded_ocr_forma"}:
                require(sha(struct.pack("<768f", *row["embedding"])) == origin["float32_le_sha256"],
                        "new_vector_float32")
            ids.add(identifier)
            classes[meta["doc_type"]] += 1
            origins[ref["origin"]] += 1
            if "vigencia_controlada" in meta:
                require(meta["vigencia_controlada"] is True, "temporal_flag")
                start = date_number(meta["vigencia_inicio_num"])
                end = meta["vigencia_fin_exclusivo_num"]
                state = meta["vigencia_estado"]
                if state in {"derogado", "sustituido", "compilado", "apartado", "vigencia_no_verificada"}:
                    require(start < date_number(end) <= cutoff, "historical_interval")
                else:
                    require(state == "version_incorporada" and start <= cutoff and end == OPEN_END,
                            "current_interval")
                states[state] += 1
    require(len(ids) == RECORDS and classes == content["doc_types"]
            and origins == content["origenes_vector"] and states == content["vigencia_estados"], "coverage")
    require(historical_origins == content["referencias_a_vectores_historicos"] == 44, "historical_origins")
    require(sum(count for state, count in states.items() if state != "version_incorporada") == 65,
            "historical_records")
    return {"status": "RESPALDO_LOGICO_VERIFICADO", "version": manifest["version"], "records": len(ids),
            "manifest_sha256": file_hash(manifest_path), "payload_sha256": PAYLOAD_SHA256,
            "provenance_sha256": PROVENANCE_SHA256, "network_calls": 0, "document_embeddings": 0}


def main():
    try:
        require(len(sys.argv) == 1, "unexpected_arguments")
        script = Path(__file__).absolute()
        require(not script.is_symlink(), "verifier_symlink")
        result = verify_package(script.parent)
    except (ValueError, KeyError, TypeError, OSError, EOFError, OverflowError, struct.error) as exc:
        print(json.dumps({"status": "ERROR", "category": type(exc).__name__,
                          "detail": str(exc)[:120]}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
