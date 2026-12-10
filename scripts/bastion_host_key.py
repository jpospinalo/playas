"""Read the bastion's public host key through the authenticated SSM API."""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time


class HostKeyError(ValueError):
    pass


def ssm(region, operation, *arguments):
    result = subprocess.run(
        [
            "aws",
            "ssm",
            operation,
            *arguments,
            "--region",
            region,
            "--output",
            "json",
            "--no-cli-pager",
            "--cli-connect-timeout",
            "3",
            "--cli-read-timeout",
            "5",
        ],
        env={**os.environ, "AWS_MAX_ATTEMPTS": "1"},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if result.returncode:
        match = re.search(r"\(([A-Za-z0-9.]+)\) when calling", result.stderr)
        code = match[1] if match else "AWS CLI error"
        if operation == "get-command-invocation" and code == "InvocationDoesNotExist":
            return {}
        raise HostKeyError(f"SSM {operation}: {code}")
    response = json.loads(result.stdout)
    if not isinstance(response, dict):
        raise HostKeyError(f"Respuesta inválida de SSM {operation}")
    return response


def read_host_key(instance, region):
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        connection = ssm(region, "get-connection-status", "--target", instance)
        if connection.get("Target") != instance:
            raise HostKeyError("SSM respondió por una instancia distinta")
        if connection.get("Status") == "connected":
            break
        time.sleep(5)
    else:
        raise HostKeyError("El bastión no se registró en Session Manager en 180 s")

    response = ssm(
        region,
        "send-command",
        "--instance-ids",
        instance,
        "--document-name",
        "AWS-RunShellScript",
        "--timeout-seconds",
        "30",
        "--parameters",
        json.dumps(
            {
                "commands": ["cat /etc/ssh/ssh_host_ed25519_key.pub"],
                "executionTimeout": ["10"],
            }
        ),
    )["Command"]
    command = response["CommandId"]
    if (
        response.get("InstanceIds") != [instance]
        or response.get("DocumentName") != "AWS-RunShellScript"
        or not re.fullmatch(r"[0-9a-f-]{36}", command)
    ):
        raise HostKeyError("SSM devolvió una invocación inesperada")

    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        invocation = ssm(
            region,
            "get-command-invocation",
            "--command-id",
            command,
            "--instance-id",
            instance,
        )
        if invocation:
            if (
                invocation.get("InstanceId") != instance
                or invocation.get("CommandId") != command
            ):
                raise HostKeyError("SSM devolvió el resultado de otra invocación")
            status = invocation.get("Status")
            if status == "Success":
                return public_key(invocation)
            if status not in {"Pending", "InProgress", "Delayed"}:
                raise HostKeyError("SSM no pudo leer la clave pública del bastión")
        time.sleep(2)
    raise HostKeyError("SSM no devolvió la clave pública del bastión en 40 s")


def public_key(invocation):
    if invocation.get("ResponseCode") != 0 or invocation.get("StandardErrorContent"):
        raise HostKeyError("La lectura de la clave pública terminó con error")
    output = invocation.get("StandardOutputContent")
    if not isinstance(output, str):
        raise HostKeyError("SSM no devolvió una clave pública")
    output = output.strip()
    match = re.fullmatch(r"ssh-ed25519 ([A-Za-z0-9+/]{68})(?:[ \t][^\r\n]*)?", output)
    if not match:
        raise HostKeyError("Se requiere una única clave pública ED25519")
    key = base64.b64decode(match[1], validate=True)
    header = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"
    if len(key) != len(header) + 32 or not key.startswith(header):
        raise HostKeyError("La clave pública no tiene el formato ED25519 esperado")
    return match[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--region", required=True, choices=("us-east-1",))
    args = parser.parse_args()
    if not re.fullmatch(r"i-[0-9a-f]{8}(?:[0-9a-f]{9})?", args.instance_id):
        parser.error("ID de EC2 inválido")
    try:
        key = read_host_key(args.instance_id, args.region)
    except HostKeyError as error:
        print(
            f"No se pudo acreditar la identidad del bastión. {error}", file=sys.stderr
        )
        return 1
    except (KeyError, OSError, TypeError, ValueError, subprocess.TimeoutExpired):
        # Never echo AWS response bodies or stderr.
        print("Respuesta incompleta o vencida de AWS Systems Manager", file=sys.stderr)
        return 1
    print(f"{args.instance_id} ssh-ed25519 {key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
