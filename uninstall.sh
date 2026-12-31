#!/bin/bash
# Stops and removes CrashWatch. Asks before deleting saved reports and reasons.
set -euo pipefail
HOME_DIR="$HOME/Library/Application Support/CrashWatch"

# In a function, because this file may be in the folder that it removes.
main() {
  launchctl bootout "gui/$UID/com.crashwatch.app" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/com.crashwatch.app.plist"
  rm -rf "$HOME_DIR/program" "$HOME_DIR/code" "$HOME_DIR/tools" "$HOME_DIR/workflow" "$HOME_DIR"/tools-new-*
  local folder
  for folder in "$HOME/.local/bin" /usr/local/bin /opt/homebrew/bin; do
    case ":$PATH:$HOME/.local/bin:" in *":$folder:"*)
      if grep -qs "^# CrashWatch command$" "$folder/crashwatch"; then rm -f "$folder/crashwatch"; fi ;;
    esac
  done
  echo "CrashWatch is stopped and will not start at login."
  read -r -p "Also delete saved apps, reports and reasons? Type yes to delete: " answer || answer=""
  if [ "$answer" = "yes" ]; then rm -rf "$HOME_DIR" "$HOME/.crashwatch-solve"; echo "Deleted."; else echo "Kept in: $HOME_DIR"; fi
  exit
}

main
