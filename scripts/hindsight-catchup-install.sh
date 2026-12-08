#!/usr/bin/env bash
# Install the Hindsight catch-up job as a macOS LaunchAgent: it runs at login
# and every 15 minutes (scripts/hindsight_catchup.py says what it does).
# Rerun after moving this checkout or changing Node versions.
#   scripts/hindsight-catchup-install.sh            install or update
#   scripts/hindsight-catchup-install.sh --remove   uninstall
set -euo pipefail

LABEL=autolab.hindsight-catchup
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/autolab-hindsight-catchup.log"
SCRIPT="$(cd "$(dirname "$0")" && pwd)/hindsight_catchup.py"

[ "$(uname)" = Darwin ] || { echo "macOS only; on Linux this job is for the Mac" >&2; exit 1; }

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
if [ "${1:-}" = --remove ]; then
  rm -f "$PLIST"
  echo "removed $LABEL"
  exit 0
fi

NODE="$(command -v node)" || { echo "node not found; the Hindsight plugin needs it" >&2; exit 1; }
OPENCODE="$(command -v opencode || echo opencode)"
[ -f "$HOME/.hindsight/coding-agent.json" ] || { echo "no ~/.hindsight/coding-agent.json; set up Hindsight first (docs/gitops/hindsight.md)" >&2; exit 1; }

mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG")"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string><string>-I</string><string>$SCRIPT</string>
    <string>--node</string><string>$NODE</string>
    <string>--opencode</string><string>$OPENCODE</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <!-- the plugin keeps its per-session cursors here; must match interactive sessions -->
    <key>TMPDIR</key><string>$(getconf DARWIN_USER_TEMP_DIR)</string>
    <key>PATH</key><string>$(dirname "$NODE"):/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>StartInterval</key><integer>900</integer>
  <key>LowPriorityIO</key><true/>
  <key>Nice</key><integer>10</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed $LABEL (every 15 min); log: $LOG"
