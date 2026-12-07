#!/usr/bin/env python3
"""Read-only monitoring. Only stdout JSON: no webhook/SMTP/ntfy transport."""
import argparse
import json
import pathlib
import subprocess
import time


def evaluate(sample, now):
    alerts = []
    def add(key, action, critical=False):
        alerts.append({'id': key, 'severity': 'critical' if critical else 'warning', 'action': action})
    for pool in sample.get('thin', []):
        usage = max(pool['data'], pool['metadata'])
        if usage >= 80:
            add('thin:' + pool['pool'], 'Review thin-pool data/metadata; do not delete guest disks', usage >= 90)
    for pool in sample.get('zfs', []):
        if pool['health'] != 'ONLINE' or pool['capacity'] >= 80:
            add('zfs:' + pool['pool'], 'Inspect zpool status and capacity; do not offline disks automatically', pool['health'] != 'ONLINE' or pool['capacity'] >= 90)
    for disk in sample.get('disks', []):
        if not disk['healthy']:
            add('disk:' + disk['device'], 'Inspect SMART health; schedule replacement, no automatic repair', True)
    backup = sample.get('backups')
    if backup is not None:
        last = backup.get('last_success')
        if backup.get('latest_failed') or last is None or now - last > 129600:
            add('backup', 'Inspect latest node-wide vzdump task and last successful task (>36h or unknown); verify storage and guest coverage', last is None or now - last > 172800)
    for vmid, item in sample.get('backups_by_guest', {}).items():
        if item['last_success'] is None or now - item['last_success'] > 129600:
            add('backup:PBS-Truenas:' + vmid, 'Inspect PBS-Truenas snapshot age for guest ' + vmid + '; verify restore', item['last_success'] is None or now - item['last_success'] > 172800)
    if sample.get('local_backup_failed'):
        add('backup-job:PBS-Truenas', 'Inspect latest PBS-Truenas vzdump failure; Oracle jobs deliberately excluded')
    for cert in sample.get('certificates', []):
        if not cert['valid'] or cert['days'] < 21:
            add('certificate:' + cert['host'], 'Inspect served certificate and sanitized ACME errors; do not force renewal', not cert['valid'] or cert['days'] < 7)
    if sample.get('acme_errors', 0):
        add('acme', 'Inspect sanitized ACME errors in the bounded observation window; do not force renewal')
    for error in sorted(set(sample.get('errors', []))):
        add('collection:' + error, 'Read-only collector failed or data unavailable; inspect source before trusting coverage')
    return alerts


# Fixed commands, no shell interpolation from remote output. No task logs or credentials copied.
REMOTE = r'''
import json,subprocess,time
out={'thin':[], 'zfs':[], 'disks':[], 'errors':[]}
def run(args):
 p=subprocess.run(args,capture_output=True,text=True,timeout=45)
 if p.returncode: raise RuntimeError('source unavailable')
 return p.stdout
try:
 for row in json.loads(run(['lvs','--reportformat','json','-o','vg_name,lv_name,lv_attr,data_percent,metadata_percent']))['report'][0]['lv']:
  if row['lv_attr'].startswith('t'):
   out['thin'].append({'pool':row['vg_name']+'/'+row['lv_name'],'data':float(row['data_percent']),'metadata':float(row['metadata_percent'])})
except Exception: out['errors'].append('lvs')
try:
 for line in run(['zpool','list','-H','-o','name,health,capacity']).splitlines():
  name,health,cap=line.split()
  out['zfs'].append({'pool':name,'health':health,'capacity':float(cap.rstrip('%'))})
except Exception: out['errors'].append('zfs')
try:
 disks=json.loads(run(['lsblk','-J','-d','-o','NAME,TYPE']))['blockdevices']
 for disk in disks:
  if disk['type']!='disk': continue
  device='/dev/'+disk['name']
  # smartctl health bit must be parsed even when smartctl returns nonzero.
  p=subprocess.run(['smartctl','-H','-j',device],capture_output=True,text=True,timeout=30)
  try: healthy=json.loads(p.stdout)['smart_status']['passed']
  except Exception:
   out['errors'].append('smart:'+device); continue
  out['disks'].append({'device':device,'healthy':healthy})
except Exception: out['errors'].append('smart')
try:
 node=run(['hostname']).strip()
 tasks=json.loads(run(['pvesh','get','/nodes/'+node+'/tasks','--typefilter','vzdump','--limit','1000','--output-format','json']))
 # Old Oracle job failures remain visible: no offsite configuration or retry performed.
 done=sorted((t for t in tasks if t.get('endtime')),key=lambda t:t['endtime'],reverse=True)
 good=[t['endtime'] for t in done if t.get('status')=='OK']
 out['backups']={'last_success':max(good) if good else None,'latest_failed':bool(done and done[0].get('status')!='OK'),'completed_tasks':len(done)}
except Exception: out['errors'].append('vzdump')
print(json.dumps(out))
'''


def backup_samples(rows, expected):
    return {str(vmid): {'last_success': max((r['ctime'] for r in rows if int(r.get('vmid', -1)) == int(vmid)), default=None), 'latest_failed': False} for vmid in expected}


def collect(config):
    result = {}
    for host in config['nodes']:
        try:
            p = subprocess.run(['ssh', '-F', '/dev/null', '-i', str(pathlib.Path(config['ssh_key']).expanduser()), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host, 'python3', '-'], input=REMOTE, capture_output=True, text=True, timeout=180, check=True)
            result[host] = json.loads(p.stdout)
        except (subprocess.SubprocessError, ValueError, OSError):
            result[host] = {'errors': ['ssh-or-collector']}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=pathlib.Path)
    parser.add_argument('--fixture', type=pathlib.Path)
    parser.add_argument('--snapshot', type=pathlib.Path)
    args = parser.parse_args()
    if bool(args.config) == bool(args.fixture):
        parser.error('choose exactly one of --config or --fixture')
    samples = json.loads(args.fixture.read_text()) if args.fixture else collect(json.loads(args.config.read_text()))
    now = time.time()
    if args.snapshot:
        args.snapshot.write_text(json.dumps({'observed_at':now,'samples':samples},indent=2)+'\n')
    output = {'mode':'dry-run-json-only','observed_at':now,'nodes':{node:evaluate(sample,now) for node,sample in samples.items()}}
    print(json.dumps(output,indent=2))
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
