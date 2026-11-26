# 1claw-env-diff

Compare the **keys** in a local `.env` file against the **secret names** in a
[1Claw](https://1claw.co) vault — names only, never values. Exits non-zero
when the file references keys the vault does not hold, so it drops cleanly
into CI.

```console
$ export ONECLAW_API_KEY=1ck_...        # your 1Claw API key
$ python3 env_diff.py --env-file .env
```

1Claw is a cloud HSM secrets manager for humans and AI agents. Teams often
keep a checked-in `.env.example` (or a local `.env`) that lists the variable
names an app expects, while the real values live in a 1Claw vault and are
injected at runtime by a sibling tool like `1claw-env-run`. `1claw-env-diff`
checks that those two sides still agree on *names* before you ship or run.

## How it uses 1Claw

1. Exchanges your API key for a short-lived JWT
   (`POST /v1/auth/api-key-token` for personal keys `1ck_...`, or
   `POST /v1/auth/agent-token` for agent keys `ocv_...`).
2. Resolves the vault (`GET /v1/vaults`) and lists secret **metadata**
   (`GET /v1/vaults/:id/secrets`). The get-secret endpoint is *never*
   called, so no value is decrypted during a diff.
3. Maps each vault secret path to an env-var name the same way
   `1claw-env-run` does: upper-cased, with every non-alphanumeric character
   replaced by `_`.

   | Secret path       | Compared as       |
   |-------------------|-------------------|
   | `examples/hello`  | `EXAMPLES_HELLO`  |
   | `api-keys/openai` | `API_KEYS_OPENAI` |
   | `db/password`     | `DB_PASSWORD`     |

4. Diffs that set against the KEY names parsed from your `.env` / `.env.example`
   and prints three buckets: matched, missing from vault, only in vault.
   Values from either side are never printed.

Example output:

```text
1Claw env diff
==============
Env file : .env.example
Vault    : default (…)

Matched (in both) (2):
  - DATABASE_URL
  - EXAMPLES_HELLO

Missing from vault (in .env only) (1):
  - STRIPE_SECRET_KEY

Only in vault (not in .env) (1):
  - API_KEYS_OPENAI

Note: names only — no secret or .env value was printed.
```

## Usage

```console
# compare ./.env against the default vault
python3 env_diff.py

# a checked-in example file and a named vault
python3 env_diff.py --vault prod --env-file .env.example

# same prefix you would pass to 1claw-env-run
python3 env_diff.py --prefix APP_ --env-file .env

# machine-readable (still names only)
python3 env_diff.py --json --env-file .env.example
```

| Option       | Meaning                                                      |
|--------------|--------------------------------------------------------------|
| `--vault`    | Vault name or id (default `default`, or `$ONECLAW_VAULT`)    |
| `--env-file` | Path to the local dotenv file (default `.env`)               |
| `--prefix`   | Prefix applied when mapping vault paths (match `env-run`)    |
| `--json`     | Print the report as JSON                                     |

Exit codes: `0` when nothing is missing from the vault, `1` when one or
more `.env` keys have no matching vault secret (CI failure), `2` for
usage / config errors (missing file or `ONECLAW_API_KEY`).

Environment variables: `ONECLAW_API_KEY` (required), `ONECLAW_VAULT`,
`ONECLAW_BASE_URL` (default `https://api.1claw.co`).

## Security notes

- The API key is read from the environment only — never from a file, never
  printed. Keep it out of git (see `.gitignore`).
- Only secret *paths* are fetched from 1Claw. Local `.env` values are
  parsed solely to discover key names and are discarded immediately.
- Prefer a scoped 1Claw **agent key** with a list-only / read-metadata
  policy for CI, so a leaked key cannot decrypt secret values.

## Offline self-test

```console
python3 test_env_diff.py
```

The self-test mocks the 1Claw API layer and needs no network or API key.

## Requirements

Python 3.8+ — standard library only, nothing to install.
