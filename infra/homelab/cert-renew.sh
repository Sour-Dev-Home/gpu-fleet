#!/usr/bin/env bash
# Keeps the Proxmox web UI and API on a valid Tailscale (Let's Encrypt) certificate (ADR 0036, Q135). Run as root
# on the Proxmox host.
#   bash cert-renew.sh --install   copy this script to /usr/local/sbin and start a weekly timer
#   bash cert-renew.sh             renew now (what the timer runs)
# `tailscale cert` re-issues only when the cached certificate is near expiry (90-day certificates), so a weekly
# run is cheap. pveproxy is restarted only when the certificate actually changed. The host's tailnet name is read
# at run time, never written into this file.
set -euo pipefail

NAME=fleet-tailscale-cert
TARGET=/usr/local/sbin/$NAME
DIR=/etc/$NAME

if [[ ${1:-} == --install ]]; then
  [[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
  # From a saved copy only: through a pipe ($0 = bash) the timer would run bash itself and do nothing.
  src=$(readlink -f "${BASH_SOURCE[0]}")
  [[ -f $src && $src != "$TARGET" && $(head -c 2 "$src") == "#!" ]] || { echo "run: bash ./cert-renew.sh --install" >&2; exit 1; }
  install -m 0755 "$src" "$TARGET"
  cat > /etc/systemd/system/$NAME.service <<EOF
[Unit]
Description=Renew the Tailscale certificate for the Proxmox web UI
After=network-online.target tailscaled.service
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=$TARGET
ProtectHome=yes
PrivateTmp=yes
EOF
  cat > /etc/systemd/system/$NAME.timer <<EOF
[Unit]
Description=Weekly Tailscale certificate renewal for the Proxmox web UI

[Timer]
OnCalendar=weekly
RandomizedDelaySec=6h
Persistent=true

[Install]
WantedBy=timers.target
EOF
  systemctl daemon-reload
  systemctl enable --now $NAME.timer
  systemctl start $NAME.service
  systemctl list-timers $NAME.timer --no-pager
  exit 0
fi
[[ $# -eq 0 ]] || { echo "usage: $0 [--install]" >&2; exit 2; }

for tool in tailscale python3 openssl pvenode; do
  command -v $tool >/dev/null || { echo "$tool is not installed" >&2; exit 1; }
done
host=$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
[[ $host == *.ts.net ]] || { echo "unexpected tailnet name" >&2; exit 1; }

install -d -m 0700 "$DIR"
tailscale cert --cert-file "$DIR/cert.pem" --key-file "$DIR/key.pem" "$host"
new=$(sha256sum "$DIR/cert.pem" | cut -d' ' -f1)
if [[ $new == "$(cat "$DIR/installed.sha256" 2>/dev/null || true)" ]]; then
  echo "certificate unchanged"
  exit 0
fi
# A cert that does not match its key would stop pveproxy on the restart below; keep the old one instead.
if [[ $(openssl x509 -noout -pubkey -in "$DIR/cert.pem") != $(openssl pkey -pubout -in "$DIR/key.pem") ]]; then
  echo "certificate and key do not match; the installed certificate is kept" >&2
  exit 1
fi
pvenode cert set "$DIR/cert.pem" "$DIR/key.pem" --force 1 --restart 1
echo "$new" > "$DIR/installed.sha256"
echo "certificate installed; it expires $(openssl x509 -enddate -noout -in "$DIR/cert.pem" | cut -d= -f2)"
