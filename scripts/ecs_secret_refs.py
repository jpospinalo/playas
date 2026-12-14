#!/usr/bin/env python3
"""Validate managed ECS inputs and transport references and approved pins."""

import argparse
import base64
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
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
ACADEMY_SECRET_PREFIX = "rag-playas/prod"
OPENAI = PROVIDERS[0]
VERSION_ID = re.compile(r"[A-Za-z0-9-]{32,64}")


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
            raise ConfigError(
                "Las asignaciones Terraform administradas no admiten interpolación."
            )
        entries[name] = literal
    return entries


def read_tfvars(path):
    if not path.is_file() or path.is_symlink():
        raise ConfigError(
            "Se requiere un terraform.tfvars concreto, en un archivo regular."
        )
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
            raise ConfigError(
                "Academy requiere el ARN exacto de LabRole en la cuenta declarada."
            )
    elif role_path.rsplit("/", 1)[-1] == "LabRole":
        raise ConfigError(
            "LabRole requiere declarar academy_lab_account_id en terraform.tfvars."
        )
    if not VERSION_ID.fullmatch(string_value(entries, POSTGRES_VERSION)):
        raise ConfigError(
            "Falta el identificador de la versión fija del secreto PostgreSQL."
        )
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
    validate_pins(entries)
    return account


def validate_pins(entries):
    for name in MODELS:
        literal = entries.get(name, "null")
        if literal != "null" and not literal.startswith('"'):
            raise ConfigError(f"El modelo {name} debe ser una cadena literal o null.")
    if entries.get(POSTGRES_IMAGE, "null") != "null" and not re.fullmatch(
        r"sha256:[0-9a-f]{64}", string_value(entries, POSTGRES_IMAGE)
    ):
        raise ConfigError("El digest fijado de PostgreSQL no es válido.")


def projected(entries):
    return "".join(
        f"{name} = {entries[name]}\n" for name in TRANSPORT if name in entries
    )


def packed(entries):
    return base64.b64encode(projected(entries).encode("utf-8")).decode("ascii")


def unpack(allowed):
    payload = os.environ.get("ECS_REFERENCES_B64", "")
    if len(payload) > MAX_TFVARS_BYTES * 2:
        raise ConfigError("Proyección de referencias demasiado grande.")
    entries = assignments(base64.b64decode(payload, validate=True).decode("utf-8"))
    if entries.keys() - set(allowed):
        raise ConfigError("La proyección ECS contiene variables ajenas al transporte.")
    return entries


def optional_pins(entries):
    if any(
        name in entries or f"TF_VAR_{name}" in os.environ for name in MANUAL_APP_DIGESTS
    ):
        raise ConfigError(
            "Retira los pins manuales de backend y frontend antes de preparar el bastion."
        )
    for name in OPTIONAL_PINS:
        pin = os.environ.get(f"TF_VAR_{name}")
        if name not in entries and pin is not None:
            entries.update(
                assignments(f"{name} = {json.dumps(pin, ensure_ascii=False)}")
            )
    validate_pins(entries)


def validate_environment():
    if any(f"TF_VAR_{name}" in os.environ for name in (*REFERENCES, *LEGACY)):
        raise ConfigError(
            "El lanzador no admite referencias ni credenciales ECS mediante TF_VAR_*."
        )


def write_profile(path, entries):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(projected(entries))


def aws_json(region, service, operation, *args, payload=None, missing=()):
    options = [
        "aws",
        service,
        operation,
        "--region",
        region,
        "--output",
        "json",
        "--no-cli-pager",
        "--no-cli-auto-prompt",
        "--cli-connect-timeout",
        "5",
        "--cli-read-timeout",
        "10",
        *args,
    ]
    with ExitStack() as resources:
        if payload is not None:
            # AWS CLI reads its input file more than once. Use an exclusive 0600
            # temporary file, then remove it on success, error or timeout.
            source = resources.enter_context(
                tempfile.NamedTemporaryFile(mode="w", encoding="utf-8")
            )
            json.dump(payload, source)
            source.flush()
            options.extend(("--cli-input-json", f"file://{source.name}"))
        response = subprocess.run(
            options,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=40,
            check=False,
        )
    if response.returncode:
        error = re.search(r"An error occurred \(([A-Za-z0-9]+)\)", response.stderr)
        code = error[1] if error else "sin respuesta válida"
        if code in missing:
            return None
        raise ConfigError(f"AWS {service} {operation}: {code}.")
    return json.loads(response.stdout)


def academy_init(path, region, account, instance_id):
    if (
        not re.fullmatch(r"[0-9]{12}", account)
        or not re.fullmatch(r"i-[0-9a-f]+", instance_id)
        or path.exists()
        or path.is_symlink()
    ):
        raise ConfigError(
            "Se requiere una cuenta Academy, un bastion acreditado y un perfil nuevo."
        )
    entries = unpack(OPTIONAL_PINS)
    validate_pins(entries)
    openai_key = sys.stdin.read(4097)
    if len(openai_key) > 4096 or not re.fullmatch(r"[A-Za-z0-9_-]+", openai_key):
        raise ConfigError("La credencial de OpenAI no tiene un formato válido.")

    identity = aws_json(region, "sts", "get-caller-identity")
    if identity["Account"] != account or identity["Arn"] != (
        f"arn:aws:sts::{account}:assumed-role/LabRole/{instance_id}"
    ):
        raise ConfigError(
            "La sesión del bastion no corresponde a LabRole de la cuenta acreditada."
        )
    # A new password must never be paired with an EFS volume from a prior deployment.
    cluster = aws_json(
        region, "ecs", "describe-clusters", "--clusters", "rag-playas-prod"
    )
    if cluster["clusters"] or any(
        item["reason"] != "MISSING" for item in cluster["failures"]
    ):
        raise ConfigError("El despliegue automático requiere un lab limpio de ATLAS.")
    file_system = aws_json(
        region,
        "efs",
        "describe-file-systems",
        "--creation-token",
        "rag-playas-prod-postgres",
        missing=("FileSystemNotFound",),
    )
    if file_system is not None and file_system["FileSystems"]:
        raise ConfigError(
            "Ya existe el volumen de PostgreSQL. Usa el flujo de despliegue existente."
        )

    password = secrets.token_hex(24)
    values = {
        POSTGRES: (
            "postgres",
            json.dumps(
                {
                    "POSTGRES_PASSWORD": password,
                    "DATABASE_URL": f"postgresql+asyncpg://atlas:{password}@localhost:5432/atlas",
                }
            ),
        ),
        JWT: ("jwt", secrets.token_hex(32)),
        OPENAI: ("openai", openai_key),
    }

    def read_current(secret_id):
        return aws_json(
            region,
            "secretsmanager",
            "get-secret-value",
            "--secret-id",
            secret_id,
            "--version-stage",
            "AWSCURRENT",
            "--query",
            "{ARN:ARN,VersionId:VersionId}",
            missing=("ResourceNotFoundException",),
        )

    references = {
        name: read_current(f"{ACADEMY_SECRET_PREFIX}/{suffix}")
        for name, (suffix, _) in values.items()
    }
    for name, (suffix, value) in values.items():
        secret_id = f"{ACADEMY_SECRET_PREFIX}/{suffix}"
        reference = references[name]
        if reference is None:
            aws_json(
                region,
                "secretsmanager",
                "create-secret",
                payload={"Name": secret_id, "SecretString": value},
                missing=("ResourceExistsException",),
            )
            for delay in (0, 1, 2):
                time.sleep(delay)
                reference = read_current(secret_id)
                if reference is not None:
                    break
            if reference is None:
                raise ConfigError(
                    "Secrets Manager todavía no confirmó una referencia legible."
                )
            references[name] = reference
        entries[name] = json.dumps(reference["ARN"])

    entries.update(
        {
            ROLE: json.dumps(f"arn:aws:iam::{account}:role/LabRole"),
            ACADEMY_ACCOUNT: json.dumps(account),
            POSTGRES_VERSION: json.dumps(references[POSTGRES]["VersionId"]),
        }
    )
    validate(entries, region)
    write_profile(path, entries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "check",
            "pack",
            "install",
            "no-legacy",
            "academy-pins",
            "academy-init",
        ),
    )
    parser.add_argument("path", type=Path)
    parser.add_argument("--region", required=True)
    parser.add_argument("--account", default="")
    parser.add_argument("--instance-id", default="")
    args = parser.parse_args()
    try:
        if args.action == "install":
            entries = unpack(TRANSPORT)
            validate(entries, args.region)
            write_profile(args.path, entries)
        elif args.action == "academy-init":
            validate_environment()
            academy_init(args.path, args.region, args.account, args.instance_id)
        elif args.action == "academy-pins":
            validate_environment()
            entries = {}
            optional_pins(entries)
            print(packed(entries))
        else:
            entries = read_tfvars(args.path)
            if args.action != "no-legacy":
                validate_environment()
                if args.action == "pack":
                    optional_pins(entries)
                account = validate(entries, args.region)
                if args.action == "pack":
                    print(account, packed(entries))
                else:
                    print(account)
    except OSError:
        parser.exit(1, "No se pudo leer o instalar el terraform.tfvars concreto.\n")
    except ConfigError as err:
        parser.exit(1, f"{err}\n")
    except (ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        parser.exit(
            1, "Formato de referencias ECS inválido o respuesta AWS incompleta.\n"
        )


if __name__ == "__main__":
    main()
