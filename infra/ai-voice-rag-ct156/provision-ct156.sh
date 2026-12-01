#!/usr/bin/env bash
# Declarative Proxmox VE LXC provisioning for CT 156 (ai-voice-rag) on Jupiter (Intel UHD 630 Vulkan).
set -euo pipefail

pct create 156 local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst \
  --hostname ai-voice-rag \
  --cores 6 \
  --memory 12288 \
  --swap 1024 \
  --rootfs local-lvm:32 \
  --net0 name=eth0,bridge=vmbr0,gw=192.168.1.1,ip=192.168.1.90/24 \
  --nameserver 192.168.1.53 \
  --features nesting=1,keyctl=1 \
  --unprivileged 1 \
  --onboot 1 \
  --startup order=4 \
  --dev0 /dev/dri/renderD128,gid=104,mode=0666

pct start 156
