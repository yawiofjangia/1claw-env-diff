#!/usr/bin/env python3
"""1claw-env-diff — compare keys in a local .env file against secret
names stored in a 1Claw vault.

Reports three sets of *names* (never values): keys present in both,
keys that exist only in the local .env (missing from the vault), and
keys that exist only in the vault. Designed for CI: exits non-zero when
the local file references keys the vault does not yet hold.

Secret paths are mapped to env-var names the same way as 1claw-env-run:
upper-cased, with every non-alphanumeric character replaced by "_".
e.g. `api-keys/openai` -> `API_KEYS_OPENAI`. Only the list-secrets
endpoint is used — no secret value is ever fetched or decrypted.

Usage:
    export ONECLAW_API_KEY=1ck_...          # or an agent key, ocv_...
    python3 env_diff.py --env-file .env
    python3 env_diff.py --vault prod --env-file .env.example
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

BASE_URL = os.environ.get("ONECLAW_BASE_URL", "https://api.1claw.co")


class OneClawError(Exception):
    pass


class OneClaw:
    """Tiny 1Claw client (stdlib only).

    Accepts a personal API key (`1ck_...`, exchanged at
    POST /v1/auth/api-key-token) or an agent API key (`ocv_...`, exchanged
    at POST /v1/auth/agent-token) and calls the REST API with the JWT.
    """

    def __init__(self, api_key):
        self._api_key = api_key
        self._token = None

    def _request(self, method, path, body=None, auth=True):
        req = urllib.request.Request(BASE_URL + path, method=method)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            req.add_header("Content-Type", "application/json")
        if auth:
            req.add_header("Authorization", "Bearer " + self.token())
        try:
            with urllib.request.urlopen(req, data=data, timeout=30) as resp:
                raw = resp.read().decode()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read().decode() or "{}").get("detail", "")
            except Exception:
                pass
            raise OneClawError(f"{method} {path} -> HTTP {e.code} {detail}".strip())

    def token(self):
        if self._token is None:
            if self._api_key.startswith("ocv_"):
                data = self._request(
                    "POST", "/v1/auth/agent-token",
                    {"api_key": self._api_key}, auth=False)
            else:
                data = self._request(
                    "POST", "/v1/auth/api-key-token",
                    {"api_key": self._api_key}, auth=False)
            self._token = data["access_token"]
        return self._token

    def get(self, path):
        return self._request("GET", path)

    def vaults(self):
        data = self.get("/v1/vaults")
        return data if isinstance(data, list) else data.get("vaults", [])

    def find_vault(self, name_or_id):
        for vault in self.vaults():
            if vault["id"] == name_or_id or vault.get("name") == name_or_id:
                return vault
        raise OneClawError(f"vault not found: {name_or_id}")

    def list_secrets(self, vault_id):
        data = self.get(f"/v1/vaults/{vault_id}/secrets")
        return data if isinstance(data, list) else data.get("secrets", [])


def env_name(path, prefix=""):
    """Map a vault secret path to an env-var name (same as 1claw-env-run)."""
    return prefix + re.sub(r"[^A-Za-z0-9]", "_", path).upper()


def parse_env_keys(text):
    """Return the set of KEY names from a dotenv-style file body.

    Values are discarded immediately — this tool never keeps or prints them.
    Handles blank lines, `#` comments, optional `export `, and optional
    single/double quotes around the value.
    """
    keys = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue
        key, _value = line.split("=", 1)
        key = key.strip()
        if key and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            keys.add(key)
    return keys


def parse_env_file(path):
    with open(path, "r", encoding="utf-8") as f:
        return parse_env_keys(f.read())


def vault_env_names(secrets, prefix=""):
    """Build the set of env-var names implied by vault secret paths."""
    names = set()
    for meta in secrets:
        path = meta.get("path")
        if not path:
            continue
        names.add(env_name(path, prefix))
    return names


def diff_keys(env_keys, vault_keys):
    env_keys = set(env_keys)
    vault_keys = set(vault_keys)
    return {
        "matched": sorted(env_keys & vault_keys),
        "missing_from_vault": sorted(env_keys - vault_keys),
        "only_in_vault": sorted(vault_keys - env_keys),
    }


def render(report, vault_label, env_file):
    lines = []
    lines.append("1Claw env diff")
    lines.append("==============")
    lines.append(f"Env file : {env_file}")
    lines.append(f"Vault    : {vault_label}")
    lines.append("")

    def section(title, names):
        lines.append(f"{title} ({len(names)}):")
        if not names:
            lines.append("  (none)")
        else:
            for name in names:
                lines.append(f"  - {name}")
        lines.append("")

    section("Matched (in both)", report["matched"])
    section("Missing from vault (in .env only)", report["missing_from_vault"])
    section("Only in vault (not in .env)", report["only_in_vault"])
    lines.append("Note: names only — no secret or .env value was printed.")
    return "\n".join(lines)


def main(argv):
    parser = argparse.ArgumentParser(
        prog="1claw-env-diff",
        description="Compare .env keys against 1Claw vault secret names.")
    parser.add_argument("--vault", default=os.environ.get("ONECLAW_VAULT", "default"),
                        help="vault name or id (default: 'default' or $ONECLAW_VAULT)")
    parser.add_argument("--env-file", default=".env",
                        help="path to the local .env file (default: .env)")
    parser.add_argument("--prefix", default="",
                        help="prefix applied when mapping vault paths to env names "
                             "(must match the prefix used with 1claw-env-run)")
    parser.add_argument("--json", action="store_true",
                        help="print the report as JSON")
    args = parser.parse_args(argv)

    if not os.path.isfile(args.env_file):
        print(f"error: env file not found: {args.env_file}", file=sys.stderr)
        return 2

    api_key = os.environ.get("ONECLAW_API_KEY", "").strip()
    if not api_key:
        print("error: set ONECLAW_API_KEY to your 1Claw API key "
              "(personal key 1ck_... or agent key ocv_...)", file=sys.stderr)
        return 2

    try:
        env_keys = parse_env_file(args.env_file)
    except OSError as e:
        print(f"error: cannot read {args.env_file}: {e}", file=sys.stderr)
        return 2

    client = OneClaw(api_key)
    try:
        vault = client.find_vault(args.vault)
        secrets = client.list_secrets(vault["id"])
    except OneClawError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    vault_keys = vault_env_names(secrets, args.prefix)
    report = diff_keys(env_keys, vault_keys)
    vault_label = f"{vault.get('name', vault['id'])} ({vault['id']})"

    if args.json:
        out = {
            "env_file": args.env_file,
            "vault": {"id": vault["id"], "name": vault.get("name")},
            "prefix": args.prefix,
            **report,
        }
        print(json.dumps(out, indent=2))
    else:
        print(render(report, vault_label, args.env_file))

    # CI-friendly: fail when the local file expects keys the vault lacks.
    if report["missing_from_vault"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
