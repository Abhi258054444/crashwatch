#!/bin/bash
# Installs CrashWatch for this user. Safe to run again to update it.
set -euo pipefail
PATH="$PATH:/usr/bin:/bin:/usr/sbin:/sbin"
HERE="$(cd "$(dirname "$0")" && pwd)"
HOME_DIR="$HOME/Library/Application Support/CrashWatch"
PLIST="$HOME/Library/LaunchAgents/com.crashwatch.app.plist"
PYTHON=/usr/bin/python3
URL=http://127.0.0.1:4790/

# Without Apple's tools, calling Python would open a window of macOS.
xcode-select -p >/dev/null 2>&1 && "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 9))' ||
  { echo "Python 3.9 or newer is needed. Run: xcode-select --install"; exit 1; }

# The new files are complete before the old CrashWatch is stopped.
NEW="$HOME_DIR/program.new"
mkdir -p "$HOME_DIR" "$HOME/Library/LaunchAgents"
chmod 700 "$HOME_DIR"
rm -rf "$NEW"
{ mkdir "$NEW" && rsync -a --exclude __pycache__ "$HERE/crashwatch" "$NEW/" && cp "$HERE/get.sh" "$HERE/uninstall.sh" "$NEW/"; } ||
  { rm -rf "$NEW"; echo "The files could not be copied. Is the disk full? A CrashWatch that was installed before still works."; exit 1; }

launchctl bootout "gui/$UID/com.crashwatch.app" 2>/dev/null || true
for _ in 1 2 3 4 5 6 7 8 9 10; do lsof -nP -iTCP:4790 -sTCP:LISTEN >/dev/null 2>&1 || break; sleep 0.5; done
if lsof -nP -iTCP:4790 -sTCP:LISTEN >/dev/null 2>&1; then echo "Another program is using port 4790. CrashWatch was not started."; exit 1; fi

rm -rf "$HOME_DIR/program"
mv "$NEW" "$HOME_DIR/program"
HOME_DIR="$HOME_DIR" PLIST="$PLIST" PYTHON="$PYTHON" "$PYTHON" - <<'PY'
import os, plistlib
home = os.environ["HOME_DIR"]
log = os.path.join(home, "crashwatch.log")
with open(os.environ["PLIST"], "wb") as f:
    plistlib.dump({"Label": "com.crashwatch.app", "ProgramArguments": [os.environ["PYTHON"], "-m", "crashwatch"],
                   "WorkingDirectory": os.path.join(home, "program"), "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 30,
                   "StandardOutPath": log, "StandardErrorPath": log}, f)
PY

# The crashwatch command: in a Homebrew folder when the terminal already looks there, else in ~/.local/bin.
BIN="$HOME/.local/bin"
for folder in /usr/local/bin /opt/homebrew/bin; do
  case ":$PATH:" in *":$folder:"*) if [ -w "$folder" ]; then BIN="$folder"; fi ;; esac
done
COMMAND="$BIN/crashwatch"
if [ -e "$COMMAND" ] && ! grep -q "^# CrashWatch command$" "$COMMAND"; then
  echo "$COMMAND is not from CrashWatch, so it was not changed. The crashwatch command is not installed."
else
  mkdir -p "$BIN"
  cat > "$COMMAND.new" <<'SH'
#!/bin/bash
# CrashWatch command
PROGRAM="$HOME/Library/Application Support/CrashWatch/program"
[ -d "$PROGRAM" ] || { echo "CrashWatch is not installed for this user." >&2; exit 1; }
case "${1:-open}" in
  open) exec open http://127.0.0.1:4790/ ;;
  doctor) cd "$PROGRAM" && exec /usr/bin/python3 -m crashwatch doctor ;;
  update) exec /bin/bash "$PROGRAM/get.sh" ;;
  uninstall) exec /bin/bash "$PROGRAM/uninstall.sh" ;;
  *) echo "crashwatch open       opens the page
crashwatch doctor     checks the setup
crashwatch update     installs the newest version
crashwatch uninstall  removes CrashWatch" >&2; exit 2 ;;
esac
SH
  chmod 755 "$COMMAND.new"
  mv "$COMMAND.new" "$COMMAND"
  case ":$PATH:" in *":$BIN:"*) ;; *)
    echo "To use the crashwatch command, run this line, and add it to ~/.zshrc to keep it:"
    echo '  export PATH="$HOME/.local/bin:$PATH"' ;;
  esac
fi

started=""
# macOS can need a moment after the old one was stopped.
for _ in 1 2 3 4 5 6; do if launchctl bootstrap "gui/$UID" "$PLIST" 2>/dev/null; then started=yes; break; fi; sleep 1; done
[ -n "$started" ] || { echo "macOS did not start CrashWatch. Run the install again."; exit 1; }
for _ in $(seq 1 30); do
  if curl -fsS -m 2 "$URL" >/dev/null 2>&1; then
    echo "CrashWatch is running at $URL"
    [ "${1:-}" = "--quiet" ] || open "$URL" || true
    echo "Checking the setup..."
    echo
    # Something that is still missing is no failed install.
    cd "$HOME_DIR/program" && "$PYTHON" -m crashwatch doctor || true
    exit 0
  fi
  sleep 0.5
done
echo "CrashWatch did not start. See: $HOME_DIR/crashwatch.log"; exit 1
