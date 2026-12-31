#!/usr/bin/env bash
# Run gws with one Google account. Copy this file to scripts/gws_<account>.sh, set CONFIG_DIR to
# that account's gws config folder, and name the copy in [sheet] gws of scripts/kb_tasks.toml.
# Never call gws directly: without GOOGLE_WORKSPACE_CLI_CONFIG_DIR it uses ~/.config/gws, which
# may be another account. Setup and gotchas: sources.md, the section of that account.
set -euo pipefail

CONFIG_DIR="$HOME/.config/gws-<account>"
# On a machine where the account's credentials belong to another user, a gateway reaches them:
# set GATEWAY to its command and GATEWAY_PROFILE to this account's profile in it. Where the
# gateway is not installed, the script runs gws as below. Leave GATEWAY empty if there is none.
GATEWAY=""
GATEWAY_PROFILE="<account>"

if [[ -x "$GATEWAY" ]]; then
	exec "$GATEWAY" "$GATEWAY_PROFILE" "$@"
fi

if [[ ! -f "$CONFIG_DIR/client_secret.json" ]]; then
	echo "$(basename "$0"): missing $CONFIG_DIR/client_secret.json (see sources.md)" >&2
	exit 1
fi

# A token or credential in the environment wins over the config folder and would make gws act
# as another account.
unset GOOGLE_WORKSPACE_CLI_TOKEN GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE \
	GOOGLE_WORKSPACE_CLI_CLIENT_ID GOOGLE_WORKSPACE_CLI_CLIENT_SECRET
export GOOGLE_WORKSPACE_CLI_CONFIG_DIR="$CONFIG_DIR"
exec gws "$@"
