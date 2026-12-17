#!/usr/bin/env bash
# Add the cards to a Miro board as sticky notes.
# Asks for the access token without showing it or saving it anywhere.
#
# Usage, from anywhere:  senior-project-f26/affinity/push_to_miro.sh [cards file]
# The cards file defaults to cards.json next to the repository folder.
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
cards="${1:-$repo/../cards.json}"
if [[ ! -f "$cards" ]]; then
  echo "error: no cards file at $cards; build it with affinity.py cards first." >&2
  exit 1
fi

read -r -p "Board name [affinity-test]: " board
board="${board:-affinity-test}"
read -r -p "How many cards to add (Enter for all): " limit
read -r -p "Layout, sessions, spiral or clusters [sessions]: " layout
layout="${layout:-sessions}"
read -r -s -p "Paste the Miro access token, then press Enter: " MIRO_ACCESS_TOKEN
echo
if [[ -z "$MIRO_ACCESS_TOKEN" ]]; then
  echo "error: no token entered." >&2
  exit 1
fi
export MIRO_ACCESS_TOKEN

args=("$cards" --board "$board" --layout "$layout")
if [[ -n "$limit" ]]; then
  args+=(--limit "$limit")
fi
exec "$repo/affinity/affinity.py" push "${args[@]}"
