#!/usr/bin/env bash
# Declarative Proxmox VE LXC provisioning for CT 155 (ai-llm-hub) on Urano (Intel Iris Xe Vulkan).
set -euo pipefail

pct create 155 local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst \
  --hostname ai-llm-hub \
  --cores 6 \
  --memory 10240 \
  --swap 512 \
  --rootfs nvme-pool:40 \
  --net0 name=eth0,bridge=vmbr0,gw=192.168.1.1,ip=192.168.1.91/24 \
  --nameserver 192.168.1.53 \
  --features nesting=1,keyctl=1 \
  --unprivileged 1 \
  --onboot 1 \
  --startup order=4 \
  --dev0 /dev/dri/renderD128,gid=104,mode=0666

pct start 155
