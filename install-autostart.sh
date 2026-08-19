#!/usr/bin/env bash
# Start Task Timer automatically when you log in.
#
# Run ./install-autostart.sh to enable, ./install-autostart.sh --remove to disable.
set -euo pipefail

APP_DIR="$(dirname "$(readlink -f "$0")")"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

# A snap-confined terminal exports XDG paths inside its own sandbox; writing there would
# put the autostart file somewhere the session never reads.
case "$AUTOSTART_DIR" in
  "$HOME"/snap/*|/snap/*) AUTOSTART_DIR="$HOME/.config/autostart" ;;
esac
case "$DESKTOP_DIR" in
  "$HOME"/snap/*|/snap/*) DESKTOP_DIR="$HOME/.local/share/applications" ;;
esac

AUTOSTART_FILE="$AUTOSTART_DIR/tasktimer.desktop"
DESKTOP_FILE="$DESKTOP_DIR/tasktimer.desktop"

if [[ "${1:-}" == "--remove" ]]; then
  rm -f "$AUTOSTART_FILE" "$DESKTOP_FILE"
  echo "Autostart removed."
  echo "Task Timer will no longer start at login (it keeps running until you quit it)."
  exit 0
fi

mkdir -p "$AUTOSTART_DIR" "$DESKTOP_DIR"

write_entry() {
  cat > "$1" <<EOF
[Desktop Entry]
Type=Application
Name=Task Timer
Comment=Always-on-top time tracker for projects and tasks
Exec=$APP_DIR/run.sh
Icon=alarm
Terminal=false
Categories=Utility;Office;
StartupNotify=false
X-GNOME-Autostart-enabled=true
# Give the desktop a moment to settle so the widget lands on the right monitor.
X-GNOME-Autostart-Delay=5
EOF
  chmod +x "$1"
}

write_entry "$AUTOSTART_FILE"
write_entry "$DESKTOP_FILE"

echo "Autostart installed:"
echo "  $AUTOSTART_FILE"
echo "  $DESKTOP_FILE"
echo
echo "Task Timer will start automatically at your next login."
echo "Start it now with: $APP_DIR/run.sh"
