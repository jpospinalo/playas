"""Read-only deployment preflight. Does not constrain local application clients."""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

REGION = "us-east-1"
PROJECT = "rag-playas"
CLUSTER = "rag-playas-prod"
PRIVATE_NETWORKS = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


class GuardError(ValueError):
    """A deployment condition could not be established without guessing."""


def check(condition: bool, message: str) -> None:
    if not condition:
        raise GuardError(message)


def private_ip(value: str) -> str:
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        raise GuardError("Expected a concrete private IPv4 address") from None
    check(
        any(address in n for n in PRIVATE_NETWORKS),
        "Deployment endpoint is not a private IPv4 address",
    )
    return str(address)


def admin_cidr(value: str) -> str:
    try:
        network = ipaddress.IPv4Network(value, strict=True)
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError, ValueError):
        raise GuardError("ADMIN_SSH_CIDR must be a concrete IPv4 /32") from None
    check(
        network.prefixlen == 32
        and not network.network_address.is_unspecified
        and not network.network_address.is_multicast
        and not network.network_address.is_loopback,
        "ADMIN_SSH_CIDR must identify one administration address (/32)",
    )
    return str(network)


def aws(region: str, service: str, operation: str, *arguments: str) -> dict:
    allowed = {
        ("sts", "get-caller-identity"),
        ("ec2", "describe-vpcs"),
        ("ec2", "describe-instances"),
        ("ec2", "describe-security-groups"),
        ("ec2", "describe-managed-prefix-lists"),
        ("ec2", "describe-network-interfaces"),
        ("ecs", "list-tasks"),
        ("ecs", "describe-tasks"),
    }
    check((service, operation) in allowed, "Only approved read operations are allowed")
    try:
        result = subprocess.run(
            [
                "aws",
                service,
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
                "8",
            ],
            capture_output=True,
            timeout=15,
            check=False,
        )
        check(
            result.returncode == 0 and len(result.stdout) <= 2097152,
            "AWS read failed: " + operation,
        )
        data = json.loads(result.stdout)
        check(isinstance(data, dict), "AWS response is not an object: " + operation)
        return data
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        raise GuardError("AWS read unavailable: " + operation) from None


def metadata() -> dict:
    """IMDSv2 is fixed to the local EC2 endpoint; no redirects or proxy use."""
    connection = http.client.HTTPConnection("169.254.169.254", timeout=2)
    try:
        connection.request(
            "PUT", "/latest/api/token", headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"}
        )
        response = connection.getresponse()
        token = response.read(4097)
        check(
            response.status == 200 and 0 < len(token) <= 4096, "No verified EC2 execution context"
        )
        connection.request(
            "GET",
            "/latest/dynamic/instance-identity/document",
            headers={"X-aws-ec2-metadata-token": token.decode("ascii")},
        )
        response = connection.getresponse()
        raw = response.read(65537)
        check(response.status == 200 and len(raw) <= 65536, "EC2 identity document unavailable")
        document = json.loads(raw)
        check(isinstance(document, dict), "Invalid EC2 identity document")
        return document
    except (OSError, UnicodeError, json.JSONDecodeError, http.client.HTTPException):
        raise GuardError("Run this AWS deployment entrypoint from the verified bastion") from None
    finally:
        connection.close()


def instances(data: dict) -> list[dict]:
    return [
        i for reservation in data.get("Reservations", []) for i in reservation.get("Instances", [])
    ]


def named(instance: dict, name: str) -> bool:
    return [t.get("Value") for t in instance.get("Tags", []) if t.get("Key") == "Name"] == [name]


def unique(rows: list[dict], message: str) -> dict:
    check(len(rows) == 1, message)
    return rows[0]


def groups(region: str, *ids: str) -> list[dict]:
    check(
        bool(ids)
        and all(re.fullmatch(r"sg-[0-9a-f]{8}(?:[0-9a-f]{9})?", identity) for identity in ids),
        "Expected concrete attached security-group identities",
    )
    rows = aws(region, "ec2", "describe-security-groups", "--group-ids", *ids).get(
        "SecurityGroups", []
    )
    check({r.get("GroupId") for r in rows} == set(ids), "Security-group identity is incomplete")
    return rows


def interfaces(region: str, group: str) -> list[dict]:
    return aws(
        region, "ec2", "describe-network-interfaces", "--filters", "Name=group-id,Values=" + group
    ).get("NetworkInterfaces", [])


def instance_connect_prefix_id(region: str) -> str:
    name = f"com.amazonaws.{region}.ec2-instance-connect"
    prefix = unique(
        aws(
            region,
            "ec2",
            "describe-managed-prefix-lists",
            "--filters",
            f"Name=prefix-list-name,Values={name}",
            "Name=owner-id,Values=AWS",
        ).get("PrefixLists", []),
        "Expected one regional EC2 Instance Connect prefix list",
    )
    identity = prefix.get("PrefixListId")
    check(
        prefix.get("PrefixListName") == name
        and prefix.get("OwnerId") == "AWS"
        and prefix.get("AddressFamily") == "IPv4"
        and isinstance(identity, str)
        and re.fullmatch(r"pl-[0-9a-f]{8}(?:[0-9a-f]{9})?", identity) is not None,
        "Regional EC2 Instance Connect prefix list could not be verified",
    )
    return identity


def vector_permissions(
    rows: list[dict], vpc: str, port: int, bastion: str, client: str, console_prefix: str | None
) -> None:
    allowed = {22: {bastion}, port: {bastion, client}}
    observed = {22: set(), port: set()}
    for group in rows:
        check(group.get("VpcId") == vpc, "Vector group belongs to a different VPC")
        for rule in group.get("IpPermissions", []):
            check(
                rule.get("IpProtocol") == "tcp"
                and rule.get("FromPort") == rule.get("ToPort")
                and rule.get("FromPort") in allowed,
                "Unexpected vector ingress port or protocol",
            )
            check(
                not any(rule.get(k) for k in ("IpRanges", "Ipv6Ranges")),
                "Vector ingress cannot grant access by CIDR",
            )
            ingress_port = rule["FromPort"]
            prefixes = {p.get("PrefixListId") for p in rule.get("PrefixListIds", [])}
            check(
                not prefixes
                or (
                    ingress_port == 22
                    and console_prefix is not None
                    and prefixes == {console_prefix}
                ),
                "Only regional EC2 Instance Connect is allowed as a prefix list on vector SSH",
            )
            sources = {p.get("GroupId") for p in rule.get("UserIdGroupPairs", [])}
            check(
                bool(sources or prefixes) and sources <= allowed[ingress_port],
                "Unexpected vector ingress source",
            )
            observed[ingress_port].update(sources)
    check(observed == allowed, "Required private vector permissions are incomplete")


def bastion_members(region: str, group: str, instance: str) -> None:
    rows = interfaces(region, group)
    check(
        bool(rows) and all(r.get("Attachment", {}).get("InstanceId") == instance for r in rows),
        "Bastion source group has missing or unexpected instance members",
    )


def backend_members(region: str, group: str, required: bool = False) -> None:
    rows = interfaces(region, group)
    if not rows:  # A new deployment and a stopped ECS service legitimately have no ENIs.
        check(not required, "No effective backend association after service startup")
        return
    arns = aws(
        region,
        "ecs",
        "list-tasks",
        "--cluster",
        CLUSTER,
        "--service-name",
        CLUSTER + "-app",
        "--desired-status",
        "RUNNING",
    ).get("taskArns", [])
    check(0 < len(arns) <= 100, "Client-group members cannot be identified as backend tasks")
    data = aws(region, "ecs", "describe-tasks", "--cluster", CLUSTER, "--tasks", *arns)
    check(not data.get("failures"), "Backend task identity is incomplete")
    tasks = data.get("tasks", [])
    check({t.get("taskArn") for t in tasks} == set(arns), "Backend task identity is incomplete")
    check(
        tasks
        and all(
            t.get("group") == "service:" + CLUSTER + "-app"
            and t.get("clusterArn", "").endswith("cluster/" + CLUSTER)
            for t in tasks
        ),
        "Client group is associated with an unexpected service",
    )
    allowed = {
        v.get("value")
        for t in tasks
        for a in t.get("attachments", [])
        if a.get("type") == "ElasticNetworkInterface"
        for v in a.get("details", [])
        if v.get("name") == "networkInterfaceId"
    }
    check(
        all(r.get("NetworkInterfaceId") in allowed for r in rows),
        "Vector-client source group has an unexpected ENI member",
    )
    if required:
        observed = {row.get("NetworkInterfaceId") for row in rows}
        check(
            bool(allowed) and allowed <= observed,
            "A current backend task is missing the vector-client group",
        )


def restricted_bastion(group: dict) -> None:
    rules = group.get("IpPermissions")
    check(isinstance(rules, list), "Bastion ingress could not be verified")
    for rule in rules:
        check(
            rule.get("IpProtocol") == "tcp" and rule.get("FromPort") == rule.get("ToPort") == 22,
            "Unexpected bastion ingress; reconcile administration rules first",
        )
        check(
            not any(rule.get(k) for k in ("Ipv6Ranges", "UserIdGroupPairs", "PrefixListIds")),
            "Bastion administration requires a confirmed IPv4 /32",
        )
        check(bool(rule.get("IpRanges")), "Bastion administration ingress is missing")
        for row in rule.get("IpRanges", []):
            admin_cidr(row.get("CidrIp", ""))


def context(options: argparse.Namespace) -> dict:
    check(options.region == REGION, "Launcher and Terraform must use us-east-1")
    check(
        not options.require_backend or options.require_vectors,
        "Backend association validation requires the restricted vector profile",
    )
    document = metadata()
    check(
        document.get("region") == REGION
        and re.fullmatch(r"i-[0-9a-f]{8}(?:[0-9a-f]{9})?", document.get("instanceId", "")),
        "EC2 execution identity or region is invalid",
    )
    account = aws(REGION, "sts", "get-caller-identity").get("Account")
    check(
        account == document.get("accountId") and re.fullmatch(r"[0-9]{12}", str(account)),
        "AWS account differs from the executing EC2",
    )
    vpc = unique(
        aws(REGION, "ec2", "describe-vpcs", "--filters", "Name=isDefault,Values=true").get(
            "Vpcs", []
        ),
        "Expected one default VPC",
    )["VpcId"]
    bastion = unique(
        instances(
            aws(REGION, "ec2", "describe-instances", "--instance-ids", document["instanceId"])
        ),
        "Bastion instance not identified",
    )
    check(
        named(bastion, PROJECT + "-bastion")
        and bastion.get("VpcId") == vpc
        and bastion.get("State", {}).get("Name") == "running"
        and bastion.get("PrivateIpAddress") == document.get("privateIp"),
        "Command is not running on the expected bastion",
    )
    attached = [g["GroupId"] for g in bastion.get("SecurityGroups", [])]
    check(len(attached) == 1, "Bastion has missing or additional security groups")
    bastion_group = unique(
        [g for g in groups(REGION, *attached) if g.get("GroupName") == PROJECT + "-bastion-sg"],
        "Bastion group is not uniquely associated",
    )
    check(bastion_group.get("VpcId") == vpc, "Bastion group belongs to another VPC")
    restricted_bastion(bastion_group)
    bg = bastion_group["GroupId"]
    check(
        not options.bastion_group or options.bastion_group == bg,
        "Requested bastion group is not associated with the executing instance",
    )
    bastion_members(REGION, bg, bastion["InstanceId"])
    found = instances(
        aws(
            REGION,
            "ec2",
            "describe-instances",
            "--filters",
            "Name=tag:Name,Values=" + PROJECT + "-chromadb," + PROJECT + "-ollama",
            "Name=instance-state-name,Values=pending,running,stopping,stopped",
        )
    )
    check(not found or len(found) == 2, "Vector destinations are partial or ambiguous")
    chroma = (
        unique(
            [i for i in found if named(i, PROJECT + "-chromadb")], "Chroma destination is ambiguous"
        )
        if found
        else None
    )
    ollama = (
        unique(
            [i for i in found if named(i, PROJECT + "-ollama")], "Ollama destination is ambiguous"
        )
        if found
        else None
    )
    check(
        all(i.get("VpcId") == vpc for i in found), "Vector destination belongs to a different VPC"
    )
    ips = [private_ip(i.get("PrivateIpAddress", "")) if i else "-" for i in (chroma, ollama)]
    client_rows = aws(
        REGION,
        "ec2",
        "describe-security-groups",
        "--filters",
        "Name=vpc-id,Values=" + vpc,
        "Name=group-name,Values=" + PROJECT + "-vector-client",
    ).get("SecurityGroups", [])
    check(len(client_rows) <= 1, "Backend vector-client group is ambiguous")
    client = client_rows[0] if client_rows else None
    if client:
        check(
            client.get("VpcId") == vpc
            and not client.get("IpPermissions")
            and not client.get("IpPermissionsEgress"),
            "Vector-client identity group must have no ingress or egress grants",
        )
        backend_members(REGION, client["GroupId"], options.require_backend)
    if options.require_vectors:
        check(
            bool(chroma and ollama and client),
            "Private outputs/groups are missing; apply the approved vector configuration first",
        )
        vector_groups = [
            (groups(REGION, *(g["GroupId"] for g in instance.get("SecurityGroups", []))), port)
            for instance, port in ((chroma, 8000), (ollama, 11434))
        ]
        has_console_prefix = any(
            rule.get("FromPort") == 22 and rule.get("PrefixListIds")
            for rows, _ in vector_groups
            for group in rows
            for rule in group.get("IpPermissions", [])
        )
        console_prefix = instance_connect_prefix_id(REGION) if has_console_prefix else None
        for rows, port in vector_groups:
            vector_permissions(rows, vpc, port, bg, client["GroupId"], console_prefix)
    if options.chroma_host or options.ollama_base_url or options.client_group:
        check(options.require_vectors, "Endpoint validation requires the restricted vector profile")
        check(
            options.chroma_host == ips[0],
            "Chroma endpoint does not match the accredited private instance",
        )
        try:
            url = urlsplit(options.ollama_base_url or "")
            port = url.port
        except ValueError:
            raise GuardError("Ollama endpoint has an invalid address or port") from None
        check(
            url.scheme == "http"
            and url.hostname == ips[1]
            and port == 11434
            and not url.username
            and not url.password
            and url.path in ("", "/")
            and not url.query
            and not url.fragment,
            "Ollama endpoint does not match the accredited private instance",
        )
        check(
            options.client_group == client["GroupId"], "Backend vector-client group does not match"
        )
    return dict(
        zip(
            (
                "bastion_id",
                "bastion_sg_id",
                "vpc_id",
                "chroma_private_ip",
                "ollama_private_ip",
                "client_sg_id",
                "aws_account_id",
            ),
            (bastion["InstanceId"], bg, vpc, *ips, client["GroupId"] if client else "-", account),
            strict=True,
        )
    )


def host_key(path: str, host: str | None, instance: str) -> str:
    try:
        p = Path(path).expanduser()
        check(
            p.name.startswith("known_hosts") and p.suffix not in (".pem", ".key"),
            "Select the dedicated known_hosts public-identity file, not a private key",
        )
        mode = p.lstat()
        check(
            stat.S_ISREG(mode.st_mode)
            and not p.is_symlink()
            and mode.st_uid == os.getuid()
            and mode.st_size <= 1048576
            and not stat.S_IMODE(mode.st_mode) & 0o022,
            "known_hosts must be a bounded owned regular file without group/other write access",
        )
        check(
            not any(parent.is_symlink() for parent in p.absolute().parents),
            "Symlink in known_hosts path",
        )
        check(
            re.fullmatch(r"i-[0-9a-f]{8}(?:[0-9a-f]{9})?", instance) is not None,
            "Invalid SSH instance identity",
        )
        aliases = (
            (instance,) if host is None else (instance, str(ipaddress.IPv4Address(host)))
        )
        for alias in aliases:
            result = subprocess.run(
                ["ssh-keygen", "-F", alias, "-f", str(p)],
                capture_output=True,
                timeout=3,
                check=False,
            )
            check(
                result.returncode in (0, 1) and len(result.stdout) <= 65536,
                "Unable to read accredited host identity",
            )
            if any(
                len(line.split()) >= 3 and line.split()[1] == b"ssh-ed25519"
                for line in result.stdout.splitlines()
                if not line.startswith(b"#")
            ):
                return alias
        raise GuardError(
            "No accredited ED25519 identity for this instance/address; obtain it independently before SSH or secret transfer"
        )
    except (OSError, subprocess.TimeoutExpired, ipaddress.AddressValueError):
        raise GuardError("Accredited SSH identity is unavailable; no SSH attempted") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ctx = commands.add_parser("context")
    ctx.add_argument("--region", required=True)
    ctx.add_argument("--require-vectors", action="store_true")
    ctx.add_argument("--require-backend", action="store_true")
    for name in ("chroma-host", "ollama-base-url", "client-group", "bastion-group"):
        ctx.add_argument("--" + name)
    ctx.add_argument("--format", choices=("json", "tsv"), default="json")
    cidr = commands.add_parser("admin-cidr")
    cidr.add_argument("--cidr", required=True)
    commands.add_parser("bastion-ingress")
    key = commands.add_parser("host-key")
    key.add_argument("--known-hosts", required=True)
    key.add_argument("--instance-id", required=True)
    key.add_argument("--host")
    options = parser.parse_args()
    try:
        if options.command == "admin-cidr":
            print(admin_cidr(options.cidr))
        elif options.command == "bastion-ingress":
            group = json.load(sys.stdin)
            check(isinstance(group, dict), "Expected one bastion security group")
            restricted_bastion(group)
        elif options.command == "host-key":
            print(host_key(options.known_hosts, options.host, options.instance_id))
        else:
            data = context(options)
            print("\t".join(data.values()) if options.format == "tsv" else json.dumps(data))
        return 0
    except (GuardError, KeyError, TypeError, ValueError) as exc:
        # Never echo AWS/HTTP payloads, environment, subprocess stderr or credentials.
        message = (
            str(exc) if isinstance(exc, GuardError) else "incomplete or invalid deployment metadata"
        )
        print("Private deployment preflight rejected: " + message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
