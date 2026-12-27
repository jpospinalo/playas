"""Review the managed Atlas deployment plan without printing resource values."""

import json
import sys

TASK_DEFINITIONS = {"aws_ecs_task_definition.app", "aws_ecs_task_definition.frontend"}
POSTGRES_SECURITY_GROUP = "aws_security_group.efs"


def postgres_mounts(container_definitions):
    containers = json.loads(container_definitions)
    (postgres,) = [container for container in containers if container["name"] == "postgres"]
    return {
        (mount["sourceVolume"], mount["containerPath"], mount.get("readOnly", False))
        for mount in postgres["mountPoints"]
    }


def review(plan, mode):
    if (
        plan["format_version"].split(".")[0] != "1"
        or not isinstance(plan["planned_values"], dict)
        or plan.get("errored", False)
        or not plan.get("complete", True)
    ):
        raise ValueError("formato de plan incompleto o no admitido")
    for resource in plan.get("resource_changes", []):
        address = resource["address"]
        change = resource["change"]
        actions = change["actions"]
        if actions in (["no-op"], ["read"]):
            continue
        if actions not in (["create"], ["update"]):
            if (
                mode != "update"
                or address not in TASK_DEFINITIONS
                or actions not in (["create", "delete"], ["delete", "create"])
            ):
                raise ValueError(f"{address}: acción no permitida ({', '.join(actions)})")
        if resource["type"].startswith("aws_efs_") or address == POSTGRES_SECURITY_GROUP:
            if mode != "new" or actions != ["create"]:
                raise ValueError(f"{address}: cambio en el almacenamiento de PostgreSQL")
        if mode == "update" and address == "aws_ecs_task_definition.app":
            before, after = change["before"], change["after"]
            unknown = change["after_unknown"]
            if (
                not before
                or not after
                or unknown.get("container_definitions") is True
                or unknown.get("volume") is True
                or not before["volume"]
                or before["volume"] != after["volume"]
                or postgres_mounts(before["container_definitions"])
                != postgres_mounts(after["container_definitions"])
            ):
                raise ValueError(f"{address}: no se conservaría el montaje de PostgreSQL")
        print(f"  {address}: {', '.join(actions)}")


if __name__ == "__main__":
    try:
        if sys.argv[1] not in {"new", "update"}:
            raise ValueError("modo desconocido")
        review(json.load(sys.stdin), sys.argv[1])
    except ValueError as exc:
        # JSONDecodeError may include data from an invalid input document.
        detail = "JSON inválido" if isinstance(exc, json.JSONDecodeError) else str(exc)
        sys.exit(f"Plan bloqueado: {detail}")
    except (KeyError, TypeError, AttributeError, IndexError):
        sys.exit("Plan bloqueado: estructura incompleta o no admitida.")
    print("Plan revisado.")
