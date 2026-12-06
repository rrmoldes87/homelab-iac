#!/usr/bin/env bash
# Declarative idempotent Proxmox inter-node SSH upgrade to ML-DSA-44+Ed25519 (OpenSSH >=10.6).
# Generates /root/.ssh/id_mldsa44_ed25519 on each cluster node, authorizes all node keys in
# /etc/pve/priv/authorized_keys, refreshes inter-node known_hosts with ML-DSA-44 host keys,
# and configures /root/.ssh/config to prefer ML-DSA-44 (retaining id_rsa for pvecm compat).
set -euo pipefail

HOSTS="${PROXMOX_HOSTS:-jupiter saturno urano}"
NODE_IPS="${PROXMOX_NODE_IPS:-192.168.1.200 192.168.1.210 192.168.1.220 192.168.1.221}"

PUBS=""
for host in $HOSTS; do
  pub="$(ssh -o BatchMode=yes -o ConnectTimeout=5 "$host" "
    set -eu
    if ! ssh -Q key 2>/dev/null | grep -qx 'ssh-mldsa44-ed25519'; then
      echo 'ERROR: $host does not support ssh-mldsa44-ed25519' >&2
      exit 1
    fi
    if [ ! -f /root/.ssh/id_mldsa44_ed25519 ]; then
      ssh-keygen -q -t mldsa44-ed25519 -N '' -C 'root@${host}-mldsa44' -f /root/.ssh/id_mldsa44_ed25519
      chmod 600 /root/.ssh/id_mldsa44_ed25519
      chmod 644 /root/.ssh/id_mldsa44_ed25519.pub
    fi
    cat /root/.ssh/id_mldsa44_ed25519.pub
  ")"
  PUBS="${PUBS}${pub}"$'\n'
done

PUBS_B64="$(printf '%s' "$PUBS" | base64 -w0)"
FIRST_HOST="${HOSTS%% *}"

echo "=== Authorizing node ML-DSA-44 keys in /etc/pve/priv/authorized_keys via $FIRST_HOST ==="
printf '%s' "$PUBS_B64" | ssh -o BatchMode=yes -o ConnectTimeout=5 "$FIRST_HOST" "
  set -eu
  base64 -d | while IFS= read -r line; do
    [ -z \"\$line\" ] && continue
    body=\$(printf '%s' \"\$line\" | awk '{print \$2}')
    if ! grep -qF -- \"\$body\" /root/.ssh/authorized_keys; then
      printf '%s\n' \"\$line\" >> /root/.ssh/authorized_keys
      echo \"ADDED: \$(printf '%s' \"\$line\" | awk '{print \$3}')\"
    else
      echo \"OK: \$(printf '%s' \"\$line\" | awk '{print \$3}')\"
    fi
  done
"

for host in $HOSTS; do
  echo "=== Configuring /root/.ssh/config & known_hosts on $host ==="
  ssh -o BatchMode=yes -o ConnectTimeout=5 "$host" "
    set -eu
    umask 077
    cat >/root/.ssh/config <<'CFG'
# Managed by homelab IaC (infra/proxmox-ssh-keys/rotate-proxmox-internode-mldsa.sh)
Host $NODE_IPS
    IdentityFile ~/.ssh/id_mldsa44_ed25519
    IdentityFile ~/.ssh/id_rsa
    KexAlgorithms mlkem768x25519-sha256,sntrup761x25519-sha512
    HostKeyAlgorithms ssh-mldsa44-ed25519,ecdsa-sha2-nistp384,ssh-ed25519,rsa-sha2-512,rsa-sha2-256
CFG
    chmod 600 /root/.ssh/config
    touch /root/.ssh/known_hosts && chmod 644 /root/.ssh/known_hosts
    for ip in $NODE_IPS; do
      scanned=\$(ssh-keyscan -T 3 -t mldsa44-ed25519,ecdsa,ed25519,rsa \"\$ip\" 2>/dev/null || true)
      if [ -n \"\$scanned\" ]; then
        ssh-keygen -R \"\$ip\" >/dev/null 2>&1 || true
        printf '%s\n' \"\$scanned\" >> /root/.ssh/known_hosts
      fi
    done
    echo \"$host: config & known_hosts OK\"
  "
done
