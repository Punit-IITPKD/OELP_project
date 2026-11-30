#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
  web|worker) profile=$1 ;;
  *) printf '%s\n' 'Expected the web or worker runtime profile.' >&2; exit 2 ;;
esac

bundle_args=()
if [[ -n "${OELP_PRIVATE_SECRETS_DIR:-}" ]]; then
  if [[ "${OELP_PRIVATE_STAGING:-}" != 1 ]]; then
    printf '%s\n' 'Shared profile directory requires private loopback staging.' >&2
    exit 2
  fi
  bundle_args=(--private-dir "$OELP_PRIVATE_SECRETS_DIR")
  unset OELP_PRIVATE_SECRETS_DIR
fi

exec bash "$(dirname "${BASH_SOURCE[0]}")/oelp-production.sh" secrets serve "$profile" "${bundle_args[@]}"
