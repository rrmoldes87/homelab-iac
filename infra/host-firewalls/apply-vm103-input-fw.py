#!/usr/bin/env python3
"""Declarative, idempotent VM 103 host-INPUT hardening via dedicated nftables table.
Does NOT touch Docker's ip filter / DOCKER-USER or Forgejo CI fence tables.
Restricts SSH (:22) on VM 103 to admin workstations, CT 142/143, Tailscale and PVE nodes.
"""
import pathlib, subprocess, sys

NFT_PATH = pathlib.Path('/etc/nftables.d/homelab-vm103-input.nft')
UNIT_PATH = pathlib.Path('/etc/systemd/system/homelab-vm103-input-fw.service')

NFT_CONF = """table inet homelab_vm103_input
delete table inet homelab_vm103_input

table inet homelab_vm103_input {
    set admin_v4 {
        type ipv4_addr
        flags interval
        elements = {
            127.0.0.1,
            192.168.1.75,
            192.168.1.77,
            192.168.1.78,
            192.168.1.143,
            192.168.1.150,
            192.168.1.152,
            192.168.1.155,
            192.168.1.156,
            192.168.1.200,
            192.168.1.210,
            192.168.1.220,
            192.168.1.221,
            100.64.0.0/10
        }
    }

    chain input {
        type filter hook input priority 0; policy accept;
        ct state established,related accept
        iifname "lo" accept
        tcp dport 22 ip saddr @admin_v4 accept
        tcp dport 22 counter drop comment "vm103-ssh-lan-drop"
    }
}
"""

UNIT_CONF = """[Unit]
Description=Homelab VM103 host SSH input restriction (nftables)
After=network-pre.target nftables.service
Before=network.target ssh.service sshd.service
Wants=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStartPre=/usr/sbin/nft add table inet homelab_vm103_input
ExecStart=/usr/sbin/nft -f /etc/nftables.d/homelab-vm103-input.nft
ExecReload=/usr/sbin/nft add table inet homelab_vm103_input
ExecReload=/usr/sbin/nft -f /etc/nftables.d/homelab-vm103-input.nft
ExecStop=/usr/sbin/nft delete table inet homelab_vm103_input

[Install]
WantedBy=multi-user.target
"""


def main():
    dry_run = '--dry-run' in sys.argv
    if dry_run:
        test_conf = NFT_CONF.replace('delete table inet homelab_vm103_input\n', '')
        subprocess.run(['nft', '-c', '-f', '-'], input=test_conf, text=True, check=True)
        print('DRY_RUN_NFT_OK')
        return

    # Validate before writing files
    test_conf = NFT_CONF.replace('delete table inet homelab_vm103_input\n', '')
    subprocess.run(['nft', '-c', '-f', '-'], input=test_conf, text=True, check=True)

    NFT_PATH.parent.mkdir(parents=True, exist_ok=True)
    NFT_PATH.write_text(NFT_CONF)
    UNIT_PATH.write_text(UNIT_CONF)
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', 'enable', '--now', 'homelab-vm103-input-fw.service'], check=True)
    subprocess.run(['systemctl', 'restart', 'homelab-vm103-input-fw.service'], check=True)
    status = subprocess.check_output(['systemctl', 'is-active', 'homelab-vm103-input-fw.service'], text=True).strip()
    out = subprocess.check_output(['nft', 'list', 'table', 'inet', 'homelab_vm103_input'], text=True)
    print(f'SERVICE={status}\n{out}')


if __name__ == '__main__':
    main()
