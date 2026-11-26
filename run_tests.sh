#!/bin/sh
# Convenience wrapper — same as: python3 test_env_diff.py
cd "$(dirname "$0")" || exit 1
exec python3 test_env_diff.py
