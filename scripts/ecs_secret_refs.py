#!/usr/bin/env python3
"""Validate managed ECS inputs and transport references and approved pins."""

import argparse
import base64
import json
import os
import re
from pathlib import Path

ROLE = "backend_execution_role_arn"
ACADEMY_ACCOUNT = "academy_lab_account_id"
POSTGRES = "postgres_secret_arn"
POSTGRES_VERSION = "postgres_secret_version_id"
JWT = "jwt_secret_arn"
PROVIDERS = (
    "openai_api_key_secret_arn",
    "openrouter_api_key_secret_arn",
    "google_api_key_secret_arn",
)
MODELS = ("openai_model", "openrouter_model", "gemini_model")
REFERENCES = (ROLE, ACADEMY_ACCOUNT, POSTGRES, POSTGRES_VERSION, JWT, *PROVIDERS)
POSTGRES_IMAGE = "postgres_image_digest"
OPTIONAL_PINS = (*MODELS, POSTGRES_IMAGE)
TRANSPORT = (*REFERENCES, *OPTIONAL_PINS)
MANUAL_APP_DIGESTS = ("backend_image_digest", "frontend_image_digest")
LEGACY = (
    "postgres_password",
    "jwt_secret_key",
    "openai_api_key",
    "openrouter_api_key",
    "google_api_key",
)
TFVAR = re.compile(
    r'([a-z][a-z0-9_]*)\s*=\s*("(?:[^"\\]|\\(?:["\\nrt]|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}))*"|-?[0-9]+|true|false|null)'
    r"\s*(?:#.*|//.*)?"
)
ROLE_ARN = re.compile(r"arn:aws:iam::([0-9]{12}):role/([A-Za-z0-9/+=,.@_-]+)")
SECRET_ARN = re.compile(
    r"arn:aws:secretsmanager:([a-z0-9-]+):([0-9]{12}):secret:[A-Za-z0-9/_+=.@-]+-[A-Za-z0-9]{6}"
)
MAX_TFVARS_BYTES = 65536


class ConfigError(ValueError):
    """An invalid managed configuration with a redacted diagnostic."""


def assignments(text):
    entries = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "//")):
            continue
        match = TFVAR.fullmatch(line)
        if not match:
            raise ConfigError(
                "Usa únicamente asignaciones escalares literales en terraform.tfvars."
            )
        name, literal = match.groups()
        if name in LEGACY:
            raise ConfigError(
                "terraform.tfvars contiene un campo de credenciales literales heredado."
            )
        if name in entries:
            raise ConfigError("terraform.tfvars contiene una asignación repetida.")
        if "${" in literal or "%{" in literal:
            raise ConfigError("Las asignaciones Terraform administradas no admiten interpolación.")
        entries[name] = literal
    return entries


def read_tfvars(path):
    if not path.is_file() or path.is_symlink():
        raise ConfigError("Se requiere un terraform.tfvars concreto, en un archivo regular.")
    with path.open("rb") as stream:
        raw = stream.read(MAX_TFVARS_BYTES + 1)
    if len(raw) > MAX_TFVARS_BYTES or b"\x00" in raw:
        raise ConfigError("El archivo terraform.tfvars no tiene un formato válido.")
    return assignments(raw.decode("utf-8"))


def string_value(entries, name):
    literal = entries.get(name, "null")
    return literal[1:-1] if literal.startswith('"') else ""


def validate(entries, region):
    account_and_role = ROLE_ARN.fullmatch(string_value(entries, ROLE))
    if not account_and_role:
        raise ConfigError("Falta un ARN válido de ejecución ECS.")
    account, role_path = account_and_role.groups()
    if entries.get(ACADEMY_ACCOUNT, "null") != "null":
        if string_value(entries, ACADEMY_ACCOUNT) != account or role_path != "LabRole":
            raise ConfigError("Academy requiere el ARN exacto de LabRole en la cuenta declarada.")
    elif role_path.rsplit("/", 1)[-1] == "LabRole":
        raise ConfigError("LabRole requiere declarar academy_lab_account_id en terraform.tfvars.")
    if not re.fullmatch(r"[A-Za-z0-9-]{32,64}", string_value(entries, POSTGRES_VERSION)):
        raise ConfigError("Falta el identificador de la versión fija del secreto PostgreSQL.")
    names = [POSTGRES, JWT]
    providers = [name for name in PROVIDERS if entries.get(name, "null") != "null"]
    if not providers:
        raise ConfigError("Falta una referencia de proveedor LLM.")
    names.extend(providers)
    seen = set()
    for name in names:
        reference = string_value(entries, name)
        arn = SECRET_ARN.fullmatch(reference)
        if not arn or (arn[1], arn[2]) != (region, account):
            raise ConfigError(
                f"La referencia {name} debe ser un ARN base en la cuenta y región previstas."
            )
        if reference in seen:
            raise ConfigError(
                "Las referencias ECS de PostgreSQL, JWT y proveedores deben ser distintas."
            )
        seen.add(reference)
    for name in MODELS:
        literal = entries.get(name, "null")
        if literal != "null" and not literal.startswith('"'):
            raise ConfigError(f"El modelo {name} debe ser una cadena literal o null.")
    if entries.get(POSTGRES_IMAGE, "null") != "null" and not re.fullmatch(
        r"sha256:[0-9a-f]{64}", string_value(entries, POSTGRES_IMAGE)
    ):
        raise ConfigError("El digest fijado de PostgreSQL no es válido.")
    return account


def projected(entries):
    return "".join(f"{name} = {entries[name]}\n" for name in TRANSPORT if name in entries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "pack", "install", "no-legacy"))
    parser.add_argument("path", type=Path)
    parser.add_argument("--region", required=True)
    args = parser.parse_args()
    try:
        if args.action == "install":
            payload = os.environ.get("ECS_REFERENCES_B64", "")
            if len(payload) > (MAX_TFVARS_BYTES * 2):
                raise ConfigError("Proyección de referencias demasiado grande.")
            raw = base64.b64decode(payload, validate=True).decode("utf-8")
            entries = assignments(raw)
            if entries.keys() - set(TRANSPORT):
                raise ConfigError("La proyección ECS contiene variables ajenas al transporte.")
            validate(entries, args.region)
            descriptor = os.open(args.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(projected(entries))
        else:
            entries = read_tfvars(args.path)
            if args.action != "no-legacy":
                if any(f"TF_VAR_{name}" in os.environ for name in (*REFERENCES, *LEGACY)):
                    raise ConfigError(
                        "El rol, la cuenta Academy y las referencias de ECS se fijan solo en terraform.tfvars."
                    )
                if args.action == "pack":
                    if any(
                        name in entries or f"TF_VAR_{name}" in os.environ
                        for name in MANUAL_APP_DIGESTS
                    ):
                        raise ConfigError(
                            "Retira los pins manuales de backend y frontend antes de preparar el bastion."
                        )
                    for name in OPTIONAL_PINS:
                        pin = os.environ.get(f"TF_VAR_{name}")
                        if name not in entries and pin is not None:
                            literal = json.dumps(pin, ensure_ascii=False)
                            entries.update(assignments(f"{name} = {literal}"))
                account = validate(entries, args.region)
                if args.action == "pack":
                    payload = base64.b64encode(projected(entries).encode("utf-8")).decode("ascii")
                    print(account, payload)
                else:
                    print(account)
    except OSError:
        parser.exit(1, "No se pudo leer o instalar el terraform.tfvars concreto.\n")
    except ConfigError as err:
        parser.exit(1, f"{err}\n")
    except ValueError:
        parser.exit(1, "Formato de referencias ECS inválido.\n")


if __name__ == "__main__":
    main()
