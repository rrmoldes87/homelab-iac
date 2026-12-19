#!/usr/bin/env python3
"""Declarative, idempotent TrueNAS 27.0.0 Phase 1 hardening via pinned WSS JSON-RPC 2.0.
- Prunes retired Talos IPs (192.168.1.202-207 inside DHCP pool) from NFS exports
- Restricts each NFS export to its verified active clients
- Disables unused /mnt/Datos/Apps/nextcloud NFS export
- Disables SSH password authentication (verified key auth present on truenas_admin)
- Enables Web UI HTTP->HTTPS redirect
"""
import base64, hashlib, http.client, json, os, pathlib, ssl, struct, sys, time

HOME = pathlib.Path('/home/<TU_USUARIO>')
PRIVATE = HOME / '.config/homelab-monitoring'
KEY_FILE = HOME / '.config/homelab-credentials/truenas-api-key'
PIN_FILE = PRIVATE / 'truenas.sha256'
BACKUP_FILE = PRIVATE / 'truenas-phase1-backup-20261219.json'
TRUENAS_IP = '192.168.1.157'

DESIRED_NFS = {
    '/mnt/Datos/Apps/immich': {
        'hosts': ['192.168.1.200', '192.168.1.210', '192.168.1.220', '192.168.1.221'],
        'enabled': True,
    },
    '/mnt/Datos/Backups': {
        'hosts': ['192.168.1.176', '192.168.1.210'],
        'enabled': True,
    },
    '/mnt/Datos/Apps/docker': {
        'hosts': ['192.168.1.92', '192.168.1.210'],
        'enabled': True,
    },
    '/mnt/Datos/Apps/nextcloud': {
        'hosts': ['192.168.1.220', '192.168.1.221'],
        'enabled': False,
    },
}


class TrueNASWS:
    def __init__(self, host=TRUENAS_IP, timeout=20):
        self.host = host
        self.timeout = timeout
        self.conn = None
        self.buf = bytearray()
        self.req_id = 0

    def __enter__(self):
        self.conn = http.client.HTTPSConnection(
            self.host, timeout=self.timeout, context=ssl._create_unverified_context()
        )
        self.conn.connect()
        actual = hashlib.sha256(self.conn.sock.getpeercert(binary_form=True)).hexdigest()
        if actual != PIN_FILE.read_text().strip().lower():
            self.conn.close()
            raise ValueError('TLS pin mismatch')
        ws_key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f'GET /api/current HTTP/1.1\r\nHost: {self.host}\r\n'
            f'Upgrade: websocket\r\nConnection: Upgrade\r\n'
            f'Sec-WebSocket-Key: {ws_key}\r\nSec-WebSocket-Version: 13\r\n\r\n'
        )
        self.conn.sock.sendall(req.encode())
        while b'\r\n\r\n' not in self.buf:
            chunk = self.conn.sock.recv(4096)
            if not chunk or len(self.buf) > 65536:
                raise ValueError('WS handshake failed')
            self.buf.extend(chunk)
        sep = self.buf.index(b'\r\n\r\n')
        raw_hdr = bytes(self.buf[:sep])
        del self.buf[:sep + 4]
        lines = raw_hdr.decode('latin1').split('\r\n')
        expected = base64.b64encode(
            hashlib.sha1((ws_key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()
        ).decode()
        hdrs = {k.lower(): v.strip() for k, v in (l.split(':', 1) for l in lines[1:] if ':' in l)}
        if lines[0].split(' ', 2)[1:2] != ['101'] or hdrs.get('sec-websocket-accept') != expected:
            raise ValueError('WS handshake rejected')
        if self.call('auth.login_with_api_key', [KEY_FILE.read_text().strip()]) is not True:
            raise ValueError('TrueNAS auth failed')
        return self

    def __exit__(self, *args):
        try:
            self._send(b'', 0x8)
        except Exception:
            pass
        if self.conn:
            self.conn.close()

    def _send(self, payload, opcode=0x1):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        mask = os.urandom(4)
        ln = len(data)
        hdr = bytearray([0x80 | opcode])
        if ln < 126:
            hdr.append(0x80 | ln)
        elif ln < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack('!H', ln)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack('!Q', ln)
        self.conn.sock.sendall(bytes(hdr) + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.conn.sock.recv(65536)
            if not chunk:
                raise ValueError('WS closed')
            self.buf.extend(chunk)
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def _recv_json(self):
        chunks = []
        in_msg = False
        for _ in range(1024):
            b1, b2 = self._recv_exact(2)
            fin = bool(b1 & 0x80)
            op = b1 & 0x0f
            masked = bool(b2 & 0x80)
            ln = b2 & 0x7f
            if ln == 126:
                ln = struct.unpack('!H', self._recv_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack('!Q', self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b''
            payload = self._recv_exact(ln)
            if masked:
                payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
            if op == 0x9:
                self._send(payload, 0xa)
                continue
            if op == 0xa:
                continue
            if op == 0x8:
                raise ValueError('WS closed')
            if op in (0x1, 0x2):
                chunks = [payload]
                in_msg = True
            elif op == 0x0 and in_msg:
                chunks.append(payload)
            if fin and in_msg:
                return json.loads(b''.join(chunks))
        raise ValueError('WS frame limit exceeded')

    def call(self, method, params=None):
        self.req_id += 1
        rid = self.req_id
        self._send({'jsonrpc': '2.0', 'id': rid, 'method': method, 'params': params or []})
        for _ in range(64):
            msg = self._recv_json()
            if isinstance(msg, dict) and msg.get('id') == rid:
                if msg.get('error') is not None:
                    raise RuntimeError(f'{method} failed: {msg["error"]}')
                return msg.get('result')
        raise ValueError(f'Missing RPC response for {method}')


def main():
    dry_run = '--dry-run' in sys.argv
    with TrueNASWS() as tn:
        nfs = tn.call('sharing.nfs.query')
        ssh_cfg = tn.call('ssh.config')
        gen_cfg = tn.call('system.general.config')
        users = tn.call('user.query')

        admin_has_key = any(u.get('username') == 'truenas_admin' and bool(u.get('sshpubkey')) for u in users)
        if not admin_has_key:
            raise RuntimeError('Refusing to disable passwordauth: truenas_admin has no sshpubkey')

        if not BACKUP_FILE.exists() and not dry_run:
            backup = {
                'captured_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'nfs': nfs,
                'ssh': ssh_cfg,
                'ui_httpsredirect': gen_cfg.get('ui_httpsredirect'),
            }
            fd = os.open(BACKUP_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w') as f:
                json.dump(backup, f, indent=2)

        changes = []
        for share in nfs:
            path = share['path']
            if path not in DESIRED_NFS:
                continue
            target = DESIRED_NFS[path]
            if sorted(share.get('hosts') or []) != sorted(target['hosts']) or share.get('enabled') != target['enabled']:
                changes.append(('nfs', share['id'], path, share.get('hosts'), target['hosts'], share.get('enabled'), target['enabled']))
                if not dry_run:
                    tn.call('sharing.nfs.update', [share['id'], {'hosts': target['hosts'], 'enabled': target['enabled']}])

        if ssh_cfg.get('passwordauth') is not False:
            changes.append(('ssh.passwordauth', ssh_cfg.get('passwordauth'), False))
            if not dry_run:
                tn.call('ssh.update', [{'passwordauth': False}])

        if gen_cfg.get('ui_httpsredirect') is not True:
            changes.append(('system.general.ui_httpsredirect', gen_cfg.get('ui_httpsredirect'), True))
            if not dry_run:
                tn.call('system.general.update', [{'ui_httpsredirect': True}])

        # Readback verification
        after_nfs = tn.call('sharing.nfs.query')
        after_ssh = tn.call('ssh.config')
        after_gen = tn.call('system.general.config')

        print(json.dumps({
            'dry_run': dry_run,
            'changes_applied': len(changes),
            'changes': changes,
            'after_nfs': [{'id': s['id'], 'path': s['path'], 'enabled': s['enabled'], 'hosts': s['hosts']} for s in after_nfs],
            'after_ssh_passwordauth': after_ssh.get('passwordauth'),
            'after_ui_httpsredirect': after_gen.get('ui_httpsredirect'),
        }, indent=2))


if __name__ == '__main__':
    main()
