#!/usr/bin/env bash
# Declarative idempotent SSH public key sync for all running Proxmox LXC CTs.
# Stopped/isolated recovery CTs (e.g. CT 106, CT 149) are intentionally skipped.
# Usage: ./sync-ct-ssh-keys.sh [path-to-pubkey]
set -euo pipefail

PUBKEY_FILE="${1:-${SSH_PUBKEY_FILE:-$HOME/.ssh/id_ed25519.pub}}"
HOSTS="${PROXMOX_HOSTS:-jupiter saturno urano}"
EXTRA_USERS="${EXTRA_USERS:-<TU_USUARIO>}"

if [[ ! -r "$PUBKEY_FILE" ]]; then
  echo "ERROR: public key file not readable: $PUBKEY_FILE" >&2
  exit 1
fi

PUBKEY="$(head -n1 "$PUBKEY_FILE")"
KEY_BODY="$(awk '{print $2}' <<<"$PUBKEY")"
if [[ -z "$KEY_BODY" ]]; then
  echo "ERROR: invalid OpenSSH public key in $PUBKEY_FILE" >&2
  exit 1
fi

for host in $HOSTS; do
  echo "=== Syncing running CTs on $host ==="
  ssh -o BatchMode=yes -o ConnectTimeout=5 "$host" "
    for vmid in \$(pct list | awk '\$2==\"running\"{print \$1}'); do
      pct exec \$vmid -- sh -c '
        mkdir -p /root/.ssh && chmod 700 /root/.ssh
        touch /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys
        if ! grep -qF \"$KEY_BODY\" /root/.ssh/authorized_keys; then
          printf \"%s\n\" \"$PUBKEY\" >> /root/.ssh/authorized_keys
          echo \"$host CT \$0: root ADDED\"
        else
          echo \"$host CT \$0: root OK\"
        fi
        for u in $EXTRA_USERS; do
          if id \"\$u\" >/dev/null 2>&1; then
            home_dir=\$(getent passwd \"\$u\" | cut -d: -f6)
            mkdir -p \"\$home_dir/.ssh\" && chmod 700 \"\$home_dir/.ssh\"
            touch \"\$home_dir/.ssh/authorized_keys\" && chmod 600 \"\$home_dir/.ssh/authorized_keys\"
            if ! grep -qF \"$KEY_BODY\" \"\$home_dir/.ssh/authorized_keys\"; then
              printf \"%s\n\" \"$PUBKEY\" >> \"\$home_dir/.ssh/authorized_keys\"
              echo \"$host CT \$0: \$u ADDED\"
            else
              echo \"$host CT \$0: \$u OK\"
            fi
            chown -R \"\$u:\$u\" \"\$home_dir/.ssh\"
          fi
        done
      ' \"\$vmid\"
    done
  "
done
