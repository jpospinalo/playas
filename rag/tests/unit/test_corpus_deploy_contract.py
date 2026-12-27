"""Offline deployment selection/wiring contracts; never run a cloud entrypoint.

Bash helpers and the image packager run with controlled substitutes for cloud commands.
Runtime configuration lives in disposable paths.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "scripts/corpus_release.sh"
PACKAGE = "gold-a-f1f52a8d992d"
COLLECTION = "rag_playas_gold_a_f1f52a8d992d"
MODEL = "embeddinggemma:latest"
HEAD = "a" * 40
ECS_REFERENCE_FIXTURE = (
    'backend_execution_role_arn = "arn:aws:iam::123456789012:role/AtlasExecution"\n'
    'postgres_secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:atlas/postgres-Abc123"\n'
    'postgres_secret_version_id = "12345678-9012-1234-1234-123456789012"\n'
    'jwt_secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:atlas/jwt-Abc123"\n'
    'openai_api_key_secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:atlas/openai-Abc123"\n'
)


class CorpusDeploymentContracts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="corpus-deploy-contract-")
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.repo, self.bin = self.work / "fixture repo", self.work / "bin"
        self.repo.mkdir()
        self.bin.mkdir()
        self.log, self.forbidden = self.work / "calls.jsonl", self.work / "forbidden.log"
        self.env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL") if key in os.environ}
        self.env.update(
            PATH=str(self.bin) + os.pathsep + self.env.get("PATH", os.defpath),
            CORPUS_CONTRACT_LOG=str(self.log),
            CORPUS_FORBIDDEN_LOG=str(self.forbidden),
            CORPUS_TEST_HEAD=HEAD,
            CORPUS_TEST_REMOTE_HEAD=HEAD,
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONNOUSERSITE="1",
        )
        deny = '#!/bin/sh\nprintf "%s\\n" "$0" >> "$CORPUS_FORBIDDEN_LOG"\nexit 97\n'
        for name in ("aws", "ssh", "scp", "terraform", "curl", "docker", "uv", "sudo", "ollama"):
            self.executable(self.bin / name, deny)
        self.executable(
            self.bin / "git",
            f"#!{sys.executable}\n"
            + """import json, os, sys
args = sys.argv[1:]
with open(os.environ['CORPUS_CONTRACT_LOG'], 'a') as f:
    f.write(json.dumps({'program': 'git', 'args': args}) + '\\n')
command = args[2:] if args[:1] == ['-C'] else args
if command[:1] == ['check-ref-format']:
    os.execv('/usr/bin/git', ['git', *command])
if command[:1] == ['ls-files']:
    raise SystemExit(int(os.environ.get('CORPUS_TEST_UNTRACKED', '0')))
if command[:2] == ['branch', '--show-current']:
    print(os.environ.get('CORPUS_TEST_BRANCH', 'corpus'))
elif command[:1] == ['diff']:
    key = 'CORPUS_TEST_STAGED' if '--cached' in command else 'CORPUS_TEST_DIRTY'
    raise SystemExit(int(os.environ.get(key, '0')))
elif command[:2] == ['rev-parse', 'HEAD']:
    print(os.environ['CORPUS_TEST_HEAD'])
elif command[:2] == ['ls-remote', '--exit-code']:
    if os.environ.get('CORPUS_TEST_REMOTE_ERROR'): raise SystemExit(128)
    ref = os.environ.get('CORPUS_TEST_REMOTE_REF', command[-1])
    print(os.environ['CORPUS_TEST_REMOTE_HEAD'] + '\\t' + ref)
else:
    raise SystemExit('unexpected git arguments: ' + repr(command))
""",
        )

    def tearDown(self):
        self.assertFalse(self.forbidden.exists(), "A cloud/SSH command was attempted")

    def executable(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o700)

    def fake_restore_python(self, returncode=0):
        self.env["CORPUS_TEST_PYTHON_RC"] = str(returncode)
        self.executable(
            self.repo / "rag/.venv/bin/python",
            f"#!{sys.executable}\n"
            + """import json, os, sys
with open(os.environ['CORPUS_CONTRACT_LOG'], 'a') as f:
    f.write(json.dumps({'program': 'python', 'args': sys.argv[1:]}) + '\\n')
raise SystemExit(int(os.environ.get('CORPUS_TEST_PYTHON_RC', '0')))
""",
        )

    def calls(self, program=None):
        rows = (
            [json.loads(line) for line in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )
        return [row for row in rows if program is None or row["program"] == program]

    def bash(self, body, *args):
        script = 'set -euo pipefail; source "$1"; shift; ' + body
        return subprocess.run(
            [
                "/bin/bash",
                "--noprofile",
                "--norc",
                "-c",
                script,
                "corpus-contract",
                str(HELPER),
                *(str(arg) for arg in args),
            ],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )

    def test_autocrlf_checkout_preserves_each_sealed_gold_file(self):
        names = (
            "GOLD_A.jsonl.gz",
            "PROCEDENCIA_GOLD_A.json",
            "manifest.json",
            "README.md",
            "verificar_paquete.py",
        )
        release = self.repo / "data/chroma-releases" / PACKAGE
        release.mkdir(parents=True)
        attrs = ROOT / ".gitattributes"
        if attrs.is_file():
            shutil.copyfile(attrs, self.repo / attrs.name)
        contents = b"synthetic sealed content with LF\n"
        sealed = {name: contents for name in names}
        sealed["GOLD_A.jsonl.gz"] = b"\x1f\x8b\x08\x00synthetic binary\n"
        for name, data in sealed.items():
            (release / name).write_bytes(data)
        ordinary = self.repo / "ordinary.txt"
        ordinary.write_bytes(contents)
        git = ["/usr/bin/git", "-C", str(self.repo), "-c", "core.autocrlf=true"]
        git_env = {**self.env, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        for command in (["init", "--quiet"], ["add", "--", "."]):
            subprocess.run(git + command, env=git_env, check=True, capture_output=True, timeout=10)
        for path in (ordinary, *(release / name for name in names)):
            path.unlink()
        subprocess.run(
            git + ["checkout-index", "--force", "--all"],
            env=git_env,
            check=True,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(ordinary.read_bytes(), b"synthetic sealed content with LF\r\n")
        for name in names:
            with self.subTest(name=name):
                self.assertEqual((release / name).read_bytes(), sealed[name])

    def image_fixture(self, provenance=b'{"synthetic":true}\n'):
        relative = Path("rag/infrastructure/scripts/push_images.sh")
        script = self.repo / relative
        script.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / relative, script)
        (self.repo / "scripts").mkdir()
        shutil.copyfile(HELPER, self.repo / "scripts/corpus_release.sh")
        for rel in (
            ".dockerignore",
            "pyproject.toml",
            "uv.lock",
            "docker/Dockerfile.backend",
            "backend/pyproject.toml",
            "backend/rag/__init__.py",
            "backend/rag/api/main.py",
        ):
            path = self.repo / "rag" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        backend = self.repo / "rag/backend/rag"
        for path in backend.rglob("*"):
            path.chmod(0o700 if path.is_dir() else 0o600)
        backend.chmod(0o700)
        release = self.repo / "data/chroma-releases" / PACKAGE
        release.mkdir(parents=True)
        (self.repo / "data/seed_users.sql").write_text("SELECT 'synthetic seed';\n")
        sealed = b'{"synthetic":true}\n'
        (release / "PROCEDENCIA_GOLD_A.json").write_bytes(provenance)
        (release / "manifest.json").write_text(
            json.dumps(
                {
                    "files": {
                        "PROCEDENCIA_GOLD_A.json": {"sha256": hashlib.sha256(sealed).hexdigest()}
                    }
                }
            )
        )
        verifier = self.repo / "rag/.venv/bin/python"
        self.executable(
            verifier,
            f"#!{sys.executable}\n"
            + """import os, sys
args = sys.argv[1:]
if args[:4] == ['-I', '-S', '-B', '-'] and len(args) == 6:
    os.execv(sys.executable, [sys.executable, *args])
if len(args) == 5 and args[:3] == ['-I', '-S', '-B'] and args[-1] == '--check':
    raise SystemExit(int(os.environ['CORPUS_TEST_PYTHON_RC']))
raise SystemExit('unexpected local Python arguments')
""",
        )
        self.env["CORPUS_TEST_PYTHON_RC"] = str(int(provenance != sealed))
        self.executable(
            self.bin / "aws",
            '#!/bin/sh\nprintf "%s\n" aws >> "$CORPUS_CONTRACT_LOG.aws"\n'
            'case "$1" in sts) echo 123456789012;; ecr) echo synthetic;; *) exit 97;; esac\n',
        )
        self.executable(
            self.bin / "terraform",
            """#!/bin/sh
case "$4" in
  ecr_backend_url) echo fixture.invalid/backend ;;
  ecr_frontend_url) echo fixture.invalid/frontend ;;
  alb_url) echo http://fixture.invalid ;;
  *) exit 97 ;;
esac
""",
        )
        self.executable(
            self.bin / "docker",
            r"""#!/bin/sh
set -eu
printf '%s\n' "$1" >> "$CORPUS_CONTRACT_LOG.docker"
case "$1" in
  login) cat >/dev/null ;;
  build)
    for context; do :; done
    if [ "$context" = "$CORPUS_TEST_RAG" ]; then
      test ! -f "$context/backend/rag/seed_users.sql"
    else
      cmp -s "$context/backend/rag/seed_users.sql" "$CORPUS_TEST_SEED"
      "$CORPUS_TEST_PYTHON_EXECUTABLE" -I -S -B - "$context" <<'PYMODE'
from pathlib import Path
import stat
import sys

context = Path(sys.argv[1])
package = context / "backend/rag"
for path, expected in (
    (context, 0o700), (package, 0o755), (package / "api", 0o755),
    (package / "__init__.py", 0o644), (package / "api/main.py", 0o644),
    (package / "seed_users.sql", 0o444), (package / "PROCEDENCIA_GOLD_A.json", 0o444),
):
    assert stat.S_IMODE(path.stat().st_mode) == expected, f"Modo inesperado: {path.name}"
PYMODE
    fi
    ;;
  run)
    test "$#" -eq 10
    test "$2 $3 $4 $5 $6 $7" = "--rm --pull=never --network=none --read-only --entrypoint python"
    test "$8" = "$CORPUS_TEST_BACKEND_IMAGE"
    test "$9" = "-Bc"
    test "${10}" = "import os; assert os.geteuid() != 0; import rag.api.main"
    exit "${CORPUS_TEST_IMPORT_EXIT:-0}"
    ;;
  push) ;;
  *) exit 97 ;;
esac
""",
        )
        self.env["CORPUS_TEST_RAG"] = str(self.repo / "rag")
        self.env["CORPUS_TEST_SEED"] = str(self.repo / "data/seed_users.sql")
        self.env["CORPUS_TEST_PYTHON_EXECUTABLE"] = sys.executable
        self.env["CORPUS_TEST_BACKEND_IMAGE"] = "fixture.invalid/backend:latest"
        return script

    def run_image_packager(self, script, *args):
        return subprocess.run(
            [
                "/bin/bash",
                "--noprofile",
                "--norc",
                "-c",
                'umask 077; exec /bin/bash --noprofile --norc "$@"',
                "image-packager",
                str(script),
                *args,
            ],
            env=self.env,
            check=False,
            text=True,
            capture_output=True,
            timeout=15,
        )

    def test_image_packager_preserves_valid_gold_path(self):
        result = self.run_image_packager(self.image_fixture())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.log.with_suffix(".jsonl.docker").read_text().splitlines(),
            ["login", "build", "run", "build", "push", "push"],
        )

    def test_managed_image_packager_publishes_frontend_first_and_records_both_digests(self):
        script = self.image_fixture()
        frontend_digest = "sha256:" + "a" * 64
        backend_digest = "sha256:" + "b" * 64
        tag = "deploy-" + "0" * 32
        pushes = self.work / "pushes.log"
        self.env.update(
            FRONTEND_PUSH_DIGEST=frontend_digest,
            BACKEND_PUSH_DIGEST=backend_digest,
            PUSH_LOG=str(pushes),
        )
        self.executable(
            self.bin / "docker",
            """#!/bin/bash
case "$1" in
  login) cat >/dev/null; exit ;;
  build|run) exit ;;
  push) printf '%s\n' "$2" >> "$PUSH_LOG" ;;
  *) exit 97 ;;
esac
case "$2" in
  fixture.invalid/frontend:*)
    [[ "$PUSH_CASE" != frontend_failed ]] || exit 21
    digest="$FRONTEND_PUSH_DIGEST"
    if [[ "$PUSH_CASE" == duplicate ]]; then
      printf '%s: digest: %s size: 100\n' "${2##*:}" "$digest"
    fi ;;
  fixture.invalid/backend:*)
    [[ "$PUSH_CASE" != backend_failed ]] || exit 22
    digest="$BACKEND_PUSH_DIGEST"
    [[ "$PUSH_CASE" != backend_invalid ]] || digest=invalid ;;
  *) exit 97 ;;
esac
printf '%s: digest: %s size: 100\n' "${2##*:}" "$digest"
""",
        )
        for case, expected_pushes, expected_receipts in (
            (
                "valid",
                ["frontend", "backend"],
                {"frontend": frontend_digest, "backend": backend_digest},
            ),
            ("frontend_failed", ["frontend"], {}),
            ("duplicate", ["frontend"], {}),
            ("backend_failed", ["frontend", "backend"], {"frontend": frontend_digest}),
            ("backend_invalid", ["frontend", "backend"], {"frontend": frontend_digest}),
            ("managed_latest", [], {}),
        ):
            with self.subTest(case=case):
                receipt = self.work / case
                receipt.mkdir()
                pushes.write_text("")
                self.env.update(PUSH_CASE=case, ECS_IMAGE_RECEIPT_DIR=str(receipt))
                result = self.run_image_packager(
                    script, "latest" if case == "managed_latest" else tag
                )
                self.assertEqual(result.returncode == 0, case == "valid", result.stderr)
                self.assertEqual(
                    pushes.read_text().splitlines(),
                    [f"fixture.invalid/{name}:{tag}" for name in expected_pushes],
                )
                self.assertEqual(
                    {file.name: file.read_text().strip() for file in receipt.iterdir()},
                    {
                        f"{name}-image-digest.txt": digest
                        for name, digest in expected_receipts.items()
                    },
                )

    def test_image_packager_does_not_publish_if_backend_import_fails(self):
        self.env["CORPUS_TEST_IMPORT_EXIT"] = "23"
        result = self.run_image_packager(self.image_fixture())
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertEqual(
            self.log.with_suffix(".jsonl.docker").read_text().splitlines(),
            ["login", "build", "run"],
        )

    def test_image_packager_rejects_altered_gold_before_cloud_or_docker(self):
        result = self.run_image_packager(self.image_fixture(b'{"synthetic":true}\r\n'))

        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.log.with_suffix(".jsonl.aws").exists())
        self.assertFalse(self.log.with_suffix(".jsonl.docker").exists())

    def test_image_packager_checks_the_copy_that_will_go_into_the_image(self):
        script = self.image_fixture()
        self.executable(
            self.bin / "install",
            '#!/bin/sh\nprintf "%s\n" altered > "$4"\n',
        )

        result = self.run_image_packager(script)

        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.log.with_suffix(".jsonl.aws").exists())
        self.assertFalse(self.log.with_suffix(".jsonl.docker").exists())

    def test_sourcing_is_inert_and_defaults_are_one_release(self):
        result = self.bash(
            'printf "%s|%s|%s" "$CORPUS_RELEASE_PACKAGE" "$CORPUS_RELEASE_COLLECTION" "$CORPUS_RELEASE_MODEL"'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "|".join((PACKAGE, COLLECTION, MODEL)))
        self.assertEqual(self.calls(), [])

    def test_check_uses_fixed_package_and_cannot_fall_back_to_newest_legacy(self):
        self.fake_restore_python()
        legacy = self.repo / "data/newest-july.jsonl.gz"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_bytes(b"synthetic legacy, not an import candidate")
        os.utime(legacy, (2_000_000_000, 2_000_000_000))
        missing = self.bash('corpus_release_check_local "$@"', self.repo)
        self.assertNotEqual(missing.returncode, 0)
        self.assertEqual(self.calls("python"), [])
        (self.repo / "data/chroma-releases" / PACKAGE).mkdir(parents=True)
        checked = self.bash('corpus_release_check_local "$@"', self.repo)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertEqual(
            self.calls("python")[-1]["args"],
            ["-I", "-S", "-B", str(self.repo / "data/restore_gold_release.py"), "--check"],
        )

    def test_restore_and_verify_forward_exact_argv_and_propagate_failure(self):
        self.fake_restore_python()
        receipt = self.work / "receipt directory/receipt.json"
        arguments = [self.repo, "198.51.100.7", "8123", "http://198.51.100.8:11434", receipt]
        for mode in ([], ["--verify-only"]):
            result = self.bash('corpus_release_restore "$@"', *arguments, *mode)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                self.calls("python")[-1]["args"],
                [
                    "-I",
                    "-S",
                    "-B",
                    str(self.repo / "data/restore_gold_release.py"),
                    "--execute",
                    "--host",
                    "198.51.100.7",
                    "--port",
                    "8123",
                    "--ollama-base-url",
                    "http://198.51.100.8:11434",
                    "--receipt",
                    str(receipt),
                    *mode,
                ],
            )
        count = len(self.calls("python"))
        invalid = self.bash('corpus_release_restore "$@"', *arguments, "--recreate")
        self.assertNotEqual(invalid.returncode, 0)
        self.assertEqual(len(self.calls("python")), count)
        self.env["CORPUS_TEST_PYTHON_RC"] = "17"
        failed = self.bash('corpus_release_restore "$@"', *arguments)
        self.assertEqual(failed.returncode, 17)

    def test_published_head_and_selected_inputs_are_explicit(self):
        result = self.bash(
            'corpus_release_published_head "$@"',
            self.repo,
            "https://example.invalid/source.git",
            "corpus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), HEAD)
        calls = [row["args"] for row in self.calls("git")]
        selected_call = next(args for args in calls if "ls-files" in args)
        paths = selected_call[selected_call.index("--") + 1 :]
        self.assertEqual(len(paths), 20)
        self.assertIn("scripts/bastion_host_key.py", paths)
        self.assertIn("scripts/ecs_secret_refs.py", paths)
        self.assertIn("rag/infrastructure/ecs.tf", paths)
        self.assertIn("scripts/private_vector_access.py", paths)
        self.assertIn("scripts/private_vector_access.sh", paths)
        self.assertIn("vector-infraestructura/access.tf", paths)
        self.assertIn("data/restore_gold_release.py", paths)
        self.assertEqual(
            sum(path.startswith("data/chroma-releases/" + PACKAGE + "/") for path in paths), 5
        )
        self.assertFalse(any("validation/" in path or "769a847" in path for path in paths))
        self.assertEqual(
            calls[-1],
            ["ls-remote", "--exit-code", "https://example.invalid/source.git", "refs/heads/corpus"],
        )
        self.env["CORPUS_TEST_BRANCH"] = "main"
        result = self.bash(
            'corpus_release_published_head "$@"',
            self.repo,
            "https://example.invalid/source.git",
            "main",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), HEAD)
        self.assertEqual(
            self.calls("git")[-1]["args"],
            ["ls-remote", "--exit-code", "https://example.invalid/source.git", "refs/heads/main"],
        )

    def test_deploy_branch_allows_published_features_and_quotes_shell_metacharacters(self):
        for branch in ("feat/equipo-prueba", "feat/nombre'con-comilla"):
            with self.subTest(branch=branch):
                self.env["CORPUS_TEST_BRANCH"] = branch
                result = self.bash(
                    'corpus_release_published_head "$@"',
                    self.repo,
                    "https://example.invalid/source.git",
                    branch,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), HEAD)
                self.assertEqual(self.calls("git")[-1]["args"][-1], f"refs/heads/{branch}")
                result = self.bash(
                    """q=$(corpus_release_shell_quote "$1"); bash -c "printf '%s' $q" """, branch
                )
                self.assertEqual(result.stdout, branch)

    def test_absent_or_invalid_deploy_branch_stops_before_publication_check(self):
        for branches in ((), ("",), ("-develop",), ("corpus; echo unexpected",), ("feat/..",)):
            with self.subTest(branches=branches):
                self.log.unlink(missing_ok=True)
                result = self.bash(
                    'corpus_release_published_head "$@"',
                    self.repo,
                    "https://example.invalid/source.git",
                    *branches,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("DEPLOY_BRANCH", result.stderr)
                self.assertTrue(all(row["args"][0] == "check-ref-format" for row in self.calls()))

    def test_unpublished_dirty_untracked_or_wrong_branch_stops(self):
        for key, value in (
            ("CORPUS_TEST_BRANCH", "main"),
            ("CORPUS_TEST_BRANCH", ""),
            ("CORPUS_TEST_DIRTY", "1"),
            ("CORPUS_TEST_STAGED", "1"),
            ("CORPUS_TEST_UNTRACKED", "1"),
            ("CORPUS_TEST_REMOTE_HEAD", "b" * 40),
            ("CORPUS_TEST_REMOTE_REF", "refs/heads/main"),
            ("CORPUS_TEST_REMOTE_ERROR", "1"),
        ):
            with self.subTest(key=key):
                old = dict(self.env)
                self.env[key] = value
                try:
                    result = self.bash(
                        'corpus_release_published_head "$@"',
                        self.repo,
                        "https://example.invalid/source.git",
                        "corpus",
                    )
                    self.assertNotEqual(result.returncode, 0)
                finally:
                    self.env = old

    def test_tfvars_reads_only_unambiguous_literals(self):
        path = self.work / "synthetic.tfvars"
        path.write_text(
            'chroma_host = "198.51.100.7" # comment\nchroma_port=8123\n', encoding="utf-8"
        )
        for key, default, expected in (
            ("chroma_host", "", "198.51.100.7"),
            ("chroma_port", "8000", "8123"),
            ("missing_port", "8000", "8000"),
        ):
            result = self.bash('corpus_release_tfvar "$@"', path, key, default)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), expected)
        invalid = [
            "chroma_host = var.host\n",
            'chroma_host = "${var.host}"\n',
            'chroma_host = "%{if true}x%{endif}"\n',
            'chroma_host = "one"\nchroma_host = "two"\n',
            'chroma_host = ""\n',
            'chroma_host = ["one"]\n',
        ]
        for value in invalid:
            with self.subTest(value=value):
                path.write_text(value, encoding="utf-8")
                self.assertNotEqual(
                    self.bash('corpus_release_tfvar "$@"', path, "chroma_host").returncode, 0
                )

    def test_wait_uses_only_fixed_model_probe_and_no_real_http(self):
        self.fake_restore_python()
        result = self.bash(
            'corpus_release_wait_ollama "$@"', self.repo, "http://198.51.100.8:11434"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.calls("python")[-1]["args"][-2:], ["http://198.51.100.8:11434", MODEL]
        )
        source = HELPER.read_text()
        self.assertIn('connection.request("GET", "/api/tags"', source)
        self.assertNotIn("/api/embeddings", source)
        self.assertNotIn("/api/generate", source)

    def ecs_secret_refs(self, action, path, **environment):
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                str(ROOT / "scripts/ecs_secret_refs.py"),
                action,
                str(path),
                "--region",
                "us-east-1",
            ],
            env=self.env | environment,
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )

    def test_ecs_reference_profile_round_trip_preserves_pins_and_permissions(self):
        local = self.work / "local.tfvars"
        remote = self.work / "remote.tfvars"
        profile = (
            ECS_REFERENCE_FIXTURE.replace(
                "openai_api_key_secret_arn", "openrouter_api_key_secret_arn"
            ).replace("atlas/openai", "atlas/router")
            + 'openrouter_model = "openai/gpt-4o-mini"\ngemini_model = "gemini-2.5-flash"\n'
        )
        local_text = profile + 'chroma_host = "192.0.2.7"\n'
        local.write_text(local_text)
        environment = {
            "TF_VAR_openai_model": "gpt-4o-mini",
            "TF_VAR_openrouter_model": "unused-pin",
            "TF_VAR_gemini_model": "unused-pin",
        }
        packed = self.ecs_secret_refs("pack", local, **environment)
        self.assertEqual(packed.returncode, 0, packed.stderr)
        expected = profile.replace(
            "openrouter_model =", 'openai_model = "gpt-4o-mini"\nopenrouter_model =', 1
        )
        account, payload = packed.stdout.split()
        self.assertEqual(account, "123456789012")
        self.assertEqual(base64.b64decode(payload).decode(), expected)
        installed = self.ecs_secret_refs("install", remote, ECS_REFERENCES_B64=payload)
        self.assertEqual(installed.returncode, 0, installed.stderr)
        self.assertEqual(remote.read_text(), expected)
        self.assertEqual(remote.stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(
            self.ecs_secret_refs("install", remote, ECS_REFERENCES_B64=payload).returncode,
            0,
        )
        self.assertEqual(local.read_text(), local_text)
        self.assertEqual(remote.read_text(), expected)
        local.write_text(
            local_text.replace('gemini_model = "gemini-2.5-flash"', "gemini_model = null")
        )
        packed = self.ecs_secret_refs("pack", local, **environment)
        self.assertEqual(packed.returncode, 0, packed.stderr)
        self.assertIn("gemini_model = null\n", base64.b64decode(packed.stdout.split()[1]).decode())
        self.assertEqual(self.ecs_secret_refs("check", local, **environment).returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_bastion_projection_preserves_postgres_digest_and_rejects_app_image_pins(self):
        local = self.work / "terraform.tfvars"
        digest_file = "sha256:" + "a" * 64
        digest_env = "sha256:" + "b" * 64
        for literal, expected in (
            (None, f'"{digest_env}"'),
            ("null", "null"),
            (f'"{digest_file}"', f'"{digest_file}"'),
        ):
            with self.subTest(postgres=literal):
                source = ECS_REFERENCE_FIXTURE
                if literal is not None:
                    source += f"postgres_image_digest = {literal}\n"
                local.write_text(source)
                packed = self.ecs_secret_refs(
                    "pack", local, TF_VAR_postgres_image_digest=digest_env
                )
                self.assertEqual(packed.returncode, 0, packed.stderr)
                profile = base64.b64decode(packed.stdout.split()[1]).decode()
                self.assertIn(f"postgres_image_digest = {expected}\n", profile)
                self.assertEqual(local.read_text(), source)
        local.write_text(ECS_REFERENCE_FIXTURE)
        self.assertNotEqual(
            self.ecs_secret_refs("pack", local, TF_VAR_postgres_image_digest="invalid").returncode,
            0,
        )
        for key in ("backend_image_digest", "frontend_image_digest"):
            with self.subTest(app=key):
                local.write_text(ECS_REFERENCE_FIXTURE + f'{key} = "{digest_file}"\n')
                packed = self.ecs_secret_refs("pack", local)
                self.assertNotEqual(packed.returncode, 0)
                self.assertIn("pins manuales", packed.stderr)
                self.assertEqual(packed.stdout, "")
                local.write_text(ECS_REFERENCE_FIXTURE)
                packed = self.ecs_secret_refs("pack", local, **{f"TF_VAR_{key}": digest_env})
                self.assertNotEqual(packed.returncode, 0)
                self.assertIn("pins manuales", packed.stderr)
                self.assertEqual(packed.stdout, "")
        self.assertEqual(self.calls(), [])

    def test_academy_lab_role_requires_the_declared_account_through_transport(self):
        local = self.work / "terraform.tfvars"
        remote = self.work / "remote.tfvars"
        profile = ECS_REFERENCE_FIXTURE.replace("AtlasExecution", "LabRole")
        academy = 'academy_lab_account_id = "123456789012"\n'
        local.write_text(profile + academy)

        packed = self.ecs_secret_refs("pack", local)
        self.assertEqual(packed.returncode, 0, packed.stderr)
        account, payload = packed.stdout.split()
        self.assertEqual(account, "123456789012")
        installed = self.ecs_secret_refs("install", remote, ECS_REFERENCES_B64=payload)
        self.assertEqual(installed.returncode, 0, installed.stderr)
        self.assertIn(academy, remote.read_text())
        self.assertEqual(self.ecs_secret_refs("check", remote).stdout.strip(), account)

        for invalid in (
            profile,
            profile + academy.replace("123456789012", "999999999999"),
            profile + "academy_lab_account_id = true\n",
            profile.replace("role/LabRole", "role/path/LabRole") + academy,
            profile.replace("LabRole", "AtlasExecution") + academy,
            profile.replace("123456789012:secret:atlas/jwt", "999999999999:secret:atlas/jwt")
            + academy,
        ):
            with self.subTest(profile=invalid):
                local.write_text(invalid)
                self.assertNotEqual(self.ecs_secret_refs("pack", local).returncode, 0)

        local.write_text(profile)
        override = self.ecs_secret_refs("pack", local, TF_VAR_academy_lab_account_id="123456789012")
        self.assertNotEqual(override.returncode, 0)
        unscoped_payload = base64.b64encode(profile.encode()).decode()
        unscoped = self.work / "unscoped.tfvars"
        result = self.ecs_secret_refs("install", unscoped, ECS_REFERENCES_B64=unscoped_payload)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(unscoped.exists())

    def test_ecs_reference_profile_rejects_invalid_inputs_without_disclosure(self):
        path = self.work / "terraform.tfvars"
        profile = ECS_REFERENCE_FIXTURE
        invalid_cases = (
            profile.replace("AtlasExecution", "LabRole"),
            profile.replace("12345678-9012-1234-1234-123456789012", "AWSCURRENT"),
            profile.replace("us-east-1", "us-west-2"),
            profile.replace("123456789012:secret:atlas/openai", "999999999999:secret:atlas/openai"),
            profile.replace("atlas/openai", "atlas/jwt"),
            profile.rsplit("openai_api_key_secret_arn", 1)[0],
            profile + 'openai_api_key = "synthetic-private"\n',
            profile + 'openai_model = "${file("synthetic-private")}"\n',
            profile + "openai_model = <<MARK\nvalue\nMARK\n",
        )
        for index, text in enumerate(invalid_cases):
            with self.subTest(index=index):
                path.write_text(text)
                result = self.ecs_secret_refs("check", path)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertNotIn("synthetic-private", result.stderr)
        path.write_text(profile)
        for override in (
            "TF_VAR_postgres_secret_arn",
            "TF_VAR_backend_execution_role_arn",
            "TF_VAR_openai_api_key",
        ):
            with self.subTest(override=override):
                result = self.ecs_secret_refs(
                    "pack", path, **{override: "arn:aws:iam::999999999999:role/Other"}
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("999999999999", result.stderr)
                self.assertEqual(result.stdout, "")
        self.assertEqual(self.calls(), [])

    def test_academy_automatic_profile_provisions_secrets_without_exposing_values(self):
        self.executable(
            self.bin / "aws",
            f"#!{sys.executable}\n"
            + r"""
import json, os, sys
from pathlib import Path

service, operation, *args = sys.argv[1:]
mode = os.environ["ACADEMY_CASE"]
state = Path(os.environ["ACADEMY_MOCK_STATE"])
existing = json.loads(state.read_text()) if state.exists() else {}
with open(os.environ["CORPUS_CONTRACT_LOG"], "a") as log:
    log.write(json.dumps({"program":"aws", "op":operation})+"\n")

def err(code):
    print(f"An error occurred ({code}): synthetic-private-key", file=sys.stderr)
    sys.exit(254)

if service == "sts":
    role = "OtherRole" if mode == "wrong_role" else "LabRole"
    result = {"Account":"123456789012","Arn":f"arn:aws:sts::123456789012:assumed-role/{role}/i-0123456789abcdef0"}
elif service == "ecs":
    result = {"clusters": ["existing"] if mode == "existing_ecs" else [],
              "failures": [{"reason":"MISSING"}]}
elif service == "efs":
    if mode == "new":
        err("FileSystemNotFound")
    result = {"FileSystems": ["existing"] if mode == "existing_efs" else []}
elif operation == "get-secret-value":
    if mode == "denied_read":
        err("AccessDeniedException")
    name = args[args.index("--secret-id")+1]
    if name not in existing:
        err("ResourceNotFoundException")
    assert args[args.index("--query")+1] == "{ARN:ARN,VersionId:VersionId}"
    result = existing[name]
elif operation == "create-secret":
    file = Path(args[args.index("--cli-input-json")+1].removeprefix("file://"))
    assert file.stat().st_mode & 0o777 == 0o600
    data = json.loads(file.read_text())
    name, value = data["Name"], data["SecretString"]
    assert value not in args and value not in os.environ.values()
    if mode == "denied_create":
        err("AccessDeniedException")
    assert name not in existing
    suffix = name.rsplit("/",1)[-1]
    assert name == f"rag-playas/prod/{suffix}"
    if suffix == "postgres":
        pg = json.loads(value)
        assert pg["DATABASE_URL"] == f"postgresql+asyncpg://atlas:{pg['POSTGRES_PASSWORD']}@localhost:5432/atlas"
    elif suffix == "jwt":
        assert len(value) == 64
    else:
        assert value == "synthetic-private-key"
    result = {"ARN":f"arn:aws:secretsmanager:us-east-1:123456789012:secret:{name}-Abc123",
              "VersionId":"12345678-9012-1234-1234-123456789012"}
    existing[name] = result
    state.write_text(json.dumps(existing))
else:
    raise SystemExit("unexpected call")
print(json.dumps(result))
""",
        )
        path = self.work / "generated.tfvars"
        pins = self.ecs_secret_refs(
            "academy-pins",
            path,
            TF_VAR_openai_model="synthetic-model",
            TF_VAR_postgres_image_digest="sha256:" + "a" * 64,
        )
        self.assertEqual(pins.returncode, 0, pins.stderr)
        self.assertNotEqual(
            self.ecs_secret_refs(
                "academy-pins", path, TF_VAR_backend_image_digest="manual"
            ).returncode,
            0,
        )
        command = [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(ROOT / "scripts/ecs_secret_refs.py"),
            "academy-init",
            str(path),
            "--region",
            "us-east-1",
            "--account",
            "123456789012",
            "--instance-id",
            "i-0123456789abcdef0",
        ]
        env = self.env | {
            "ACADEMY_MOCK_STATE": str(self.work / "secrets.json"),
            "ECS_REFERENCES_B64": pins.stdout.strip(),
        }
        for case in (
            "wrong_role",
            "existing_ecs",
            "existing_efs",
            "denied_read",
            "denied_create",
            "new",
            "reuse",
        ):
            with self.subTest(case=case):
                self.log.unlink(missing_ok=True)
                result = subprocess.run(
                    command,
                    env=env | {"ACADEMY_CASE": case},
                    input="synthetic-private-key",
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                self.assertNotIn("synthetic-private-key", result.stdout + result.stderr)
                operations = [row["op"] for row in self.calls("aws")]
                if case in ("new", "reuse"):
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(operations.count("create-secret"), 3 if case == "new" else 0)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    profile = path.read_text()
                    self.assertNotIn("synthetic-private-key", profile)
                    self.assertIn('academy_lab_account_id = "123456789012"', profile)
                    self.assertIn('openai_model = "synthetic-model"', profile)
                    self.assertIn("postgres_image_digest", profile)
                    self.assertIn(
                        'postgres_secret_version_id = "12345678-9012-1234-1234-123456789012"',
                        profile,
                    )
                    if case == "new":
                        original = profile
                    else:
                        self.assertEqual(profile, original)
                    path.unlink()
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(path.exists())
                    self.assertEqual(
                        operations.count("create-secret"), int(case == "denied_create")
                    )

    def test_fresh_checkout_guard_preserves_existing_files_directories_and_symlinks(self):
        source = (ROOT / "scripts/deploy_bastion_ec2.sh").read_text()
        guard = source.split("<<'FRESH_BASTION_CHECK'\n", 1)[1].split("\nFRESH_BASTION_CHECK", 1)[0]
        self.assertIn('[[ -e "${HOME}/playas" || -L "${HOME}/playas" ]]', guard)
        self.assertNotIn("apt-get", guard)
        self.assertNotIn("rm -rf", guard)
        homes = {
            kind: self.work / (kind + " home")
            for kind in ("absent", "directory", "file", "symlink", "broken")
        }
        for home in homes.values():
            home.mkdir()
        directory = homes["directory"] / "playas"
        directory.mkdir()
        (directory / "state.bin").write_bytes(b"synthetic state\x00\xff")
        (homes["file"] / "playas").write_bytes(b"synthetic configuration\n")
        (homes["symlink"] / "playas").symlink_to(directory, target_is_directory=True)
        (homes["broken"] / "playas").symlink_to(
            self.work / "missing target", target_is_directory=True
        )

        def snapshot():
            return {
                str(path.relative_to(self.work)): (
                    ("symlink", os.readlink(path))
                    if path.is_symlink()
                    else ("directory", path.stat().st_mode)
                    if path.is_dir()
                    else ("file", path.read_bytes(), path.stat().st_mode)
                )
                for path in self.work.rglob("*")
            }

        before = snapshot()
        for kind, home in homes.items():
            with self.subTest(kind=kind):
                self.env["HOME"] = str(home)
                result = self.bash(guard)
                self.assertEqual(result.returncode == 0, kind == "absent", result.stderr)
                self.assertEqual(snapshot(), before)
        self.assertFalse((homes["absent"] / "playas").exists())
        self.assertEqual(self.calls(), [])

    def test_bastion_checks_before_aws_and_clones_the_published_commit(self):
        source = (ROOT / "scripts/deploy_bastion_ec2.sh").read_text()
        first_aws = source.index("aws ecs describe-clusters")
        self.assertLess(
            source.index(
                'corpus_release_published_head "${REPO_DIR}" "${REPO_URL}" "${DEPLOY_BRANCH}"'
            ),
            first_aws,
        )
        self.assertIn('DEPLOY_BRANCH="${DEPLOY_BRANCH:-$(git -C', source)
        self.assertIn("DEPLOY_BRANCH=${DEPLOY_BRANCH_SSH}", source)
        self.assertLess(source.index('corpus_release_check_local "${REPO_DIR}"'), first_aws)
        self.assertLess(
            source.index('ecs_secret_refs.py" pack'),
            source.index("aws sts get-caller-identity"),
        )
        fresh_end = source.index("\nFRESH_BASTION_CHECK", source.index("<<'FRESH_BASTION_CHECK'"))
        self.assertLess(fresh_end, source.index("ECS_REFERENCES_B64='${ECS_REFERENCES_B64}'"))
        self.assertNotIn("~/seed_data/seed_users.sql", source)
        self.assertNotIn("SEED_NEW_DATABASE", source)
        remote = source.split("<<'REMOTE_SCRIPT'\n", 1)[1].split("\nREMOTE_SCRIPT", 1)[0]
        self.assertLess(
            remote.index('if [[ -e "${HOME}/playas" || -L "${HOME}/playas" ]]'),
            remote.index("apt-get update"),
        )
        self.assertNotIn("rm -rf ~/playas", source)
        self.assertNotIn(".openai_api_key", source)
        self.assertLess(
            source.index("update_existing_bastion\n  exit 0"),
            source.index('corpus_release_read_openai_key "'),
        )
        self.assertLess(fresh_end, source.index("ATLAS_OPENAI_KEY=%s"))
        self.assertLess(
            remote.index("ecs_secret_refs.py academy-init"),
            remote.index("vector-infraestructura/scripts/deploy.sh"),
        )
        self.assertLess(
            remote.index('if [[ "${BOOTSTRAP_ONLY:-0}" == "1" ]]'),
            remote.index("ecs_secret_refs.py install"),
        )
        self.assertLess(
            remote.index("ecs_secret_refs.py install"),
            remote.index("vector-infraestructura/scripts/deploy.sh"),
        )
        self.assertLess(
            remote.index("La cuenta del bastion no coincide"),
            remote.index("vector-infraestructura/scripts/deploy.sh"),
        )
        self.assertIn('git clone --branch "${DEPLOY_BRANCH}" --single-branch "${REPO_URL}"', remote)
        self.assertIn('git checkout --detach "${DEPLOY_COMMIT}"', source)
        self.assertIn("git rev-parse HEAD", source)
        self.assertRegex(source, r"DEPLOY_COMMIT=.*DEPLOY_COMMIT")
        self.assertNotIn("ls -t", source)
        self.assertNotIn("LATEST_EXPORT", source)
        self.assertNotIn("import_to_chromadb.py", source)

    def test_fresh_bastion_keeps_secrets_then_vector_then_app(self):
        source = (ROOT / "scripts/deploy_bastion_ec2.sh").read_text()
        remote = source.split("<<'REMOTE_SCRIPT'\n", 1)[1].split("\nREMOTE_SCRIPT", 1)[0]
        vector = "ATLAS_FULL_DEPLOY=1 ./vector-infraestructura/scripts/deploy.sh --auto-approve"
        app = 'sg docker -c "./rag/infrastructure/scripts/deploy.sh --new" </dev/null'
        self.assertLess(remote.index("ecs_secret_refs.py academy-init"), remote.index(vector))
        self.assertLess(remote.index(vector), remote.index(app))
        self.assertNotIn("--update", remote)

    def test_vector_publishes_collection_and_model_only_after_restore(self):
        source = (ROOT / "vector-infraestructura/scripts/deploy.sh").read_text()
        restore = source.index('corpus_release_restore "${REPO_DIR}"')
        for text in (
            'update_env "${RAG_ENV}" "CHROMA_COLLECTION" "${CORPUS_RELEASE_COLLECTION}"',
            'update_env "${RAG_ENV}" "OLLAMA_EMBEDDING_MODEL" "${CORPUS_RELEASE_MODEL}"',
            'update_tfvars "${ECS_TFVARS}" "chroma_collection" "${CORPUS_RELEASE_COLLECTION}"',
            'update_tfvars "${ECS_TFVARS}" "ollama_embedding_model" "${CORPUS_RELEASE_MODEL}"',
        ):
            self.assertGreater(source.index(text), restore)
        self.assertLess(
            source.index('corpus_release_check_local "${REPO_DIR}"'),
            source.index('terraform -chdir="${VECTOR_INFRA_DIR}" init'),
        )
        self.assertNotIn("ls -t", source)
        self.assertNotIn("import_to_chromadb.py", source)

    def test_direct_ecs_verifies_and_forces_the_same_configuration(self):
        source = (ROOT / "rag/infrastructure/scripts/deploy.sh").read_text()
        verify = source.index('corpus_release_restore "${REPO_DIR}"')
        init = source.index('terraform -chdir="${INFRA_DIR}" init')
        self.assertLess(verify, init)
        self.assertIn('"${RECEIPT_DIR}/receipt.json" --verify-only', source)
        for value in (
            "chroma_collection=${CORPUS_RELEASE_COLLECTION}",
            "ollama_embedding_model=${CORPUS_RELEASE_MODEL}",
            "chroma_host=${CHROMA_HOST_VAL}",
            "chroma_port=${CHROMA_PORT_VAL}",
            "ollama_base_url=${OLLAMA_URL_VAL}",
        ):
            self.assertIn(value, source)
        self.assertNotIn(
            "corpus_release_published_head", source
        )  # Detached approved checkout is valid remotely.
        self.assertIn(
            "value = var.chroma_collection", (ROOT / "rag/infrastructure/ecs.tf").read_text()
        )
        self.assertIn(
            "value = var.ollama_embedding_model", (ROOT / "rag/infrastructure/ecs.tf").read_text()
        )

    def test_private_access_helper_is_inert_when_sourced(self):
        result = self.bash('source "$1"', ROOT / "scripts/private_vector_access.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [])

    def test_managed_terraform_profile_rejects_implicit_or_other_profiles_without_cloud(self):
        cases = (
            ("defaults", "", None, {}, True),
            (
                "explicit",
                'project = "rag-playas"\nenvironment = "prod"\naws_region = "us-east-1"\n',
                None,
                {},
                True,
            ),
            ("project", 'project = "otro"\n', None, {}, False),
            ("environment", 'environment = "dev"\n', None, {}, False),
            ("region", 'aws_region = "us-west-2"\n', None, {}, False),
            ("interpolation", 'project = "${var.project}"\n', None, {}, False),
            ("automatic", "", "override.auto.tfvars", {}, False),
            ("json", "", "terraform.tfvars.json", {}, False),
            ("environment_project", "", None, {"TF_VAR_project": "otro"}, False),
            ("empty_environment_project", "", None, {"TF_VAR_project": ""}, False),
            ("environment_region", "", None, {"TF_VAR_aws_region": "us-west-2"}, False),
            ("implicit_args", "", None, {"TF_CLI_ARGS_apply": "-target=unexpected"}, False),
        )
        for name, text, extra, env, expected in cases:
            with self.subTest(case=name):
                directory = self.work / name
                directory.mkdir()
                profile = directory / "terraform.tfvars"
                profile.write_text(text)
                if extra:
                    (directory / extra).write_text("{}" if extra.endswith(".json") else text)
                self.env.update(env)
                try:
                    result = self.bash(
                        'source "$1"; private_vector_tf_profile "$2" us-east-1',
                        ROOT / "scripts/private_vector_access.sh",
                        profile,
                    )
                finally:
                    for key in env:
                        self.env.pop(key, None)
                self.assertEqual(result.returncode == 0, expected, result.stderr)
                self.assertFalse(self.forbidden.exists())
                self.assertEqual(self.calls(), [])

    def test_bastion_uses_session_manager_with_trusted_host_before_secrets(self):
        source = (ROOT / "scripts/deploy_bastion_ec2.sh").read_text()
        first_aws = source.index("aws ecs describe-clusters")
        self.assertLess(first_aws, source.index("command -v session-manager-plugin"))
        for forbidden in (
            "ADMIN_SSH_CIDR",
            "PublicIpAddress",
            "authorize-security-group-ingress",
            "revoke-security-group-ingress",
            "StrictHostKeyChecking=accept-new",
        ):
            self.assertNotIn(forbidden, source)
        self.assertIn("KNOWN_HOSTS_FILE", source)
        self.assertIn("StrictHostKeyChecking=yes", source)
        self.assertIn("UpdateHostKeys=no", source)
        self.assertIn("ssm start-session", source)
        self.assertIn("--target %h --document-name AWS-StartSSHSession", source)
        self.assertIn('"${SSH_USER}@${INSTANCE_ID}"', source)
        pin = source.index("host-key")
        self.assertLess(pin, source.index("for i in $(seq"))
        self.assertLess(pin, source.index("ECS_REFERENCES_B64='${ECS_REFERENCES_B64}'"))
        create_group = source.index("aws ec2 create-security-group")
        self.assertLess(
            source.index('INSTANCE_STATE="$(verify_bastion_association)"'), create_group
        )
        self.assertLess(source.index("aws ec2 describe-network-interfaces"), create_group)
        self.assertLess(source.index("bastion-ingress"), source.index("aws ec2 run-instances"))

    def test_fresh_bastion_stops_before_ssh_when_session_manager_denies_the_host_key(self):
        scripts = self.repo / "scripts"
        scripts.mkdir()
        for name in (
            "deploy_bastion_ec2.sh",
            "bastion_host_key.py",
            "private_vector_access.sh",
            "private_vector_access.py",
        ):
            shutil.copyfile(ROOT / "scripts" / name, scripts / name)
        (scripts / "corpus_release.sh").write_text(
            "CORPUS_RELEASE_PACKAGE=synthetic\n"
            'corpus_release_published_head() { printf "%s\\n" "$CORPUS_TEST_HEAD"; }\n'
            "corpus_release_check_local() { return 0; }\n"
            "corpus_release_read_openai_key() { echo synthetic-test-only; }\n"
        )
        (self.repo / "rag").mkdir()
        (self.repo / "rag" / ".env").touch()
        key_file = self.work / "vockey.pem"
        key_file.touch()
        self.env.update(KEY_FILE=str(key_file), BOOTSTRAP_ONLY="1", DEPLOY_BRANCH="main")
        self.executable(self.bin / "session-manager-plugin", "#!/bin/sh\nexit 0\n")
        self.executable(
            self.bin / "aws",
            f"#!{sys.executable}\n"
            + """import json, os, sys
args = sys.argv[1:]
with open(os.environ["CORPUS_CONTRACT_LOG"],"a") as log:
    log.write(json.dumps({"program":"aws","args":args})+"\\n")
command = args[1]
if command == "describe-clusters":
    print("None")
elif command == "describe-vpcs":
    print("vpc-0123456789abcdef0")
elif command == "describe-security-groups":
    print('{"IpPermissions":[]}' if "--group-ids" in args else "None")
elif command == "describe-instances":
    print('[{"vpc":"vpc-0123456789abcdef0","groups":["sg-0123456789abcdef0"],"state":"running"}]'
          if "--instance-ids" in args else "None")
elif command == "create-security-group":
    print("sg-0123456789abcdef0")
elif command == "describe-images":
    print("ami-0123456789abcdef0")
elif command == "run-instances":
    print("i-0123456789abcdef0")
elif command == "get-connection-status":
    print("An error occurred (AccessDeniedException)", file=sys.stderr)
    sys.exit(254)
elif command != "wait":
    raise SystemExit("Unexpected mutation: " + repr(args))
""",
        )
        result = subprocess.run(
            ["/bin/bash", str(scripts / "deploy_bastion_ec2.sh")],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=12,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No se pudo verificar la clave pública", result.stdout)
        self.assertTrue(any(row["args"][1] == "get-connection-status" for row in self.calls("aws")))
        launch = next(row["args"] for row in self.calls("aws") if row["args"][1] == "run-instances")
        self.assertEqual(launch[launch.index("--key-name") + 1], "vockey")

    def test_existing_launcher_uses_only_the_accredited_bastion_and_preserves_state(self):
        scripts = self.repo / "scripts"
        scripts.mkdir()
        for name in (
            "deploy_bastion_ec2.sh",
            "private_vector_access.sh",
            "private_vector_access.py",
        ):
            shutil.copyfile(ROOT / "scripts" / name, scripts / name)
        (scripts / "corpus_release.sh").write_text(
            "CORPUS_RELEASE_PACKAGE=synthetic\n"
            'corpus_release_published_head() { printf "%s\\n" "$CORPUS_TEST_HEAD"; }\n'
            "corpus_release_check_local() { return 0; }\n"
            "corpus_release_read_openai_key() { exit 97; }\n"
        )
        (self.repo / "data").mkdir()
        (self.repo / "data/seed_users.sql").write_text("SELECT 1;\n")
        home = self.work / "bastion home"
        checkout = home / "playas"
        app = checkout / "rag/infrastructure"
        vector = checkout / "vector-infraestructura"
        app.mkdir(parents=True)
        vector.mkdir()
        tracked_state = {
            app / "terraform.tfstate": b"test app state\n",
            app / "terraform.tfvars": b"test existing profile\n",
            vector / "terraform.tfstate": b"test vector state\n",
        }
        for path, contents in tracked_state.items():
            path.write_bytes(contents)
        self.env.update(
            HOME=str(home),
            DEPLOY_BRANCH="corpus",
            MOCK_DIR=str(self.work),
            KEY_FILE=str(self.work / "does-not-exist.pem"),
        )
        self.executable(self.bin / "flock", "#!/bin/sh\nexit 0\n")
        self.executable(self.bin / "sudo", '#!/bin/sh\nshift 4\nexec "$@"\n')
        self.executable(
            self.bin / "mktemp", '#!/bin/sh\nexec /usr/bin/mktemp "$MOCK_DIR/run.XXXXXXXX"\n'
        )
        self.executable(
            self.bin / "terraform",
            r"""#!/bin/bash
case "$*" in
    '-chdir=rag/infrastructure state list')
        printf '%s\n' aws_ecs_service.app aws_ecs_service.frontend aws_efs_file_system.postgres ;;
    '-chdir=vector-infraestructura state list')
        printf '%s\n' aws_instance.chromadb aws_instance.ollama ;;
    *) exit 97 ;;
esac
""",
        )
        self.executable(
            self.bin / "git",
            r"""#!/bin/bash
case "$*" in
    'rev-parse --show-toplevel') pwd -P ;;
    'status --porcelain --untracked-files=no')
        if [[ "$CASE" == dirty ]]; then printf '%s\n' ' M app.tf'; fi ;;
    'fetch --no-tags https://github.com/jpospinalo/playas.git refs/heads/corpus') ;;
    'rev-parse FETCH_HEAD') echo "$CORPUS_TEST_HEAD" ;;
    "merge-base --is-ancestor HEAD $CORPUS_TEST_HEAD") ;;
    "checkout --detach --no-overwrite-ignore $CORPUS_TEST_HEAD") echo "CHECKOUT $CORPUS_TEST_HEAD" ;;
    *) exit 97 ;;
esac
""",
        )
        for directory, flag in ((app, "--update"), (vector, "--reuse-existing")):
            self.executable(
                directory / "scripts/deploy.sh",
                f'#!/bin/bash\n[[ "$*" == "{flag}" && -z "$(cat)" ]] || exit 97\necho "DEPLOY $*"\n',
            )
        self.executable(
            self.bin / "aws",
            f"#!{sys.executable}\n"
            + """import json, os, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ["CORPUS_CONTRACT_LOG"], "a") as log:
    log.write(json.dumps({"program": "aws", "args": args[:2]}) + "\\n")
case = os.environ["CASE"]
mock = Path(os.environ["MOCK_DIR"])
started = mock / "started"
remote_status = mock / "remote-status"
instance = "i-0123456789abcdef0"
group = "sg-0123456789abcdef0"
vpc = "vpc-0123456789abcdef0"
match args[:2]:
    case ["ecs", "describe-clusters"]: print("ACTIVE")
    case ["ec2", "describe-vpcs"]: print(vpc)
    case ["ec2", "describe-security-groups"]:
        print('{"IpPermissions":[]}' if "--group-ids" in args else group)
    case ["ec2", "describe-instances"]:
        if "--instance-ids" in args:
            state = "stopped" if case == "stopped" and not started.exists() else "running"
            print(json.dumps([{"vpc": vpc, "groups": [group], "state": state}]))
        else:
            print("None" if case == "missing_bastion" else instance)
    case ["ec2", "describe-network-interfaces"]:
        print("[]" if case == "missing_bastion" else json.dumps([{"instance": instance}]))
    case ["ec2", "start-instances"]:
        assert args[args.index("--instance-ids") + 1] == instance
        started.touch()
    case ["ec2", "wait"]: pass
    case ["ssm", "get-connection-status"]: print("connected")
    case ["ssm", "send-command"]:
        assert args[args.index("--instance-ids") + 1] == instance
        parameters = json.loads(args[args.index("--parameters") + 1])
        script = "\\n".join(parameters["commands"])
        assert "OPENAI_API_KEY" not in script
        result = subprocess.run(["/bin/sh", "-c", script], stdin=subprocess.DEVNULL,
                                text=True, capture_output=True, check=False)
        remote_status.write_text(json.dumps({
            "Status": "Success" if result.returncode == 0 else "Failed",
            "StandardOutputContent": result.stdout,
            "StandardErrorContent": result.stderr,
        }))
        print("1" * 36)
    case ["ssm", "get-command-invocation"]: print(remote_status.read_text())
    case _: raise SystemExit("Unexpected AWS call: " + repr(args))
""",
        )
        for case, expected in (
            ("running", "Atlas actualizado"),
            ("stopped", "Atlas actualizado"),
            ("dirty", "cambios versionados"),
            ("missing_state", "Falta el estado de Terraform"),
            ("missing_bastion", "falta su bastion acreditado"),
        ):
            with self.subTest(case=case):
                self.env["CASE"] = case
                self.log.unlink(missing_ok=True)
                missing = vector / "terraform.tfstate"
                if case == "missing_state":
                    missing.unlink()
                result = subprocess.run(
                    ["/bin/bash", str(scripts / "deploy_bastion_ec2.sh")],
                    stdin=subprocess.DEVNULL,
                    env=self.env,
                    text=True,
                    capture_output=True,
                    timeout=15,
                    check=False,
                )
                succeeded = case in ("running", "stopped")
                self.assertEqual(result.returncode == 0, succeeded, result.stderr + result.stdout)
                self.assertIn(expected, result.stdout)
                operations = [row["args"][1] for row in self.calls("aws")]
                self.assertEqual("start-instances" in operations, case == "stopped")
                self.assertEqual("send-command" in operations, case != "missing_bastion")
                self.assertNotIn("run-instances", operations)
                if succeeded:
                    self.assertIn("CHECKOUT " + HEAD, result.stdout)
                    self.assertLess(
                        result.stdout.index("DEPLOY --reuse-existing"),
                        result.stdout.index("DEPLOY --update"),
                    )
                else:
                    self.assertNotIn("DEPLOY ", result.stdout)
                    self.assertNotIn("CHECKOUT ", result.stdout)
                for path, original in tracked_state.items():
                    if path == missing and case == "missing_state":
                        self.assertFalse(path.exists())
                        path.write_bytes(original)
                    self.assertEqual(path.read_bytes(), original)

    def test_reviewed_plan_blocks_destruction_and_postgres_volume_changes(self):
        def task(volume, launch=None, **postgres):
            # Un plan real de reemplazo omite configure_at_launch en "after".
            volume = {"name": "postgres-data", "efs_volume_configuration": volume}
            if launch is not None:
                volume["configure_at_launch"] = launch
            return {
                "volume": [volume],
                "container_definitions": json.dumps(
                    [
                        {
                            "name": "postgres",
                            "image": "postgres:16-alpine",
                            "mountPoints": [
                                {
                                    "sourceVolume": "postgres-data",
                                    "containerPath": "/var/lib/postgresql/data",
                                }
                            ],
                            **postgres,
                        }
                    ]
                ),
            }

        disk = [{"file_system_id": "fs-synthetic"}]
        previous = task(disk, launch=False, volumesFrom=[])
        same = task(disk)
        moved = task([{"file_system_id": "fs-other"}])
        launch = task(disk, launch=True)
        image = task(disk, image="postgres:17-alpine")
        pgdata = task(disk, environment=[{"name": "PGDATA", "value": "/tmp/otra"}])
        replace = ["delete", "create"]
        for address, actions, before, after, mode, permitted in (
            (
                "aws_ecs_task_definition.app",
                ["delete", "create"],
                previous,
                same,
                "update",
                True,
            ),
            ("aws_ecs_task_definition.app", replace, previous, launch, "update", False),
            ("aws_ecs_task_definition.app", replace, previous, image, "update", False),
            ("aws_ecs_task_definition.app", replace, previous, pgdata, "update", False),
            ("aws_ecs_task_definition.app", ["delete", "create"], previous, moved, "update", False),
            ("aws_ecs_task_definition.frontend", ["create", "delete"], {}, {}, "update", True),
            ("aws_ecs_task_definition.frontend", ["delete"], {}, {}, "update", False),
            ("aws_efs_mount_target.postgres", ["update"], {}, {}, "update", False),
            ("aws_efs_file_system.postgres", ["update"], {}, {}, "new", False),
            ("aws_efs_file_system.postgres", ["create"], None, {}, "new", True),
            ("aws_lb.main", ["delete", "create"], {}, {}, "update", False),
            ("aws_instance.chromadb", ["delete", "create"], {}, {}, "new", False),
        ):
            with self.subTest(address=address, actions=actions, mode=mode):
                plan = {
                    "format_version": "1.2",
                    "planned_values": {},
                    "resource_changes": [
                        {
                            "address": address,
                            "type": address.split(".")[0],
                            "change": {
                                "actions": actions,
                                "before": before,
                                "after": after,
                                "after_unknown": {},
                            },
                        }
                    ],
                }
                result = subprocess.run(
                    [sys.executable, str(ROOT / "scripts/review_deploy_plan.py"), mode],
                    input=json.dumps(plan),
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(result.returncode == 0, permitted, result.stderr)
                if not permitted:
                    self.assertIn("Plan bloqueado", result.stderr)

    def test_start_requires_snapshot_from_the_running_task_after_http_ready(self):
        source = (ROOT / "rag/infrastructure/scripts/start.sh").read_text()
        check = next(line for line in source.splitlines() if line.startswith("EXPECTED_RECORDS="))
        self.assertLess(source.index(check), source.index('ensure_instance_running "ChromaDB"'))
        tail = source[source.index("phase_start=${SECONDS}", source.index("# ── 4.")) :]
        manifest = self.repo / "data/chroma-releases" / PACKAGE / "manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"content": {"records": 5449}}))
        stubs = r"""
REPO_DIR="$1"
REGION=us-east-1
CLUSTER=rag-playas-prod
ALB_URL=http://fixture.invalid
HTTP_PHASE_TIMEOUT=15
bold='' reset=''
poll_one_http() { echo "HTTP ready: $2"; }
ok() { echo "$*"; }
fail() { echo "$*" >&2; exit 1; }
sleep() { :; }
aws() {
    task=0123456789abcdef0123456789abcdef
    arn="arn:aws:ecs:us-east-1:123456789012:task/$CLUSTER/$task"
    revision="arn:aws:ecs:us-east-1:123456789012:task-definition/backend:7"
    case "$1 $2" in
        "ecs list-tasks")
            [[ "$*" == *"--desired-status RUNNING"* ]] || return 2
            printf '%s\n' "$arn"
            ;;
        "ecs describe-services") printf '%s\n' "$revision" ;;
        "ecs describe-tasks")
            [[ "$*" == *"$arn"* ]] || return 2
            printf '%s\n' "$revision"
            ;;
        "logs filter-log-events")
            [[ "$*" == *"backend/backend/$task"* ]] || return 2
            printf '%s\n' "$CORPUS_TEST_SNAPSHOT_LOGS"
            ;;
        *) return 99 ;;
    esac
}
"""
        cases = (
            ('["legal_resolution_snapshot_verified records=5449"]', True),
            ('["legal_resolution_snapshot_verified records=5890"]', False),
            ('["legal_resolution_snapshot_not_verified"]', False),
        )
        for logs, succeeds in cases:
            with self.subTest(logs=logs):
                self.env["CORPUS_TEST_SNAPSHOT_LOGS"] = logs
                result = self.bash(stubs + check.rstrip(" \\") + "\n" + tail, self.repo)
                self.assertIn("HTTP ready: http://fixture.invalid/api/ready", result.stdout)
                self.assertEqual(result.returncode == 0, succeeds, result.stderr)
                self.assertEqual(
                    "Procedencia verificada para 5449 registros" in result.stdout, succeeds
                )
                if not succeeds:
                    self.assertIn("no acreditó la procedencia", result.stderr)

    def test_aws_entrypoints_validate_private_context_before_contact_or_mutation(self):
        vector = (ROOT / "vector-infraestructura/scripts/deploy.sh").read_text()
        preflight = vector.index('private_vector_profile "${REPO_DIR}" "${REGION}"')
        self.assertLess(preflight, vector.index('terraform -chdir="${VECTOR_INFRA_DIR}" init'))
        restricted = vector.index(
            'private_vector_profile "${REPO_DIR}" "${REGION}" --require-vectors'
        )
        self.assertLess(restricted, vector.index("curl -sf --max-time 5"))
        self.assertLess(restricted, vector.index('corpus_release_restore "${REPO_DIR}"'))
        for name in ("chromadb_private_ip", "ollama_private_ip", "backend_vector_client_sg_id"):
            self.assertIn("output -raw " + name, vector)
        for public in ("output -raw chromadb_public_ip", "output -raw ollama_public_ip"):
            self.assertNotIn(public, vector)

        ecs = (ROOT / "rag/infrastructure/scripts/deploy.sh").read_text()
        checked = ecs.index('private_vector_profile "${REPO_DIR}" "${REGION}" --require-vectors')
        self.assertLess(checked, ecs.index('corpus_release_wait_ollama "${REPO_DIR}"'))
        self.assertLess(checked, ecs.index('corpus_release_restore "${REPO_DIR}"'))
        for flag in ("--chroma-host", "--ollama-base-url", "--client-group"):
            self.assertIn(
                flag, ecs[checked : ecs.index('corpus_release_wait_ollama "${REPO_DIR}"')]
            )

        start = (ROOT / "rag/infrastructure/scripts/start.sh").read_text()
        checked = start.index('private_vector_profile "${REPO_DIR}" "${REGION}" --require-vectors')
        self.assertLess(checked, start.index('ensure_instance_running "ChromaDB"'))
        self.assertNotIn("PublicIpAddress", start)
        self.assertIn("PrivateIpAddress", start)
        self.assertIn("deadline=$(( SECONDS + HTTP_PHASE_TIMEOUT ))", start)
        self.assertIn('poll_one_http "Ollama"', start)

    def test_failed_context_stops_real_preflight_segments_before_cloud_or_http(self):
        infra = self.repo / "rag/infrastructure"
        infra.mkdir(parents=True)
        (self.repo / "data").mkdir()
        (self.repo / "data/seed_users.sql").write_text("SELECT 'synthetic seed';\n")
        scripts = self.repo / "scripts"
        scripts.mkdir()
        shutil.copyfile(ROOT / "scripts/ecs_secret_refs.py", scripts / "ecs_secret_refs.py")
        (infra / "terraform.tfvars").write_text(
            ECS_REFERENCE_FIXTURE + 'chroma_host = "172.31.1.10"\n'
            'ollama_base_url = "http://172.31.1.11:11434"\n'
            'backend_vector_client_sg_id = "sg-0123456789abcdef0"\n'
        )
        vector = (ROOT / "vector-infraestructura/scripts/deploy.sh").read_text()
        vector = vector[vector.index('corpus_release_check_local "${REPO_DIR}"') :]
        vector = vector.split("# ── 1. Terraform init + apply", 1)[0]
        ecs = (ROOT / "rag/infrastructure/scripts/deploy.sh").read_text()
        ecs = ecs[ecs.index('corpus_release_check_local "${REPO_DIR}"') :]
        ecs = ecs.split('corpus_release_wait_ollama "${REPO_DIR}"', 1)[0]
        start = (ROOT / "rag/infrastructure/scripts/start.sh").read_text()
        start = start[start.index("show_identity_and_guard || fail") :]
        start = start.split('log "Descubriendo recursos', 1)[0]
        prefix = r"""
source "$1"
REPO_DIR="$2"
INFRA_DIR="${REPO_DIR}/rag/infrastructure"
VECTOR_INFRA_DIR="${REPO_DIR}/vector-infraestructura"
ECS_TFVARS="${INFRA_DIR}/terraform.tfvars"
REGION=us-east-1
TF_VAR_bastion_security_group_id=sg-0123456789abcdef0
corpus_release_check_local() { return 0; }
show_identity_and_guard() { return 0; }
log() { :; }
fail() { printf '%s\n' "$*" >&2; exit 1; }
private_vector_profile() { printf '%s\n' 'context rejected' >&2; return 42; }
"""
        # Execute the selected product preflight, not a rewritten imitation.
        # All subsequent real cloud programs remain denied on PATH.
        for name, segment, expected in (
            ("vector", vector, 42),
            ("ecs", ecs, 42),
            ("start", start, 1),
        ):
            with self.subTest(entrypoint=name):
                result = self.bash(
                    prefix + segment + "\naws should-not-run\ncurl should-not-run\n",
                    ROOT / "scripts/private_vector_access.sh",
                    self.repo,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertIn("context rejected", result.stderr)
                self.assertFalse(self.forbidden.exists())

    def test_managed_ecs_build_rejects_manual_image_pins_before_contacts(self):
        source = (ROOT / "rag/infrastructure/scripts/deploy.sh").read_text()
        segment = source[source.index('BACKEND_PIN="$(') :]
        segment = segment.split('[[ "${TF_REGION}"', 1)[0]
        digest = "sha256:" + "a" * 64
        profile = self.work / "backend-pin.tfvars"
        cases = (
            ("unset", "", {}, True),
            ("file_pin", f'backend_image_digest = "{digest}"\n', {}, False),
            ("file_null", "backend_image_digest = null\n", {}, False),
            ("environment_pin", "", {"TF_VAR_backend_image_digest": digest}, False),
            ("environment_empty", "", {"TF_VAR_backend_image_digest": ""}, False),
            ("environment_null", "", {"TF_VAR_backend_image_digest": "null"}, False),
            ("frontend_file_pin", f'frontend_image_digest = "{digest}"\n', {}, False),
            ("frontend_environment_pin", "", {"TF_VAR_frontend_image_digest": digest}, False),
        )
        for name, text, env, expected in cases:
            with self.subTest(case=name):
                profile.write_text(text)
                self.env.update(env)
                try:
                    result = self.bash(
                        'TFVARS="$1"\n' + segment + '\nprintf "%s\\n" AFTER_PIN\n',
                        profile,
                    )
                finally:
                    for key in env:
                        self.env.pop(key, None)
                self.assertEqual(result.returncode == 0, expected, result.stderr)
                self.assertEqual("AFTER_PIN" in result.stdout, expected)
                self.assertFalse(self.forbidden.exists())
                self.assertEqual(self.calls(), [])

    def test_ecs_deploy_reviews_saved_plans_verifies_web_and_handles_seed(self):
        source = (ROOT / "rag/infrastructure/scripts/deploy.sh").read_text()
        segment = source[source.index("# ── 2. Infraestructura necesaria") :]
        script_dir = self.work / "scripts"
        self.executable(
            script_dir / "push_images.sh",
            r"""#!/bin/bash
[[ "$1" =~ ^deploy-[0-9a-f]{32}$ ]] || exit 97
printf 'PUSH %s\n' "$1" >> "$CORPUS_CONTRACT_LOG"
[[ "$CASE" != *frontend_failed ]] || exit 21
printf '%s\n' "$FRONTEND_DIGEST" > "$ECS_IMAGE_RECEIPT_DIR/frontend-image-digest.txt"
[[ "$CASE" != *backend_failed ]] || exit 22
printf '%s\n' "$BACKEND_DIGEST" > "$ECS_IMAGE_RECEIPT_DIR/backend-image-digest.txt"
""",
        )
        manifest = self.repo / "data/chroma-releases" / PACKAGE / "manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text("{}")
        # A function named timeout supplies the simulated pseudoterminal's AWS response.
        mocks = r"""
INFRA_DIR="$1"
SCRIPT_DIR="$2"
RECEIPT_DIR="$3"
source "$4"
REGION=us-east-1
NAME_PREFIX=rag-playas-prod
CORPUS_RELEASE_COLLECTION=rag_playas_gold_a_aaaaaaaaaaaa
CORPUS_RELEASE_MODEL=current-embedding
CHROMA_HOST_VAL=127.0.0.1
CHROMA_PORT_VAL=8000
OLLAMA_URL_VAL=http://127.0.0.1:11434
CLIENT_GROUP=sg-synthetic
REPO_DIR="$1"
corpus_release_python() { printf '%s\n' "$PYTHON_TEST_PATH"; }
corpus_release_expected_records() { echo 5449; }
corpus_release_verify_snapshot() {
  [[ "$*" == 'us-east-1 rag-playas-prod arn:aws:ecs:us-east-1:111111111111:task/rag-playas-prod/0123456789abcdef0123456789abcdef 5449' ]]
  printf '%s\n' VERIFY_SNAPSHOT >> "$CORPUS_CONTRACT_LOG"
}
log() { :; }
ok() { printf '%s\n' "$*"; }
warn() { printf '%s\n' "$*" >&2; }
bold="" reset=""
private_vector_profile() { :; }
sleep() { SECONDS=$((SECONDS + 150)); }
terraform() {
  case "$2:$3" in
    output:-json)
      if [[ "$MODE" == new ]]; then echo '{}'
      else echo '{"alb_url":{"value":"http://fixture.invalid"},"ecr_backend_url":{"value":"backend"},"ecr_frontend_url":{"value":"frontend"}}'
      fi ;;
    output:-raw)
      case "$4" in
        ecs_cluster_name) echo "$NAME_PREFIX" ;;
        alb_url) echo http://fixture.invalid ;;
        *) return 97 ;;
      esac ;;
    plan:-input=false)
      local path="${4#-out=}"
      [[ "$path" == "$RECEIPT_DIR/"*.tfplan ]] || return 97
      case "${path##*/}" in
        bootstrap.tfplan)
          [[ "$*" == *'-target=aws_ecr_repository.backend -target=aws_ecr_repository.frontend -target=aws_lb.main' ]] ;;
        release.tfplan)
          [[ "$*" == *"backend_image_digest=$BACKEND_DIGEST"* ]]
          [[ "$*" == *"frontend_image_digest=$FRONTEND_DIGEST"* ]] ;;
        rollback.tfplan)
          [[ "$*" == *"backend_image_digest=$OLD_BACKEND"* ]]
          [[ "$*" == *"frontend_image_digest=$OLD_FRONTEND"* ]]
          [[ "$*" == *"chroma_collection=$OLD_COLLECTION_FIXTURE"* ]]
          [[ "$*" == *"ollama_embedding_model=old-embedding"* ]] ;;
        *) return 97 ;;
      esac
      printf '%s\n' "$4" > "$path"
      printf 'PLAN %s\n' "${path##*/}" >> "$CORPUS_CONTRACT_LOG" ;;
    show:-json)
      [[ "$(<"$4")" == "-out=$4" ]] || return 97
      printf 'SHOW %s\n' "${4##*/}" >> "$CORPUS_CONTRACT_LOG"
      if [[ "$CASE" == disk_replaced || ( "$CASE" == rollback_blocked && "$4" == */rollback.tfplan ) ]]; then
        echo '{"format_version":"1.2","planned_values":{},"resource_changes":[{"address":"aws_efs_file_system.postgres","type":"aws_efs_file_system","change":{"actions":["delete","create"]}}]}'
      else
        echo '{"format_version":"1.2","planned_values":{},"resource_changes":[]}'
      fi
      touch "$4.reviewed" ;;
    apply:-input=false)
      [[ "$#" == 4 && -f "$4.reviewed" && "$(<"$4")" == "-out=$4" ]] || return 97
      printf 'APPLY %s\n' "${4##*/}" >> "$CORPUS_CONTRACT_LOG" ;;
    *) return 97 ;;
  esac
}
aws() {
  case "$*" in
    *'--query length(services['*) echo 2 ;;
    'ecs describe-services '*-app*)
      echo "arn:aws:ecs:us-east-1:111111111111:task-definition/$NAME_PREFIX-app:38" ;;
    'ecs describe-services '*-frontend*)
      echo "arn:aws:ecs:us-east-1:111111111111:task-definition/$NAME_PREFIX-frontend:19" ;;
    'ecs describe-task-definition '*CHROMA_COLLECTION*) echo "$OLD_COLLECTION_FIXTURE" ;;
    'ecs describe-task-definition '*OLLAMA_EMBEDDING_MODEL*) echo old-embedding ;;
    'ecs describe-task-definition '*'.image | [0]'*)
      local backend="$OLD_BACKEND" frontend="$OLD_FRONTEND"
      if [[ "$CASE" != web_wrong_image ]] &&
         grep -Fq 'APPLY release.tfplan' "$CORPUS_CONTRACT_LOG" &&
         ! grep -Fq 'APPLY rollback.tfplan' "$CORPUS_CONTRACT_LOG"; then
        backend="$BACKEND_DIGEST"
        frontend="$FRONTEND_DIGEST"
      fi
      if [[ "$*" == *frontend* ]]; then echo "fixture.invalid/frontend@$frontend"
      else echo "fixture.invalid/backend@$backend"; fi ;;
    'ecs list-tasks '*)
      echo arn:aws:ecs:us-east-1:111111111111:task/rag-playas-prod/0123456789abcdef0123456789abcdef ;;
    *) return 97 ;;
  esac
}
curl() {
  local url="${!#}"
  printf 'HTTP %s\n' "$url" >> "$CORPUS_CONTRACT_LOG"
  if [[ "$CASE" == web_timeout || "$CASE" == rollback_blocked ]] &&
     ! grep -Fq 'APPLY rollback.tfplan' "$CORPUS_CONTRACT_LOG"; then
    echo 503
    return 22
  fi
  echo 200
}
timeout() {
  [[ "${*:3}" == 'script -q -e -c '* ]] || return 97
  [[ "$7" == *'ecs execute-command'* && "$7" == *'rag.api.seed_users'* ]] || return 97
  [[ $(cat) == "" ]] || return 97
  printf '%s\n' SEED >> "$CORPUS_CONTRACT_LOG"
  if [[ "$CASE" == *exec_disconnected ]]; then
    echo 'An error occurred (TargetNotConnectedException)'
    return 254
  fi
  printf 'ATLAS_TEST_USERS_READY\r\n'
}
"""
        for case, expected_status in (
            ("new", 0),
            ("update", 0),
            ("new_frontend_failed", 21),
            ("backend_failed", 22),
            ("invalid_frontend", 1),
            ("disk_replaced", 1),
            ("web_timeout", 1),
            ("web_wrong_image", 1),
            ("rollback_blocked", 1),
            ("new_exec_disconnected", 1),
            ("update_exec_disconnected", 0),
        ):
            with self.subTest(case=case):
                receipt_dir = self.work / case
                receipt_dir.mkdir()
                self.log.unlink(missing_ok=True)
                self.env.update(
                    PYTHON_TEST_PATH=sys.executable,
                    CASE=case,
                    MODE="new" if case.startswith("new") else "update",
                    OLD_BACKEND="sha256:" + "a" * 64,
                    OLD_FRONTEND="sha256:" + "b" * 64,
                    OLD_COLLECTION_FIXTURE=COLLECTION,
                    FRONTEND_DIGEST="invalid"
                    if case == "invalid_frontend"
                    else "sha256:" + "c" * 64,
                    BACKEND_DIGEST="sha256:" + "d" * 64,
                )
                result = self.bash(
                    mocks + segment,
                    self.repo,
                    script_dir,
                    receipt_dir,
                    ROOT / "scripts/terraform_deploy_plan.sh",
                )
                self.assertEqual(result.returncode, expected_status, result.stdout + result.stderr)
                events = self.log.read_text().splitlines()
                applied = [line.split()[1] for line in events if line.startswith("APPLY ")]
                expected_applied = ["bootstrap.tfplan"] if case.startswith("new") else []
                if case not in (
                    "new_frontend_failed",
                    "backend_failed",
                    "invalid_frontend",
                    "disk_replaced",
                ):
                    expected_applied.append("release.tfplan")
                if case in ("web_timeout", "web_wrong_image"):
                    expected_applied.append("rollback.tfplan")
                    self.assertIn("Vuelta verificada", result.stdout)
                self.assertEqual(applied, expected_applied)
                for name in applied:
                    index = events.index(f"APPLY {name}")
                    self.assertEqual(events[index - 2 : index], [f"PLAN {name}", f"SHOW {name}"])
                if case == "disk_replaced":
                    self.assertIn("aws_efs_file_system.postgres", result.stderr)
                if case == "rollback_blocked":
                    self.assertIn("No se pudo verificar la vuelta", result.stderr)
                if case.endswith("exec_disconnected"):
                    self.assertEqual(events.count("SEED"), 2)
                    self.assertIn("No se confirmó la carga", result.stderr)
                    self.assertEqual(
                        "Actualización disponible" in result.stderr, case.startswith("update")
                    )
                if expected_status == 0:
                    self.assertLess(
                        events.index("HTTP http://fixture.invalid/"),
                        events.index("VERIFY_SNAPSHOT"),
                    )
                    self.assertLess(events.index("VERIFY_SNAPSHOT"), events.index("SEED"))
                if case in ("disk_replaced", "web_timeout", "web_wrong_image", "rollback_blocked"):
                    self.assertNotIn("SEED", events)

    def test_ecs_snapshot_check_requires_a_matching_task_and_count(self):
        mock_aws = r"""
revision=arn:aws:ecs:us-east-1:111111111111:task-definition/fixture-app:42
task=arn:aws:ecs:us-east-1:111111111111:task/fixture/0123456789abcdef0123456789abcdef
sleep() { :; }
aws() {
  case "$*" in
    "ecs describe-services --cluster fixture --services fixture-app "*) echo "$revision" ;;
    "ecs describe-tasks --cluster fixture --tasks $task "*)
      if [[ "$CASE" == wrong_revision ]]; then echo "${revision%:*}:41"
      else echo "$revision"; fi ;;
    'logs filter-log-events --log-group-name /ecs/fixture-app --log-stream-names backend/backend/0123456789abcdef0123456789abcdef '*)
      printf '%s\n' "$LOG_EVENTS" ;;
    *) return 97 ;;
  esac
}
corpus_release_verify_snapshot us-east-1 fixture "$task" 5890
"""
        for case, events, valid in (
            ("ok", ["2026-12-21 legal_resolution_snapshot_verified records=5890"], True),
            ("missing", ["legal_resolution_snapshot_missing"], False),
            ("wrong_count", ["legal_resolution_snapshot_verified records=5862"], False),
            ("wrong_revision", ["legal_resolution_snapshot_verified records=5890"], False),
        ):
            with self.subTest(case=case):
                self.env.update(CASE=case, LOG_EVENTS=json.dumps(events))
                result = self.bash(f'source "{ROOT / "scripts/corpus_release.sh"}"\n' + mock_aws)
                self.assertEqual(result.returncode == 0, valid, result.stderr)

    def test_vector_rejects_stale_or_missing_outputs_before_restoring(self):
        source = (ROOT / "vector-infraestructura/scripts/deploy.sh").read_text()
        start = source.index('private_vector_profile "${REPO_DIR}" "${REGION}" --require-vectors')
        segment = source[start:].split("# ── 3. Helper:", 1)[0]
        mocks = r"""
REPO_DIR="$1"
REGION=us-east-1
VECTOR_INFRA_DIR="${REPO_DIR}/vector-infraestructura"
private_vector_profile() {
  VECTOR_CHROMA_PRIVATE_IP=172.31.1.10
  VECTOR_OLLAMA_PRIVATE_IP=172.31.1.11
  VECTOR_CLIENT_SG_ID=sg-0123456789abcdef0
  VECTOR_VPC_ID=vpc-0123456789abcdef0
}
log() { :; }
ok() { :; }
terraform() {
  case "$*" in
    *'output -raw chromadb_private_ip')
      [[ "$CASE" != missing ]] || return 43
      if [[ "$CASE" == public ]]; then printf '%s\n' 198.51.100.10
      else printf '%s\n' 172.31.1.10; fi ;;
    *'output -raw ollama_private_ip') printf '%s\n' 172.31.1.11 ;;
    *'output -raw backend_vector_client_sg_id') printf '%s\n' sg-0123456789abcdef0 ;;
    *'output -raw vpc_id')
      if [[ "$CASE" == vpc ]]; then printf '%s\n' vpc-11111111111111111
      else printf '%s\n' vpc-0123456789abcdef0; fi ;;
    *) return 97 ;;
  esac
}
corpus_release_restore() { printf '%s\n' RESTORE_REACHED; }
"""
        for case, success in (
            ("matching", True),
            ("public", False),
            ("vpc", False),
            ("missing", False),
        ):
            with self.subTest(case=case):
                self.env["CASE"] = case
                result = self.bash(mocks + segment + "\ncorpus_release_restore\n", self.repo)
                self.assertEqual(result.returncode == 0, success, result.stderr)
                self.assertEqual("RESTORE_REACHED" in result.stdout, success)
                self.assertFalse(self.forbidden.exists())

    def test_backend_access_group_is_not_attached_to_frontend(self):
        ecs = (ROOT / "rag/infrastructure/ecs.tf").read_text()
        app = re.search(r'resource "aws_ecs_service" "app"\s*\{(.*?)(?=\nresource |\Z)', ecs, re.S)
        frontend = re.search(
            r'resource "aws_ecs_service" "frontend"\s*\{(.*?)(?=\nresource |\Z)', ecs, re.S
        )
        self.assertIsNotNone(app)
        self.assertIsNotNone(frontend)
        app_network = re.search(r"network_configuration\s*\{([^}]+)\}", app.group(1))
        frontend_network = re.search(r"network_configuration\s*\{([^}]+)\}", frontend.group(1))
        self.assertIsNotNone(app_network)
        self.assertIsNotNone(frontend_network)
        self.assertIn("aws_security_group.app.id", app_network.group(1))
        self.assertIn("backend_vector_client", app_network.group(1))
        self.assertNotIn("backend_vector_client", frontend_network.group(1))
        self.assertRegex(app.group(1), r"deployment_minimum_healthy_percent\s*=\s*0")
        self.assertRegex(app.group(1), r"deployment_maximum_percent\s*=\s*100")

    def test_vector_ingress_limits_console_access_to_ssh(self):
        infrastructure = ROOT / "vector-infraestructura"
        bastion = "data.aws_security_group.bastion.id"
        backend = "aws_security_group.backend_vector_client.id"
        regional_prefix = "data.aws_ec2_managed_prefix_list.instance_connect.id"
        for filename, port in (("chromadb.tf", 8000), ("ollama.tf", 11434)):
            with self.subTest(filename=filename):
                source = (infrastructure / filename).read_text()
                ingress = re.findall(r"\bingress\s*\{([^}]+)\}", source)
                origins = []
                for block in ingress:
                    self.assertNotIn("cidr_blocks", block)
                    self.assertNotIn("ipv6_cidr_blocks", block)
                    self.assertNotRegex(block, r"\bself\s*=\s*true")
                    self.assertRegex(block, r'protocol\s*=\s*"tcp"')
                    from_port = int(re.search(r"from_port\s*=\s*([0-9]+)", block).group(1))
                    to_port = int(re.search(r"to_port\s*=\s*([0-9]+)", block).group(1))
                    self.assertEqual(from_port, to_port)
                    description = re.search(r'description\s*=\s*"([^"]*)"', block)
                    ssh_description = (
                        description.group(1) if from_port == 22 and description else ""
                    )
                    sources = re.findall(
                        r"(security_groups|prefix_list_ids)\s*=\s*\[([^\]]+)\]", block
                    )
                    self.assertTrue(sources)
                    for field, values in sources:
                        for origin in values.split(","):
                            origins.append((from_port, field, origin.strip(), ssh_description))

                console_description = "" if filename == "ollama.tf" else "SSH"
                self.assertCountEqual(
                    origins,
                    [
                        (22, "security_groups", bastion, "SSH"),
                        (22, "prefix_list_ids", regional_prefix, console_description),
                        (port, "security_groups", bastion, ""),
                        (port, "security_groups", backend, ""),
                    ],
                )

        access = (infrastructure / "access.tf").read_text()
        self.assertIn('data "aws_ec2_managed_prefix_list" "instance_connect"', access)
        self.assertIn(
            'name = "com.amazonaws.${data.aws_region.current.name}.ec2-instance-connect"',
            access,
        )
        self.assertRegex(access, r"ingress\s*=\s*\[\]")
        self.assertRegex(access, r"egress\s*=\s*\[\]")
        self.assertNotIn('data "aws_security_group" "app"', access)

    def test_local_development_defaults_remain_independent_of_aws_guards(self):
        env = (ROOT / "rag/.env.example").read_text()
        self.assertIn("CHROMA_HOST=localhost", env)
        self.assertIn("OLLAMA_BASE_URL=http://localhost:11434", env)
        config = (ROOT / "rag/backend/rag/config.py").read_text()
        self.assertNotIn("private_vector_access", config)
        self.assertNotIn("VECTOR_BASTION", config)

    def test_ecs_documentary_resolution_is_required_and_uses_the_versioned_manifest(self):
        infra = ROOT / "rag/infrastructure"
        variables = (infra / "variables.tf").read_text()
        opt_in = re.search(r'variable "legal_resolution_enabled"\s*\{([^}]+)\}', variables)
        self.assertIsNotNone(opt_in)
        self.assertRegex(opt_in.group(1), r"type\s*=\s*bool")
        self.assertRegex(opt_in.group(1), r"default\s*=\s*true")

        ecs = (infra / "ecs.tf").read_text()
        environment = re.search(
            r"legal_resolution_environment = var\.legal_resolution_enabled \? \[(.*?)\] : \[\]",
            ecs,
            re.S,
        )
        self.assertIsNotNone(environment)
        names = re.findall(r'name\s*=\s*"(LEGAL_RESOLUTION_[^"]+)"', environment.group(1))
        self.assertEqual(
            names, ["LEGAL_RESOLUTION_PROVENANCE_PATH", "LEGAL_RESOLUTION_PROVENANCE_SHA256"]
        )
        self.assertIn("/app/rag/PROCEDENCIA_GOLD_A.json", environment.group(1))
        self.assertIn('trimprefix(var.chroma_collection, "rag_playas_gold_a_")', ecs)
        self.assertIn(
            "data/chroma-releases/gold-a-${local.corpus_release_suffix}/manifest.json", ecs
        )
        self.assertIn(
            'name = "RAG_VIGENCIA_FECHA_CORTE", value = local.corpus_release.vigencia_fecha_corte',
            ecs,
        )
        self.assertIn(
            "var.legal_resolution_enabled && var.chroma_collection == local.corpus_release.collection",
            ecs,
        )
        self.assertIn("local.corpus_release", environment.group(1))
        self.assertIn('.files["PROCEDENCIA_GOLD_A.json"].sha256', environment.group(1))
        self.assertEqual(ecs.count("], local.legal_resolution_environment)"), 1)

    def test_templates_and_user_data_preserve_the_pinned_profile(self):
        env = (ROOT / "rag/.env.example").read_text()
        self.assertIn("CHROMA_COLLECTION=" + COLLECTION, env)
        self.assertIn("OLLAMA_EMBEDDING_MODEL=" + MODEL, env)
        variables = (ROOT / "rag/infrastructure/variables.tf").read_text()
        block = re.search(r'variable "chroma_collection"\s*\{(.*?)\n\}', variables, re.S)
        self.assertIsNotNone(block)
        self.assertRegex(block.group(1), 'default\\s*=\\s*"' + COLLECTION + '"')
        chroma = (ROOT / "vector-infraestructura/scripts/ec2_chroma_db.sh").read_text()
        self.assertIn("-v /opt/chroma-data:/data", chroma)
        self.assertIn(
            "sha256:111a6bd768be19721f5b4e88567d0e1d1f5c2ab5161129e711c0a431e667b128", chroma
        )
        self.assertLess(chroma.index("docker image inspect"), chroma.index("docker run"))
        ollama = (ROOT / "vector-infraestructura/scripts/ec2_ollama_embeddings.sh").read_text()
        self.assertIn("OLLAMA_NUM_PARALLEL=1", ollama)
        self.assertIn("OLLAMA_CONTEXT_LENGTH=2048", ollama)
        self.assertNotIn("OLLAMA_NUM_PARALLEL=4", ollama)
        self.assertNotIn(
            "ollama/ollama:0.40.13", ollama
        )  # Announced runtime version is not a verified registry tag.

    def test_existing_vector_ami_pins_are_per_instance_and_new_deploys_keep_latest(self):
        vector = ROOT / "vector-infraestructura"
        variables = (vector / "variables.tf").read_text()
        docs = (vector / "README.md").read_text()
        for filename, name in (("chromadb.tf", "chromadb_ami_id"), ("ollama.tf", "ollama_ami_id")):
            with self.subTest(resource=filename):
                variable = re.search(r'variable "' + name + r'"\s*\{(.*?)\n\}', variables, re.S)
                self.assertIsNotNone(variable)
                self.assertRegex(variable.group(1), r"type\s*=\s*string")
                self.assertRegex(variable.group(1), r"default\s*=\s*null")
                source = (vector / filename).read_text()
                ami = re.search(r"^\s*ami\s*=\s*(.+)$", source, re.M)
                self.assertIsNotNone(ami)
                self.assertEqual(
                    ami.group(1).strip(),
                    f"var.{name} == null ? data.aws_ami.ubuntu_24.id : var.{name}",
                )
                self.assertNotIn("ignore_changes", source)
                self.assertIn(f"`{name}`", docs)
        self.assertIn("ignore_changes", docs)
        self.assertIn("editar el estado", docs)

    def test_historical_manifest_remains_archived(self):
        historical = ROOT / "data/chroma-releases/gold-a-769a847f096b/manifest.json"
        self.assertEqual(
            hashlib.sha256(historical.read_bytes()).hexdigest(),
            "7d319bc64ba2702d1bd11dd7bb10ae4525b5e3bd392b58d09a860af73e9f3a9c",
        )
        self.assertTrue((ROOT / "data/chroma-releases" / PACKAGE / "manifest.json").is_file())


if __name__ == "__main__":
    unittest.main()
