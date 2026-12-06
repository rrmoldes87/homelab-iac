#!/usr/bin/env bash
# Declarative idempotent SSH public key sync for Proxmox nodes, running LXC CTs,
# VM 103 (compose-core), and PiKVM. Defaults to NIST P-384 (~/.ssh/id_ecdsa.pub).
# Stopped/isolated recovery CTs (e.g. CT 106, CT 149) are intentionally skipped.
# Usage:
#   ./sync-ct-ssh-keys.sh [path-to-pubkey]
#   PRUNE_PUBKEY_FILE=~/.ssh/id_ed25519.pub ./sync-ct-ssh-keys.sh ~/.ssh/id_ecdsa.pub
set -euo pipefail

PUBKEY_FILE="${1:-${SSH_PUBKEY_FILE:-$HOME/.ssh/id_ecdsa.pub}}"
PRUNE_PUBKEY_FILE="${PRUNE_PUBKEY_FILE:-}"
HOSTS="${PROXMOX_HOSTS:-jupiter saturno urano}"
EXTRA_USERS="${EXTRA_USERS:-<TU_USUARIO>}"
EXTRA_SSH_TARGETS="${EXTRA_SSH_TARGETS:-ubuntu@192.168.1.92}"
PIKVM_TARGET="${PIKVM_TARGET:-root@192.168.1.143}"
PIKVM_MLDSA_PUBKEY="${PIKVM_MLDSA_PUBKEY:-$HOME/.ssh/id_mldsa44_ed25519.pub}"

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

PRUNE_BODY=""
if [[ -n "$PRUNE_PUBKEY_FILE" ]]; then
  if [[ ! -r "$PRUNE_PUBKEY_FILE" ]]; then
    echo "ERROR: PRUNE_PUBKEY_FILE not readable: $PRUNE_PUBKEY_FILE" >&2
    exit 1
  fi
  PRUNE_BODY="$(awk '{print $2}' <<<"$(head -n1 "$PRUNE_PUBKEY_FILE")")"
  if [[ -z "$PRUNE_BODY" ]]; then
    echo "ERROR: invalid OpenSSH public key in $PRUNE_PUBKEY_FILE" >&2
    exit 1
  fi
  if [[ "$PRUNE_BODY" == "$KEY_BODY" ]]; then
    echo "ERROR: PRUNE_PUBKEY_FILE matches active PUBKEY_FILE; refusing to prune" >&2
    exit 1
  fi
fi

PUBKEY_B64="$(printf '%s' "$PUBKEY" | base64 -w0)"
KEY_BODY_B64="$(printf '%s' "$KEY_BODY" | base64 -w0)"
PRUNE_BODY_B64="$(printf '%s' "$PRUNE_BODY" | base64 -w0)"

# Self-contained POSIX sh helper; receives all key material via base64 args (zero quoting/injection issues)
read -r -d '' SYNC_HELPER <<'EOF' || true
set -eu
umask 077
LABEL="$1"
TARGET_USER="$2"
PUB_B64="$3"
BODY_B64="$4"
PRUNE_B64="${5:-}"
EXTRA_PUB_B64="${6:-}"
EXTRA_BODY_B64="${7:-}"

PUB="$(printf '%s' "$PUB_B64" | base64 -d)"
BODY="$(printf '%s' "$BODY_B64" | base64 -d)"
PRUNE=""
[ -n "$PRUNE_B64" ] && PRUNE="$(printf '%s' "$PRUNE_B64" | base64 -d)"
EXTRA_PUB=""
EXTRA_BODY=""
[ -n "$EXTRA_PUB_B64" ] && EXTRA_PUB="$(printf '%s' "$EXTRA_PUB_B64" | base64 -d)"
[ -n "$EXTRA_BODY_B64" ] && EXTRA_BODY="$(printf '%s' "$EXTRA_BODY_B64" | base64 -d)"

if ! id "$TARGET_USER" >/dev/null 2>&1; then
  exit 0
fi

HOME_DIR="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
SSH_DIR="$HOME_DIR/.ssh"
AUTH="$SSH_DIR/authorized_keys"

mkdir -p "$SSH_DIR" && chmod 700 "$SSH_DIR"
[ -e "$AUTH" ] || touch "$AUTH"
if [ ! -L "$AUTH" ]; then
  chmod 600 "$AUTH"
fi

if [ -n "$EXTRA_BODY" ]; then
  if command -v ssh >/dev/null 2>&1 && ssh -Q key 2>/dev/null | grep -qx 'ssh-mldsa44-ed25519'; then
    if ! grep -qF -- "$EXTRA_BODY" "$AUTH"; then
      printf '%s\n' "$EXTRA_PUB" >> "$AUTH"
      echo "$LABEL ($TARGET_USER): ML-DSA-44 ADDED"
    else
      echo "$LABEL ($TARGET_USER): ML-DSA-44 OK"
    fi
  fi
fi

if ! grep -qF -- "$BODY" "$AUTH"; then
  printf '%s\n' "$PUB" >> "$AUTH"
  echo "$LABEL ($TARGET_USER): P-384 ADDED"
else
  echo "$LABEL ($TARGET_USER): P-384 OK"
fi

if [ -n "$PRUNE" ] && grep -qF -- "$BODY" "$AUTH" && grep -qF -- "$PRUNE" "$AUTH"; then
  TMP_AUTH="$(mktemp "$SSH_DIR/.authorized_keys.tmp.XXXXXX")"
  chmod 600 "$TMP_AUTH"
  grep -vF -- "$PRUNE" "$AUTH" > "$TMP_AUTH" || true
  if [ ! -s "$TMP_AUTH" ] || ! grep -qF -- "$BODY" "$TMP_AUTH"; then
    rm -f "$TMP_AUTH"
    echo "$LABEL ($TARGET_USER): ERROR prune sanity check failed" >&2
    exit 1
  fi
  if [ -L "$AUTH" ]; then
    cat "$TMP_AUTH" > "$AUTH"
    rm -f "$TMP_AUTH"
  else
    mv "$TMP_AUTH" "$AUTH"
    chmod 600 "$AUTH"
  fi
  echo "$LABEL ($TARGET_USER): PRUNED old key"
fi

if [ "$(id -u)" -eq 0 ] && [ "$TARGET_USER" != "root" ]; then
  chown -R "$TARGET_USER:$TARGET_USER" "$SSH_DIR"
fi
EOF

HELPER_B64="$(printf '%s\n' "$SYNC_HELPER" | base64 -w0)"

MLDSA_PUB_B64=""
MLDSA_BODY_B64=""
if [[ -r "$PIKVM_MLDSA_PUBKEY" ]]; then
  MLDSA_PUB="$(head -n1 "$PIKVM_MLDSA_PUBKEY")"
  MLDSA_BODY="$(awk '{print $2}' <<<"$MLDSA_PUB")"
  MLDSA_PUB_B64="$(printf '%s' "$MLDSA_PUB" | base64 -w0)"
  MLDSA_BODY_B64="$(printf '%s' "$MLDSA_BODY" | base64 -w0)"
fi

# 1. Proxmox cluster hosts (shared /etc/pve/priv/authorized_keys)
FIRST_HOST="${HOSTS%% *}"
echo "=== Syncing Proxmox cluster authorized_keys via $FIRST_HOST ==="
printf '%s' "$HELPER_B64" | ssh -o BatchMode=yes -o ConnectTimeout=5 "$FIRST_HOST" \
  "set -eu; base64 -d | sh -s -- 'proxmox-cluster' 'root' '$PUBKEY_B64' '$KEY_BODY_B64' '$PRUNE_BODY_B64' '$MLDSA_PUB_B64' '$MLDSA_BODY_B64'"

# 2. All running LXC CTs across Proxmox hosts
for host in $HOSTS; do
  echo "=== Syncing running CTs on $host ==="
  ssh -o BatchMode=yes -o ConnectTimeout=5 "$host" "
    set -eu
    for vmid in \$(pct list | awk '\$2==\"running\"{print \$1}'); do
      printf '%s' '$HELPER_B64' | base64 -d | pct exec \$vmid -- sh -s -- \"$host:CT\${vmid}\" 'root' '$PUBKEY_B64' '$KEY_BODY_B64' '$PRUNE_BODY_B64' '$MLDSA_PUB_B64' '$MLDSA_BODY_B64'
      for u in $EXTRA_USERS; do
        printf '%s' '$HELPER_B64' | base64 -d | pct exec \$vmid -- sh -s -- \"$host:CT\${vmid}\" \"\$u\" '$PUBKEY_B64' '$KEY_BODY_B64' '$PRUNE_BODY_B64' '$MLDSA_PUB_B64' '$MLDSA_BODY_B64'
      done
    done
  "
done

# 3. Extra SSH-accessible VMs (e.g. VM 103 compose-core)
for target in $EXTRA_SSH_TARGETS; do
  echo "=== Syncing VM target $target ==="
  remote_user="${target%@*}"
  printf '%s' "$HELPER_B64" | ssh -o BatchMode=yes -o ConnectTimeout=5 "$target" \
    "set -eu; base64 -d | sh -s -- 'vm:$target' '$remote_user' '$PUBKEY_B64' '$KEY_BODY_B64' '$PRUNE_BODY_B64' '$MLDSA_PUB_B64' '$MLDSA_BODY_B64'"
done

# 4. PiKVM (read-only rootfs; installs ML-DSA-44 + P-384 if available)
if [[ -n "$PIKVM_TARGET" ]]; then
  echo "=== Syncing PiKVM $PIKVM_TARGET ==="
  printf '%s' "$HELPER_B64" | ssh -o BatchMode=yes -o ConnectTimeout=5 "$PIKVM_TARGET" "
    set -eu
    rw </dev/null
    trap 'sync; for _ in 1 2 3 4 5; do ro </dev/null >/dev/null 2>&1 && break; sleep 1; done' EXIT
    base64 -d | sh -s -- 'pikvm:$PIKVM_TARGET' 'root' '$PUBKEY_B64' '$KEY_BODY_B64' '$PRUNE_BODY_B64' '$MLDSA_PUB_B64' '$MLDSA_BODY_B64'
  "
fi
