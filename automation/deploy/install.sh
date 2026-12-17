#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
root=$(cd .. && pwd -P)
user=$(id -un)
[[ "$root" =~ ^/[a-zA-Z0-9_./-]+$ && "$user" =~ ^[a-z_][a-z0-9_-]*$ ]]
test -f "$root/compose.yaml"
test -s "$root/data/server.json"
test -s probe.py && test -s update.py
tmp=$(mktemp -d)
trap 'rm -- "$tmp/silverbullet-update.service" "$tmp/silverbullet-update.timer"; rmdir "$tmp"' EXIT
sed -e "s|@ROOT@|$root|g" -e "s|@USER@|$user|g" silverbullet-update.service > "$tmp/silverbullet-update.service"
cp silverbullet-update.timer "$tmp/"
sudo -n systemd-analyze verify "$tmp"/silverbullet-update.{service,timer}
sudo -n install -m 0644 "$tmp"/silverbullet-update.{service,timer} /etc/systemd/system/
sudo -n systemctl daemon-reload
sudo -n systemctl enable --now silverbullet-update.timer
sudo -n systemctl list-timers --no-pager silverbullet-update.timer
