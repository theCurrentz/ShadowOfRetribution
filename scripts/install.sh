#!/usr/bin/env bash
set -euo pipefail

ADDONS_DIR="${1:-/Applications/World of Warcraft/_forever_/Interface/AddOns}"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TARGET="$ADDONS_DIR/ShadowOfRetribution"

if [[ ! -d "$ADDONS_DIR" ]]; then
  echo "AddOns directory not found: $ADDONS_DIR" >&2
  echo "Pass your WoW _forever_/Interface/AddOns path as the first argument." >&2
  exit 1
fi

ln -sfn "$REPO_DIR" "$TARGET"
echo "Linked $TARGET -> $REPO_DIR"
