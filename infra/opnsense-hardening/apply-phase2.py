#!/usr/bin/env python3
"""Declarative, idempotent OPNsense Phase 2 hardening via pinned HTTPS API.
- Verifies exact rule identity before disabling WireGuard WAN inbound pass rule (UDP 51820)
- Enables Suricata syslog_eve=1 (EVE JSON alerts to syslog/VictoriaLogs)
- Enables Unbound dnssec=1
- Validates OPNsense HTTP-200 failure payloads and diffs sibling settings after update
"""
import base64, hashlib, hmac, http.client, json, os, pathlib, ssl, sys, time

HOME = pathlib.Path('/home/<TU_USUARIO>')
PRIVATE = HOME / '.config/homelab-monitoring'
CRED_FILE = HOME / '.config/homelab-credentials/opnsense-api.env'
PIN_FILE = PRIVATE / 'opnsense.sha256'
BACKUP_FILE = PRIVATE / 'opnsense-phase2-backup-20261219.json'
OPN_HOST = '192.168.1.1'
WG_WAN_RULE_UUID = 'f5b595e3-3d75-4cfb-87c6-69fb7b9e4e73'


def load_env(path):
    out = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.removeprefix('export ').split('=', 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def opn_call(method, path, body=None):
    e = load_env(CRED_FILE)
    pin = PIN_FILE.read_text().strip().lower()
    if len(pin) != 64:
        raise ValueError('Invalid OPNsense SHA-256 pin length')
    conn = http.client.HTTPSConnection(OPN_HOST, timeout=60, context=ssl._create_unverified_context())
    conn.connect()
    try:
        der = conn.sock.getpeercert(binary_form=True)
        if not der:
            raise ValueError('Missing OPNsense peer certificate')
        actual = hashlib.sha256(der).hexdigest()
        if not hmac.compare_digest(actual, pin):
            raise ValueError('OPNsense TLS pin mismatch')
        auth = base64.b64encode((e['key'] + ':' + e['secret']).encode()).decode()
        headers = {'Authorization': 'Basic ' + auth}
        payload = None
        if body is not None:
            headers['Content-Type'] = 'application/json'
            payload = json.dumps(body)
        conn.request(method, path, body=payload, headers=headers)
        r = conn.getresponse()
        raw = r.read().decode('utf-8', 'replace')
        if r.status != 200:
            raise RuntimeError(f'{method} {path} -> HTTP {r.status}: {raw[:160]}')
        return json.loads(raw) if raw.strip() else {}
    finally:
        conn.close()


def assert_opn_ok(label, res):
    if not isinstance(res, dict):
        raise RuntimeError(f'{label}: unexpected response {res!r}')
    if str(res.get('result', '')).lower() == 'failed' or res.get('validations'):
        raise RuntimeError(f'{label} failed: {res}')


def selected_keys(field):
    if isinstance(field, dict):
        return [k.lower() for k, v in field.items() if isinstance(v, dict) and str(v.get('selected', '0')) == '1']
    return [str(field).lower()] if field else []


def verify_wg_wan_rule(rule):
    if not isinstance(rule, dict) or 'enabled' not in rule:
        raise RuntimeError('WireGuard WAN rule not found or malformed')
    ifaces = selected_keys(rule.get('interface'))
    protos = selected_keys(rule.get('protocol'))
    acts = selected_keys(rule.get('action'))
    dport = str(rule.get('destination_port', '')).strip()
    if 'wan' not in ifaces or 'udp' not in protos or 'pass' not in acts or dport != '51820':
        raise RuntimeError(f'Refusing to toggle unexpected rule: ifaces={ifaces} protos={protos} acts={acts} dport={dport}')


def main():
    dry_run = '--dry-run' in sys.argv
    wg_rule = opn_call('GET', f'/api/firewall/filter/getRule/{WG_WAN_RULE_UUID}')
    rule_obj = wg_rule.get('rule')
    verify_wg_wan_rule(rule_obj)

    ids_cfg = opn_call('GET', '/api/ids/settings/get')
    ids_before = dict(ids_cfg.get('ids', {}).get('general', {}))
    unbound_cfg = opn_call('GET', '/api/unbound/settings/get')
    ub_before = dict(unbound_cfg.get('unbound', {}).get('general', {}))

    if not BACKUP_FILE.exists() and not dry_run:
        backup = {
            'captured_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'wg_wan_rule': wg_rule,
            'ids_general': ids_before,
            'unbound_general': ub_before,
        }
        fd = os.open(BACKUP_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(backup, f, indent=2)

    actions = []
    # 1. Disable WireGuard WAN inbound rule
    if str(rule_obj.get('enabled')) != '0':
        actions.append('disable_wg_wan_rule')
        if not dry_run:
            res = opn_call('POST', f'/api/firewall/filter/toggleRule/{WG_WAN_RULE_UUID}/0', {})
            assert_opn_ok('wg_toggle', res)
            app = opn_call('POST', '/api/firewall/filter/apply', {})
            assert_opn_ok('fw_apply', app)
            actions.append({'wg_toggle': res, 'fw_apply': app})

    # 2. Enable Suricata syslog_eve=1
    if str(ids_before.get('syslog_eve')) != '1':
        actions.append('enable_suricata_syslog_eve')
        if not dry_run:
            res = opn_call('POST', '/api/ids/settings/set', {'ids': {'general': {'syslog_eve': '1'}}})
            assert_opn_ok('ids_set', res)
            rec = opn_call('POST', '/api/ids/service/reconfigure', {})
            assert_opn_ok('ids_reconf', rec)
            actions.append({'ids_set': res, 'ids_reconf': rec})

    # 3. Enable Unbound dnssec=1
    if str(ub_before.get('dnssec')) != '1':
        actions.append('enable_unbound_dnssec')
        if not dry_run:
            res = opn_call('POST', '/api/unbound/settings/set', {'unbound': {'general': {'dnssec': '1'}}})
            assert_opn_ok('unbound_set', res)
            rec = opn_call('POST', '/api/unbound/service/reconfigure', {})
            assert_opn_ok('unbound_reconf', rec)
            actions.append({'unbound_set': res, 'unbound_reconf': rec})

    # Readback & sibling diff verification
    after_wg = opn_call('GET', f'/api/firewall/filter/getRule/{WG_WAN_RULE_UUID}').get('rule', {})
    after_rules = opn_call('GET', '/api/firewall/filter/searchRule')['rows']
    wan_pass = [
        {'uuid': x.get('uuid'), 'port': x.get('destination_port'), 'd': x.get('description', '')[:50]}
        for x in after_rules
        if 'wan' in [p.strip().lower() for p in str(x.get('interface', '')).split(',')]
        and str(x.get('action', '')).lower() == 'pass'
        and str(x.get('enabled', '')) == '1'
    ]
    after_ids = opn_call('GET', '/api/ids/settings/get')['ids']['general']
    after_ub = opn_call('GET', '/api/unbound/settings/get')['unbound']['general']
    ids_changed_keys = sorted(k for k in set(ids_before) | set(after_ids) if ids_before.get(k) != after_ids.get(k))
    ub_changed_keys = sorted(k for k in set(ub_before) | set(after_ub) if ub_before.get(k) != after_ub.get(k))

    print(json.dumps({
        'dry_run': dry_run,
        'actions': actions,
        'wg_wan_rule_enabled': after_wg.get('enabled'),
        'wan_enabled_pass_rules': wan_pass,
        'suricata_enabled': after_ids.get('enabled'),
        'suricata_syslog_eve': after_ids.get('syslog_eve'),
        'ids_changed_keys': ids_changed_keys,
        'unbound_enabled': after_ub.get('enabled'),
        'unbound_dnssec': after_ub.get('dnssec'),
        'ub_changed_keys': ub_changed_keys,
    }, indent=2))


if __name__ == '__main__':
    main()
