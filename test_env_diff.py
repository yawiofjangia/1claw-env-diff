#!/usr/bin/env python3
"""Offline self-test for 1claw-env-diff. Mocks the API layer — no network."""

import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import env_diff


class FakeOneClaw:
    """Stand-in for env_diff.OneClaw that never touches the network."""

    def __init__(self, api_key, vaults=None, secrets_by_vault=None):
        self._api_key = api_key
        self._vaults = vaults or [
            {"id": "vault-1", "name": "default", "description": "test"},
        ]
        self._secrets = secrets_by_vault or {
            "vault-1": [
                {"path": "examples/hello", "type": "generic", "version": 1},
                {"path": "db/password", "type": "generic", "version": 2},
                {"path": "api-keys/openai", "type": "generic", "version": 1},
            ],
        }

    def find_vault(self, name_or_id):
        for vault in self._vaults:
            if vault["id"] == name_or_id or vault.get("name") == name_or_id:
                return vault
        raise env_diff.OneClawError(f"vault not found: {name_or_id}")

    def list_secrets(self, vault_id):
        if vault_id not in self._secrets:
            raise env_diff.OneClawError(f"no secrets for vault {vault_id}")
        return list(self._secrets[vault_id])


class ParseEnvKeysTests(unittest.TestCase):
    def test_basic_and_comments(self):
        text = """
# comment
DATABASE_URL=postgres://user:secret@host/db
EMPTY=
export API_KEYS_OPENAI="sk-not-real"
STRIPE_SECRET_KEY='whsec_x'
not a key line
=novalue
"""
        keys = env_diff.parse_env_keys(text)
        self.assertEqual(
            keys,
            {"DATABASE_URL", "EMPTY", "API_KEYS_OPENAI", "STRIPE_SECRET_KEY"},
        )

    def test_values_are_not_returned(self):
        # parse_env_keys must return names only — never values.
        keys = env_diff.parse_env_keys("PASSWORD=super-secret-value\n")
        self.assertEqual(keys, {"PASSWORD"})
        self.assertNotIn("super-secret-value", keys)


class EnvNameTests(unittest.TestCase):
    def test_mapping_matches_env_run(self):
        self.assertEqual(env_diff.env_name("examples/hello"), "EXAMPLES_HELLO")
        self.assertEqual(env_diff.env_name("api-keys/openai"), "API_KEYS_OPENAI")
        self.assertEqual(env_diff.env_name("db/password"), "DB_PASSWORD")
        self.assertEqual(env_diff.env_name("db/password", "APP_"), "APP_DB_PASSWORD")


class DiffKeysTests(unittest.TestCase):
    def test_three_buckets(self):
        report = env_diff.diff_keys(
            {"A", "B", "C"},
            {"B", "C", "D"},
        )
        self.assertEqual(report["matched"], ["B", "C"])
        self.assertEqual(report["missing_from_vault"], ["A"])
        self.assertEqual(report["only_in_vault"], ["D"])


class MainIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.env_path = os.path.join(self._tmpdir.name, ".env.example")
        with open(self.env_path, "w", encoding="utf-8") as f:
            # Deliberately write a fake secret-looking value; the tool must
            # never echo it back in stdout/stderr.
            f.write("EXAMPLES_HELLO=should-never-appear\n")
            f.write("DB_PASSWORD=also-secret\n")
            f.write("STRIPE_SECRET_KEY=missing-from-vault\n")

    def _run(self, argv, fake=None, api_key="1ck_test_not_real"):
        fake = fake or FakeOneClaw(api_key)
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, {"ONECLAW_API_KEY": api_key}, clear=False), \
             mock.patch.object(env_diff, "OneClaw", side_effect=lambda _k: fake), \
             mock.patch("sys.stdout", stdout), \
             mock.patch("sys.stderr", stderr):
            code = env_diff.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_reports_diff_and_exits_nonzero_when_missing(self):
        code, out, err = self._run(
            ["--env-file", self.env_path, "--vault", "default"])
        self.assertEqual(code, 1)
        self.assertIn("Matched (in both) (2):", out)
        self.assertIn("EXAMPLES_HELLO", out)
        self.assertIn("DB_PASSWORD", out)
        self.assertIn("Missing from vault (in .env only) (1):", out)
        self.assertIn("STRIPE_SECRET_KEY", out)
        self.assertIn("Only in vault (not in .env) (1):", out)
        self.assertIn("API_KEYS_OPENAI", out)
        # Never leak the placeholder values or the fake API key.
        self.assertNotIn("should-never-appear", out)
        self.assertNotIn("also-secret", out)
        self.assertNotIn("missing-from-vault", out)
        self.assertNotIn("1ck_test_not_real", out)
        self.assertNotIn("1ck_test_not_real", err)

    def test_json_and_success_when_all_present(self):
        with open(self.env_path, "w", encoding="utf-8") as f:
            f.write("EXAMPLES_HELLO=\nDB_PASSWORD=\nAPI_KEYS_OPENAI=\n")
        code, out, _err = self._run(
            ["--env-file", self.env_path, "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["missing_from_vault"], [])
        self.assertEqual(
            set(data["matched"]),
            {"EXAMPLES_HELLO", "DB_PASSWORD", "API_KEYS_OPENAI"},
        )
        self.assertEqual(data["only_in_vault"], [])

    def test_missing_api_key(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        env = {k: v for k, v in os.environ.items() if k != "ONECLAW_API_KEY"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch("sys.stdout", stdout), \
             mock.patch("sys.stderr", stderr):
            code = env_diff.main(["--env-file", self.env_path])
        self.assertEqual(code, 2)
        self.assertIn("ONECLAW_API_KEY", stderr.getvalue())

    def test_missing_env_file(self):
        code, _out, err = self._run(
            ["--env-file", os.path.join(self._tmpdir.name, "nope.env")])
        self.assertEqual(code, 2)
        self.assertIn("env file not found", err)

    def test_prefix(self):
        fake = FakeOneClaw("1ck_x", secrets_by_vault={
            "vault-1": [{"path": "db/password"}],
        })
        with open(self.env_path, "w", encoding="utf-8") as f:
            f.write("APP_DB_PASSWORD=\n")
        code, out, _err = self._run(
            ["--env-file", self.env_path, "--prefix", "APP_"], fake=fake)
        self.assertEqual(code, 0)
        self.assertIn("APP_DB_PASSWORD", out)
        self.assertIn("Matched (in both) (1):", out)


if __name__ == "__main__":
    # Make sure importing env_diff works when run as a script from this dir.
    sys.exit(0 if unittest.main(verbosity=2, exit=False).result.wasSuccessful() else 1)
