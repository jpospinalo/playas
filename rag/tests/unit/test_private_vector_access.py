"""Read-only deployment guards characterized with synthetic AWS/IMDS/SSH data."""

from __future__ import annotations

import argparse
import copy
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "private_vector_access", ROOT / "scripts/private_vector_access.py"
)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)

BID, CID, OID = "i-11111111", "i-22222222", "i-33333333"
BG, CG, CS, OS = "sg-11111111", "sg-22222222", "sg-33333333", "sg-44444444"
VPC, ACCOUNT = "vpc-11111111", "123456789012"
PREFIX_ID = "pl-11111111"
PREFIX_NAME = "com.amazonaws.us-east-1.ec2-instance-connect"
TASK = "arn:aws:ecs:us-east-1:123456789012:task/rag-playas-prod/task1"


def instance(identity, name, ip, groups):
    return {
        "InstanceId": identity,
        "Tags": [{"Key": "Name", "Value": name}],
        "VpcId": VPC,
        "PrivateIpAddress": ip,
        "State": {"Name": "running"},
        "SecurityGroups": [{"GroupId": g} for g in groups],
    }


def source_rule(port, sources):
    return {
        "IpProtocol": "tcp",
        "FromPort": port,
        "ToPort": port,
        "UserIdGroupPairs": [{"GroupId": g} for g in sources],
    }


class PrivateContextTests(unittest.TestCase):
    def setUp(self):
        self.document = {
            "region": "us-east-1",
            "accountId": ACCOUNT,
            "instanceId": BID,
            "privateIp": "172.31.1.10",
        }
        self.bastion = instance(BID, "rag-playas-bastion", "172.31.1.10", [BG])
        self.vectors = [
            instance(CID, "rag-playas-chromadb", "172.31.2.10", [CS]),
            instance(OID, "rag-playas-ollama", "172.31.3.10", [OS]),
        ]
        self.groups = {
            BG: {
                "GroupId": BG,
                "GroupName": "rag-playas-bastion-sg",
                "VpcId": VPC,
                "IpPermissions": [
                    {
                        "IpProtocol": "tcp",
                        "FromPort": 22,
                        "ToPort": 22,
                        "IpRanges": [{"CidrIp": "198.51.100.7/32"}],
                    }
                ],
            },
            CG: {
                "GroupId": CG,
                "GroupName": "rag-playas-vector-client",
                "VpcId": VPC,
                "IpPermissions": [],
                "IpPermissionsEgress": [],
            },
            CS: {
                "GroupId": CS,
                "VpcId": VPC,
                "IpPermissions": [source_rule(22, [BG]), source_rule(8000, [BG, CG])],
            },
            OS: {
                "GroupId": OS,
                "VpcId": VPC,
                "IpPermissions": [source_rule(22, [BG]), source_rule(11434, [BG, CG])],
            },
        }
        self.members = {
            BG: [{"NetworkInterfaceId": "eni-bastion", "Attachment": {"InstanceId": BID}}],
            CG: [],
        }
        self.calls = []
        self.prefix_lists = [
            {
                "PrefixListId": PREFIX_ID,
                "PrefixListName": PREFIX_NAME,
                "OwnerId": "AWS",
                "AddressFamily": "IPv4",
            }
        ]
        self.task = {
            "taskArn": TASK,
            "group": "service:rag-playas-prod-app",
            "clusterArn": "arn:aws:ecs:us-east-1:123456789012:cluster/rag-playas-prod",
            "attachments": [
                {
                    "type": "ElasticNetworkInterface",
                    "details": [{"name": "networkInterfaceId", "value": "eni-backend"}],
                }
            ],
        }
        self.task_arns = [TASK]
        self.options = argparse.Namespace(
            region="us-east-1",
            require_vectors=True,
            require_backend=False,
            chroma_host=None,
            ollama_base_url=None,
            client_group=None,
            bastion_group=None,
        )
        self.aws_patch = patch.object(guard, "aws", side_effect=self.fake_aws)
        self.aws_patch.start()
        self.addCleanup(self.aws_patch.stop)
        self.metadata_patch = patch.object(
            guard, "metadata", side_effect=lambda: copy.deepcopy(self.document)
        )
        self.metadata_patch.start()
        self.addCleanup(self.metadata_patch.stop)

    def fake_aws(self, region, service, operation, *args):
        self.calls.append((region, service, operation, args))
        if operation == "get-caller-identity":
            return {"Account": ACCOUNT}
        if operation == "describe-vpcs":
            return {"Vpcs": [{"VpcId": VPC}]}
        if operation == "describe-instances":
            values = [self.bastion] if "--instance-ids" in args else self.vectors
            return {"Reservations": [{"Instances": copy.deepcopy(values)}]}
        if operation == "describe-security-groups":
            values = (
                [self.groups[g] for g in args[1:]]
                if args[0] == "--group-ids"
                else [self.groups[CG]]
                if CG in self.groups
                else []
            )
            return {"SecurityGroups": copy.deepcopy(values)}
        if operation == "describe-managed-prefix-lists":
            return {"PrefixLists": copy.deepcopy(self.prefix_lists)}
        if operation == "describe-network-interfaces":
            return {"NetworkInterfaces": copy.deepcopy(self.members[args[1].split("=")[-1]])}
        if operation == "list-tasks":
            return {"taskArns": list(self.task_arns)}
        if operation == "describe-tasks":
            return {"tasks": [copy.deepcopy(self.task)]}
        raise AssertionError("Unexpected read operation: " + operation)

    def reject(self):
        with self.assertRaises(guard.GuardError):
            guard.context(self.options)

    def test_existing_private_profile_with_stopped_backend_is_valid(self):
        profile = guard.context(self.options)
        self.assertEqual(
            list(profile.values()), [BID, BG, VPC, "172.31.2.10", "172.31.3.10", CG, ACCOUNT]
        )
        self.assertNotIn("list-tasks", [row[2] for row in self.calls])
        self.assertNotIn("describe-managed-prefix-lists", [row[2] for row in self.calls])

    def test_console_ssh_accepts_regional_prefix_in_combined_and_split_rules(self):
        prefix = [{"PrefixListId": PREFIX_ID}]
        self.groups[CS]["IpPermissions"][0]["PrefixListIds"] = prefix
        self.groups[OS]["IpPermissions"].append(dict(source_rule(22, []), PrefixListIds=prefix))

        self.assertEqual(guard.context(self.options)["client_sg_id"], CG)
        self.assertEqual(
            [call for call in self.calls if call[2] == "describe-managed-prefix-lists"],
            [
                (
                    "us-east-1",
                    "ec2",
                    "describe-managed-prefix-lists",
                    (
                        "--filters",
                        f"Name=prefix-list-name,Values={PREFIX_NAME}",
                        "Name=owner-id,Values=AWS",
                    ),
                )
            ],
        )

    def test_console_ssh_rejects_unknown_or_mixed_prefixes(self):
        ssh = self.groups[CS]["IpPermissions"][0]
        for ids in (["pl-99999999"], [PREFIX_ID, "pl-99999999"], [None]):
            with self.subTest(ids=ids):
                ssh["PrefixListIds"] = [{"PrefixListId": value} for value in ids]
                self.reject()

    def test_console_ssh_rejects_unverified_prefix_list_metadata(self):
        self.groups[OS]["IpPermissions"][0]["PrefixListIds"] = [{"PrefixListId": PREFIX_ID}]
        verified = self.prefix_lists[0]
        for matches in (
            [],
            [verified, dict(verified, PrefixListId="pl-99999999")],
            [dict(verified, OwnerId=ACCOUNT)],
            [dict(verified, PrefixListName="com.amazonaws.us-west-2.ec2-instance-connect")],
            [dict(verified, AddressFamily="IPv6")],
            [dict(verified, PrefixListId="invalid")],
        ):
            with self.subTest(matches=matches):
                self.prefix_lists = matches
                self.reject()

    def test_console_prefix_does_not_replace_bastion_ssh(self):
        self.groups[CS]["IpPermissions"][0] = dict(
            source_rule(22, []), PrefixListIds=[{"PrefixListId": PREFIX_ID}]
        )
        self.reject()

    def test_regional_prefix_is_rejected_on_api_ports_and_bastion(self):
        self.groups[CS]["IpPermissions"][0]["PrefixListIds"] = [{"PrefixListId": PREFIX_ID}]
        for group, index in ((CS, 1), (OS, 1), (BG, 0)):
            with self.subTest(group=group):
                rule = self.groups[group]["IpPermissions"][index]
                rule["PrefixListIds"] = [{"PrefixListId": PREFIX_ID}]
                self.reject()
                del rule["PrefixListIds"]

    def test_console_ssh_rejects_cidrs_and_extra_groups_even_with_regional_prefix(self):
        approved = {"PrefixListIds": [{"PrefixListId": PREFIX_ID}]}
        for extra in (
            {"IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
            {"Ipv6Ranges": [{"CidrIpv6": "::/0"}]},
            {"UserIdGroupPairs": [{"GroupId": BG}, {"GroupId": CG}]},
        ):
            with self.subTest(extra=extra):
                self.groups[CS]["IpPermissions"][0] = source_rule(22, [BG]) | approved | extra
                self.reject()

    def test_initial_deployment_can_have_no_vectors_or_client_group(self):
        self.options.require_vectors = False
        self.vectors = []
        del self.groups[CG]
        profile = guard.context(self.options)
        self.assertEqual(
            (profile["chroma_private_ip"], profile["ollama_private_ip"], profile["client_sg_id"]),
            ("-", "-", "-"),
        )

    def test_pre_apply_rejects_public_bastion_before_vector_mutations(self):
        self.options.require_vectors = False
        self.vectors = []
        del self.groups[CG]
        self.groups[BG]["IpPermissions"][0]["IpRanges"][0]["CidrIp"] = "0.0.0.0/0"
        self.reject()
        self.assertEqual(sum(call[2] == "describe-instances" for call in self.calls), 1)

    def test_missing_restricted_profile_cannot_be_reused(self):
        self.vectors = []
        del self.groups[CG]
        self.reject()

    def test_region_mismatch_fails_before_metadata_or_aws(self):
        self.options.region = "us-west-2"
        self.reject()
        self.assertEqual(self.calls, [])
        guard.metadata.assert_not_called()

    def test_ec2_region_or_account_mismatch_is_rejected(self):
        for field, value in (("region", "us-west-2"), ("accountId", "999999999999")):
            with self.subTest(field=field):
                original = self.document[field]
                self.document[field] = value
                self.reject()
                self.document[field] = original

    def test_other_ec2_cannot_claim_bastion_context(self):
        for field, value in (("VpcId", "vpc-other"), ("PrivateIpAddress", "172.31.99.99")):
            with self.subTest(field=field):
                original = self.bastion[field]
                self.bastion[field] = value
                self.reject()
                self.bastion[field] = original
        self.bastion["Tags"] = [{"Key": "Name", "Value": "rag-playas-frontend"}]
        self.reject()

    def test_requested_bastion_group_must_be_actually_associated(self):
        self.options.bastion_group = "sg-99999999"
        self.reject()

    def test_additional_bastion_group_cannot_bypass_its_restricted_rules(self):
        self.bastion["SecurityGroups"].append({"GroupId": "sg-99999999"})
        self.reject()
        self.assertFalse(any(call[2] == "describe-security-groups" for call in self.calls))

    def test_bastion_group_cannot_authorize_another_instance(self):
        self.members[BG].append(
            {"NetworkInterfaceId": "eni-other", "Attachment": {"InstanceId": OID}}
        )
        self.reject()

    def test_bastion_universal_ingress_is_not_accepted_as_restricted(self):
        self.groups[BG]["IpPermissions"][0]["IpRanges"][0]["CidrIp"] = "0.0.0.0/0"
        self.reject()

    def test_session_manager_accepts_bastion_with_no_ingress(self):
        self.groups[BG]["IpPermissions"] = []
        self.assertEqual(guard.context(self.options)["bastion_id"], BID)

    def test_unknown_bastion_ingress_is_rejected(self):
        del self.groups[BG]["IpPermissions"]
        self.reject()

    def test_partial_or_ambiguous_vector_inventory_is_rejected(self):
        for values in ([self.vectors[0]], [*self.vectors, self.vectors[0]]):
            with self.subTest(count=len(values)):
                self.vectors = values
                self.reject()

    def test_vector_in_other_vpc_is_rejected(self):
        self.vectors[0]["VpcId"] = "vpc-other"
        self.reject()

    def test_public_or_localhost_deployment_endpoint_is_rejected(self):
        for address in ("203.0.113.10", "127.0.0.1", "localhost", "169.254.169.254"):
            with self.subTest(address=address):
                self.vectors[0]["PrivateIpAddress"] = address
                self.reject()

    def test_additional_attached_group_with_public_ingress_is_rejected(self):
        self.groups["sg-55555555"] = {
            "GroupId": "sg-55555555",
            "VpcId": VPC,
            "IpPermissions": [{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}],
        }
        self.vectors[0]["SecurityGroups"].append({"GroupId": "sg-55555555"})
        self.reject()

    def test_cidr_ipv6_wrong_group_and_wrong_ports_are_rejected(self):
        original = copy.deepcopy(self.groups[CS]["IpPermissions"])
        invalid = [
            {
                "IpProtocol": "tcp",
                "FromPort": 8000,
                "ToPort": 8000,
                "IpRanges": [{"CidrIp": "172.31.0.0/16"}],
            },
            {
                "IpProtocol": "tcp",
                "FromPort": 8000,
                "ToPort": 8000,
                "Ipv6Ranges": [{"CidrIpv6": "::/0"}],
            },
            source_rule(8000, ["sg-99999999"]),
            source_rule(22, [BG, CG]),
            source_rule(8080, [BG]),
        ]
        for rule in invalid:
            with self.subTest(rule=rule):
                self.groups[CS]["IpPermissions"] = [original[0], rule]
                self.reject()

    def test_client_identity_group_must_not_add_ingress_or_egress_grants(self):
        for field in ("IpPermissions", "IpPermissionsEgress"):
            with self.subTest(field=field):
                self.groups[CG][field] = [source_rule(22, [BG])]
                self.reject()
                self.groups[CG][field] = []

    def test_backend_member_is_allowed_when_ecs_attests_its_eni(self):
        self.members[CG] = [{"NetworkInterfaceId": "eni-backend"}]
        self.assertEqual(guard.context(self.options)["client_sg_id"], CG)
        self.assertIn("describe-tasks", [row[2] for row in self.calls])

    def test_post_startup_requires_a_positive_effective_backend_association(self):
        self.options.require_backend = True
        self.reject()
        self.members[CG] = [{"NetworkInterfaceId": "eni-backend"}]
        self.assertEqual(guard.context(self.options)["client_sg_id"], CG)

    def test_backend_requirement_cannot_be_used_without_restricted_vectors(self):
        self.options.require_vectors = False
        self.options.require_backend = True
        self.reject()
        self.assertEqual(self.calls, [])
        guard.metadata.assert_not_called()

    def test_post_startup_rejects_another_backend_eni_without_the_client_group(self):
        self.options.require_backend = True
        self.members[CG] = [{"NetworkInterfaceId": "eni-backend"}]
        self.task["attachments"].append(
            {
                "type": "ElasticNetworkInterface",
                "details": [{"name": "networkInterfaceId", "value": "eni-backend-missing-group"}],
            }
        )
        self.reject()

    def test_incomplete_task_description_cannot_accredit_all_backend_members(self):
        self.members[CG] = [{"NetworkInterfaceId": "eni-backend"}]
        self.task_arns.append(TASK + "-missing")
        self.reject()

    def test_client_group_member_outside_backend_is_rejected(self):
        self.members[CG] = [{"NetworkInterfaceId": "eni-frontend"}]
        self.reject()

    def test_other_ecs_service_is_rejected_even_if_eni_matches(self):
        self.members[CG] = [{"NetworkInterfaceId": "eni-backend"}]
        self.task["group"] = "service:rag-playas-prod-frontend"
        self.reject()

    def test_direct_ecs_deployment_accepts_only_accredited_endpoints_and_group(self):
        self.options.chroma_host = "172.31.2.10"
        self.options.ollama_base_url = "http://172.31.3.10:11434"
        self.options.client_group = CG
        self.assertEqual(guard.context(self.options)["chroma_private_ip"], self.options.chroma_host)
        for field, values in (
            ("chroma_host", ["203.0.113.10", "172.31.2.11"]),
            (
                "ollama_base_url",
                [
                    "http://203.0.113.11:11434",
                    "http://172.31.3.10:11434/api/tags",
                    "http://user@172.31.3.10:11434",
                    "http://172.31.3.10:invalid",
                ],
            ),
            ("client_group", ["sg-99999999"]),
        ):
            original = getattr(self.options, field)
            for value in values:
                with self.subTest(field=field, value=value):
                    setattr(self.options, field, value)
                    self.reject()
            setattr(self.options, field, original)

    def test_cli_tsv_contains_only_seven_fixed_nonsecret_tokens(self):
        out = io.StringIO()
        with (
            patch(
                "sys.argv",
                [
                    "guard",
                    "context",
                    "--region",
                    "us-east-1",
                    "--require-vectors",
                    "--format",
                    "tsv",
                ],
            ),
            redirect_stdout(out),
        ):
            self.assertEqual(guard.main(), 0)
        self.assertEqual(
            out.getvalue().strip().split("\t"),
            [BID, BG, VPC, "172.31.2.10", "172.31.3.10", CG, ACCOUNT],
        )


class InputAndTransportTests(unittest.TestCase):
    def test_administration_source_is_exactly_one_ipv4_address(self):
        self.assertEqual(guard.admin_cidr("198.51.100.7/32"), "198.51.100.7/32")
        for value in ("", "0.0.0.0/0", "198.51.100.0/24", "127.0.0.1/32", "224.0.0.1/32", "::/0"):
            with self.subTest(value=value), self.assertRaises(guard.GuardError):
                guard.admin_cidr(value)

    def test_aws_wrapper_rejects_mutation_before_starting_process(self):
        with patch.object(guard.subprocess, "run") as run, self.assertRaises(guard.GuardError):
            guard.aws("us-east-1", "ec2", "authorize-security-group-ingress")
        run.assert_not_called()

    def test_empty_or_invalid_group_ids_cannot_request_all_security_groups(self):
        for values in ((), ("",), ("not-a-group",)):
            with (
                self.subTest(values=values),
                patch.object(guard, "aws") as aws,
                self.assertRaises(guard.GuardError),
            ):
                guard.groups("us-east-1", *values)
            aws.assert_not_called()

    def test_aws_read_has_bounded_time_and_does_not_expose_stderr(self):
        failure = subprocess.CompletedProcess([], 1, b"", b"credential-like-private-output")
        with patch.object(guard.subprocess, "run", return_value=failure) as run:
            with self.assertRaises(guard.GuardError) as error:
                guard.aws("us-east-1", "ec2", "describe-vpcs")
        self.assertNotIn("credential-like", str(error.exception))
        self.assertEqual(run.call_args.kwargs["timeout"], 15)
        self.assertNotIn("shell", run.call_args.kwargs)

    def test_metadata_uses_fixed_local_imdsv2_and_closes_connection(self):
        connection = Mock()
        token = Mock(status=200)
        token.read.return_value = b"synthetic-token"
        document = Mock(status=200)
        document.read.return_value = json.dumps({"instanceId": BID}).encode()
        connection.getresponse.side_effect = [token, document]
        with patch.object(guard.http.client, "HTTPConnection", return_value=connection) as factory:
            self.assertEqual(guard.metadata(), {"instanceId": BID})
        factory.assert_called_once_with("169.254.169.254", timeout=2)
        self.assertEqual(
            connection.request.call_args_list[0].args[:2], ("PUT", "/latest/api/token")
        )
        self.assertEqual(
            connection.request.call_args_list[1].kwargs["headers"],
            {"X-aws-ec2-metadata-token": "synthetic-token"},
        )
        connection.close.assert_called_once()

    def test_metadata_failure_has_no_fallback_to_environment_or_public_host(self):
        connection = Mock()
        connection.getresponse.return_value = Mock(status=401, read=Mock(return_value=b"rejected"))
        with (
            patch.object(guard.http.client, "HTTPConnection", return_value=connection),
            self.assertRaises(guard.GuardError),
        ):
            guard.metadata()
        self.assertEqual(connection.request.call_count, 1)
        connection.close.assert_called_once()

    def test_host_identity_requires_safe_public_file_and_known_ed25519_entry(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary).resolve() / "known_hosts"
            path.write_text("synthetic public identities\n")
            path.chmod(0o600)
            absent = subprocess.CompletedProcess([], 1, b"", b"")
            present = subprocess.CompletedProcess(
                [], 0, b"198.51.100.8 ssh-ed25519 AAAAC3NzaSynthetic\n", b""
            )
            with patch.object(guard.subprocess, "run", side_effect=[absent, present]) as run:
                self.assertEqual(guard.host_key(str(path), "198.51.100.8", BID), "198.51.100.8")
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args_list[0].args[0][2], BID)
            self.assertFalse(any("keyscan" in str(c) for c in run.call_args_list))

    def test_instance_alias_works_without_a_public_address(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary).resolve() / "known_hosts_current"
            path.write_text("synthetic public identities\n")
            path.chmod(0o644)
            present = subprocess.CompletedProcess(
                [], 0, (BID + " ssh-ed25519 AAAAC3NzaSynthetic\n").encode(), b""
            )
            with patch.object(guard.subprocess, "run", return_value=present) as run:
                self.assertEqual(guard.host_key(str(path), None, BID), BID)
            run.assert_called_once()

    def test_unsafe_or_missing_identity_never_starts_ssh_or_reads_private_key(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            public = root / "known_hosts"
            public.write_text("synthetic\n")
            public.chmod(0o666)
            linked = root / "known_hosts_link"
            linked.symlink_to(public)
            key = root / "vockey.pem"
            key.write_text("synthetic private placeholder\n")
            for path in (public, linked, key, root / "known_hosts_missing"):
                with (
                    self.subTest(path=path.name),
                    patch.object(guard.subprocess, "run") as run,
                    self.assertRaises(guard.GuardError),
                ):
                    guard.host_key(str(path), "198.51.100.8", BID)
                run.assert_not_called()

    def test_unknown_identity_is_rejected_instead_of_accepted(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary).resolve() / "known_hosts"
            path.write_text("synthetic\n")
            path.chmod(0o600)
            with (
                patch.object(
                    guard.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], 1, b"", b""),
                ),
                self.assertRaises(guard.GuardError),
            ):
                guard.host_key(str(path), "198.51.100.8", BID)

    def test_cli_reports_guard_failure_without_traceback_or_payload(self):
        error = io.StringIO()
        with (
            patch("sys.argv", ["guard", "context", "--region", "us-west-2"]),
            redirect_stderr(error),
        ):
            self.assertEqual(guard.main(), 1)
        self.assertIn("us-east-1", error.getvalue())
        self.assertNotIn("Traceback", error.getvalue())


if __name__ == "__main__":
    unittest.main()
