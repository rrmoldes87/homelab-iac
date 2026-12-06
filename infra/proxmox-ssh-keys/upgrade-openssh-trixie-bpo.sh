#!/usr/bin/env bash
# Declarative idempotent OpenSSH 10.6+ (ML-DSA-44) upgrade via Debian trixie-backports
# for Proxmox VE 9 (Debian 13) hosts and running Debian 13 LXC CTs.
# Debian 12 (bookworm) CTs are intentionally skipped.
set -euo pipefail

HOSTS="${PROXMOX_HOSTS:-jupiter saturno urano}"

read -r -d '' REMOTE_UPGRADE <<'EOF' || true
set -eu
LABEL="${1:-host}"

if [ ! -r /etc/os-release ]; then
  echo "$LABEL: SKIP (no /etc/os-release)"
  exit 0
fi

CODENAME="$(. /etc/os-release && printf '%s' "${VERSION_CODENAME:-}")"
if [ "$CODENAME" != "trixie" ]; then
  echo "$LABEL: SKIP (codename=$CODENAME)"
  exit 0
fi

if ! command -v sshd >/dev/null 2>&1; then
  echo "$LABEL: SKIP (no sshd)"
  exit 0
fi

if ! grep -rq 'trixie-backports' /etc/apt/sources.list /etc/apt/sources.list.d/ 2>/dev/null; then
  cat >/etc/apt/sources.list.d/trixie-backports.sources <<'SRC'
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie-backports
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
SRC
fi

CURRENT="$(dpkg-query -W -f='${Version}' openssh-server 2>/dev/null || true)"
if [ -z "$CURRENT" ] || ! dpkg --compare-versions "$CURRENT" ge "1:10.6"; then
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    -o Dpkg::Options::="--force-confdef" \
    -o Dpkg::Options::="--force-confold" \
    -t trixie-backports openssh-server openssh-client openssh-sftp-server
fi

if ssh -Q key 2>/dev/null | grep -qx 'ssh-mldsa44-ed25519'; then
  if [ ! -f /etc/ssh/ssh_host_mldsa44_ed25519_key ]; then
    ssh-keygen -q -t mldsa44-ed25519 -N "" -f /etc/ssh/ssh_host_mldsa44_ed25519_key
    chmod 600 /etc/ssh/ssh_host_mldsa44_ed25519_key
    chmod 644 /etc/ssh/ssh_host_mldsa44_ed25519_key.pub
  fi
fi

VER="$(ssh -V 2>&1 | head -n1)"
echo "$LABEL: OK ($VER)"
EOF

UPGRADE_B64="$(printf '%s\n' "$REMOTE_UPGRADE" | base64 -w0)"

for host in $HOSTS; do
  echo "=== Upgrading Debian 13 OpenSSH on $host + running trixie CTs ==="
  ssh -o BatchMode=yes -o ConnectTimeout=10 "$host" "
    set -eu
    printf '%s' '$UPGRADE_B64' | base64 -d | sh -s -- 'host:$host'
    for vmid in \$(pct list | awk '\$2==\"running\"{print \$1}'); do
      printf '%s' '$UPGRADE_B64' | base64 -d | pct exec \$vmid -- sh -s -- \"$host:CT\${vmid}\"
    done
  "
done
