#!/usr/bin/env bash
# Container start: git identity/credentials from the environment, then the server
# (whose startup hook launches the continuous controller).
set -euo pipefail

git config --global --add safe.directory '*'
git config --global init.defaultBranch main
git config --global core.autocrlf input
if [ -n "${GITHUB_TOKEN:-}" ]; then
  # HTTPS pushes to github.com authenticate with the token; nothing is written to disk.
  git config --global credential.https://github.com.helper \
    '!f() { echo username=x-access-token; echo "password=${GITHUB_TOKEN}"; }; f'
fi
if [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
  # Subscription login only: never fall back to paid API billing.
  unset ANTHROPIC_API_KEY
fi

exec "$@"
