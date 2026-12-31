#!/bin/bash
# Downloads the newest CrashWatch and installs it. Run it again to update. Your saved data is kept.
# The work is inside a function, so a script that was only half downloaded does nothing.
set -euo pipefail
ARCHIVE=https://github.com/Abhi258054444/crashwatch/archive/refs/heads/main.tar.gz

stop() { echo "$1 Nothing was changed." >&2; exit 1; }

main() {
  [ "$(uname)" = "Darwin" ] || stop "CrashWatch works only on a Mac."
  [ "$(id -u)" != 0 ] || stop "Run this without sudo."
  folder="$(mktemp -d "${TMPDIR:-/tmp}/crashwatch.XXXXXX")"
  trap 'rm -rf "$folder"' EXIT
  echo "Downloading CrashWatch..."
  curl -fsSL -o "$folder/crashwatch.tar.gz" "$ARCHIVE" || stop "The download failed. Check the internet connection and try again."
  mkdir "$folder/new"
  tar -xzf "$folder/crashwatch.tar.gz" -C "$folder/new" --strip-components 1 2>/dev/null || stop "The download is not complete. Try again."
  [ -f "$folder/new/install.sh" ] && [ -f "$folder/new/crashwatch/__main__.py" ] || stop "The download is not complete. Try again."
  /bin/bash "$folder/new/install.sh" </dev/null
  # An update replaces this file while bash still reads it.
  exit
}

main
