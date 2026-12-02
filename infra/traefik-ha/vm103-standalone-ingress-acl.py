#!/usr/bin/python3
import fcntl
_LOCK_FH = open('/run/homelab-standalone-ingress-acl.lock', 'w')
fcntl.flock(_LOCK_FH, fcntl.LOCK_EX)
import subprocess,json
ports=[18080, 18081, 18083, 18084, 18085, 18086, 18087, 18088, 18089, 18090, 18091, 18092, 18093, 18094, 18095, 18096, 18097, 18098, 18099, 18102, 18104, 18105, 18106, 18107, 18108, 18111, 18114, 18116]
p=subprocess.run(['nft','-j','list','chain','ip','filter','DOCKER-USER'],capture_output=True,check=True);d=json.loads(p.stdout);lines=[]
for x in d['nftables']:
 r=x.get('rule',{})
 if r.get('comment')=='standalone-ingress-ct148':lines.append('delete rule ip filter DOCKER-USER handle '+str(r['handle']))
lines.append('insert rule ip filter DOCKER-USER ip saddr { 192.168.1.96, 192.168.1.98 } meta l4proto tcp ct direction original ct original ip daddr 192.168.1.92 ct original proto-dst { '+', '.join(map(str,ports))+' } counter accept comment "standalone-ingress-ct148"')
spec='\n'.join(lines)+'\n';subprocess.run(['nft','-c','-f','-'],input=spec,text=True,check=True);subprocess.run(['nft','-f','-'],input=spec,text=True,check=True)
a=json.loads(subprocess.check_output(['nft','-j','list','chain','ip','filter','DOCKER-USER']));assert sum(x.get('rule',{}).get('comment')=='standalone-ingress-ct148' for x in a['nftables'])==1
