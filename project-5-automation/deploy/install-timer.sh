#!/usr/bin/env bash
# Install the weekly digest as a systemd USER timer (no root). Run it yourself:
#   bash deploy/install-timer.sh            install + start the timer
#   systemctl --user list-timers            when it runs next
#   systemctl --user start automation-digest.service    run once now
#   journalctl --user -u automation-digest  its output
#   systemctl --user disable --now automation-digest.timer   remove it
set -euo pipefail
project_dir="$(cd "$(dirname "$0")/.." && pwd)"
target="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$target"
sed "s|@PROJECT_DIR@|${project_dir}|" "$project_dir/deploy/automation-digest.service" \
    > "$target/automation-digest.service"
cp "$project_dir/deploy/automation-digest.timer" "$target/"
systemctl --user daemon-reload
systemctl --user enable --now automation-digest.timer
systemctl --user list-timers automation-digest.timer
