#!/bin/sh
# Mac: double-click to start. The first time it installs everything it needs.
cd "$(dirname "$0")" || exit 1
PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v uv >/dev/null; then
  echo "Installing uv, which manages Python for Pwnglish"
  curl -LsSf https://astral.sh/uv/install.sh | sh || exit 1
fi
uv run --no-dev python -m coach || { printf "\nPress Enter to close."; read -r _; }
