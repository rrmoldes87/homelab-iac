#!/usr/bin/env bash
# Declarative idempotent Post-Quantum SSH hardening for Proxmox hosts, running LXC CTs,
# VM 103 (compose-core), and PiKVM:
#   - Enforces hybrid Post-Quantum KexAlgorithms only (mlkem768x25519 / sntrup761x25519)
#   - Generates NIST P-384 host key (/etc/ssh/ssh_host_ecdsa384_key) and prioritizes
#     ML-DSA-44 (where supported) -> P-384 -> Ed25519/RSA (kept for Proxmox/legacy compat)
#   - Validates with `sshd -t` before reloading; rolls back all changes automatically on failure.
set -euo pipefail

HOSTS="${PROXMOX_HOSTS:-jupiter saturno urano}"
EXTRA_VM_TARGETS="${EXTRA_VM_TARGETS:-ubuntu@192.168.1.92}"
PIKVM_TARGET="${PIKVM_TARGET:-root@192.168.1.143}"

# Pure POSIX sh payload (works even on minimal CTs without bash)
read -r -d '' REMOTE_HARDEN <<'EOF' || true
set -eu
LABEL="${1:-host}"

if ! command -v sshd >/dev/null 2>&1; then
  echo "$LABEL: SKIP (no sshd)"
  exit 0
fi

# Detect supported hybrid PQ KEX algorithms (client `ssh -Q kex` or fallback to `sshd -T`)
AVAIL_KEX=""
if command -v ssh >/dev/null 2>&1; then
  AVAIL_KEX="$(ssh -Q kex 2>/dev/null || true)"
fi
if [ -z "$AVAIL_KEX" ]; then
  mkdir -p /run/sshd && chmod 0755 /run/sshd
  AVAIL_KEX="$(sshd -T 2>/dev/null | awk 'tolower($1)=="kexalgorithms"{gsub(",","\n",$2); print $2}')"
fi

PQ_LIST=""
for alg in mlkem768x25519-sha256 sntrup761x25519-sha512 sntrup761x25519-sha512@openssh.com; do
  if printf '%s\n' "$AVAIL_KEX" | grep -qx "$alg"; then
    PQ_LIST="${PQ_LIST:+$PQ_LIST,}$alg"
  fi
done

if [ -z "$PQ_LIST" ]; then
  echo "$LABEL: SKIP (no hybrid PQ KEX supported)"
  exit 0
fi

# Generate ML-DSA-44+Ed25519 host key if supported (OpenSSH >=10.6) and missing
if command -v ssh >/dev/null 2>&1 && ssh -Q key 2>/dev/null | grep -qx 'ssh-mldsa44-ed25519'; then
  if [ ! -f /etc/ssh/ssh_host_mldsa44_ed25519_key ]; then
    ssh-keygen -q -t mldsa44-ed25519 -N "" -f /etc/ssh/ssh_host_mldsa44_ed25519_key
    chmod 600 /etc/ssh/ssh_host_mldsa44_ed25519_key
    chmod 644 /etc/ssh/ssh_host_mldsa44_ed25519_key.pub
  fi
fi

# Generate NIST P-384 host key if missing
if [ ! -f /etc/ssh/ssh_host_ecdsa384_key ]; then
  ssh-keygen -q -t ecdsa -b 384 -N "" -f /etc/ssh/ssh_host_ecdsa384_key
  chmod 600 /etc/ssh/ssh_host_ecdsa384_key
  chmod 644 /etc/ssh/ssh_host_ecdsa384_key.pub
fi

mkdir -p /etc/ssh/sshd_config.d
MAIN_CONF="/etc/ssh/sshd_config"
MAIN_BACKUP=""
if ! grep -Eq '^[[:space:]]*Include[[:space:]]+/etc/ssh/sshd_config\.d/\*\.conf' "$MAIN_CONF"; then
  MAIN_BACKUP="$(mktemp /etc/ssh/.sshd_config.bak.XXXXXX)"
  cp -a "$MAIN_CONF" "$MAIN_BACKUP"
  TMP_MAIN="$(mktemp /etc/ssh/.sshd_config.tmp.XXXXXX)"
  cp -a "$MAIN_CONF" "$TMP_MAIN"
  {
    printf 'Include /etc/ssh/sshd_config.d/*.conf\n\n'
    cat "$MAIN_BACKUP"
  } > "$TMP_MAIN"
  mv "$TMP_MAIN" "$MAIN_CONF"
fi

CONF="/etc/ssh/sshd_config.d/10-pqc.conf"
TMP_CONF="$(mktemp /etc/ssh/sshd_config.d/.10-pqc.conf.tmp.XXXXXX)"
{
  echo "# Managed by homelab IaC (infra/proxmox-ssh-keys/harden-ssh-pqc.sh)"
  echo "KexAlgorithms $PQ_LIST"
  if [ -f /etc/ssh/ssh_host_mldsa44_ed25519_key ]; then
    echo "HostKey /etc/ssh/ssh_host_mldsa44_ed25519_key"
  fi
  echo "HostKey /etc/ssh/ssh_host_ecdsa384_key"
  if [ -f /etc/ssh/ssh_host_ed25519_key ]; then
    echo "HostKey /etc/ssh/ssh_host_ed25519_key"
  fi
  if [ -f /etc/ssh/ssh_host_rsa_key ]; then
    echo "HostKey /etc/ssh/ssh_host_rsa_key"
  fi
} > "$TMP_CONF"
chmod 644 "$TMP_CONF"

CONF_BACKUP=""
if [ -f "$CONF" ]; then
  CONF_BACKUP="$(mktemp /etc/ssh/sshd_config.d/.10-pqc.bak.XXXXXX)"
  cp -a "$CONF" "$CONF_BACKUP"
fi
mv "$TMP_CONF" "$CONF"

mkdir -p /run/sshd && chmod 0755 /run/sshd
ERR_FILE="$(mktemp)"
if ! sshd -t 2>"$ERR_FILE"; then
  echo "$LABEL: ERROR sshd -t failed; rolling back" >&2
  cat "$ERR_FILE" >&2
  rm -f "$ERR_FILE"
  if [ -n "$CONF_BACKUP" ]; then
    mv "$CONF_BACKUP" "$CONF"
  else
    rm -f "$CONF"
  fi
  if [ -n "$MAIN_BACKUP" ]; then
    mv "$MAIN_BACKUP" "$MAIN_CONF"
  fi
  exit 1
fi
rm -f "$ERR_FILE"
[ -n "$CONF_BACKUP" ] && rm -f "$CONF_BACKUP"
[ -n "$MAIN_BACKUP" ] && rm -f "$MAIN_BACKUP"

# Restart listener cleanly (safe for active sessions; avoids SIGHUP/ssh.socket bind conflicts)
if command -v systemctl >/dev/null 2>&1; then
  systemctl daemon-reload 2>/dev/null || true
  if systemctl list-unit-files ssh.service 2>/dev/null | grep -q '^ssh\.service'; then
    systemctl restart ssh.service
  elif systemctl list-unit-files sshd.service 2>/dev/null | grep -q '^sshd\.service'; then
    systemctl restart sshd.service
  else
    echo "$LABEL: ERROR no ssh/sshd systemd unit found" >&2
    exit 1
  fi
elif command -v service >/dev/null 2>&1; then
  service ssh restart || service sshd restart
fi

mkdir -p /run/sshd && chmod 0755 /run/sshd
EFF_KEX="$(sshd -T 2>/dev/null | awk 'tolower($1)=="kexalgorithms"{print $2}' | head -n1)"
echo "$LABEL: OK kex=$EFF_KEX"
EOF

REMOTE_B64="$(printf '%s\n' "$REMOTE_HARDEN" | base64 -w0)"

for host in $HOSTS; do
  echo "=== Hardening Proxmox host $host + running CTs ==="
  ssh -o BatchMode=yes -o ConnectTimeout=5 "$host" "
    set -eu
    printf '%s' '$REMOTE_B64' | base64 -d | sh -s -- 'host:$host'
    for vmid in \$(pct list | awk '\$2==\"running\"{print \$1}'); do
      printf '%s' '$REMOTE_B64' | base64 -d | pct exec \$vmid -- sh -s -- '$host:CT'\${vmid}
    done
  "
done

for target in $EXTRA_VM_TARGETS; do
  echo "=== Hardening VM $target ==="
  printf '%s' "$REMOTE_B64" | ssh -o BatchMode=yes -o ConnectTimeout=5 "$target" "set -eu; base64 -d | sudo sh -s -- 'vm:$target'"
done

if [[ -n "$PIKVM_TARGET" ]]; then
  echo "=== Hardening PiKVM $PIKVM_TARGET ==="
  printf '%s' "$REMOTE_B64" | ssh -o BatchMode=yes -o ConnectTimeout=5 "$PIKVM_TARGET" "
    set -eu
    rw </dev/null
    trap 'sync; for _ in 1 2 3 4 5; do ro </dev/null >/dev/null 2>&1 && break; sleep 1; done' EXIT
    base64 -d | sh -s -- 'pikvm:$PIKVM_TARGET'
  "
fi
