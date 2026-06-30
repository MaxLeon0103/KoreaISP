#!/usr/bin/env python3
import base64, csv, json, os, random, re, signal, subprocess, sys, time, urllib.request
from pathlib import Path

BASE=Path('/root/kr-vpn')
CFG=BASE/'configs'; LOG=BASE/'logs'; STATE=BASE/'state'
XRAY='/usr/local/x-ui/bin/xray-linux-arm64'
SLOTS={
 'A': {'ns':'krA','host_port':1080,'ns_port':1080,'veth_host':'veth-krA0','veth_ns':'veth-krA1','host_ip':'10.210.1.1','ns_ip':'10.210.1.2'},
 'B': {'ns':'krB','host_port':1090,'ns_port':1090,'veth_host':'veth-krB0','veth_ns':'veth-krB1','host_ip':'10.210.2.1','ns_ip':'10.210.2.2'},
}
VPNGATE='https://www.vpngate.net/api/iphone/'
AUTH=CFG/'auth.txt'

def sh(cmd, check=True, timeout=60):
    return subprocess.run(cmd, shell=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, check=check).stdout

def ensure_dirs():
    for p in [CFG,LOG,STATE]: p.mkdir(parents=True, exist_ok=True)
    AUTH.write_text('vpn\nvpn\n')

def fetch_candidates(limit=80):
    data=urllib.request.urlopen(VPNGATE, timeout=15).read().decode('utf-8','ignore')
    lines=[]
    for line in data.splitlines():
        if not line or line.startswith('*') or line.startswith('#'): continue
        lines.append(line)
    out=[]
    reader=csv.reader(lines)
    for r in reader:
        if len(r)<15: continue
        try:
            country=r[6]; ip=r[1]; score=int(r[2] or 0); ping=int(r[3] or 9999); speed=int(r[4] or 0); b64=r[14]
        except Exception: continue
        if country!='KR' or not b64: continue
        out.append({'ip':ip,'score':score,'ping':ping,'speed':speed,'b64':b64,'host':r[0]})
    out.sort(key=lambda x:(-x['speed'], x['ping'], -x['score']))
    return out[:limit]

def ovpn_from_candidate(c):
    raw=base64.b64decode(c['b64'] + '===').decode('utf-8','ignore')
    raw=re.sub(r'^auth-user-pass.*$', 'auth-user-pass '+str(AUTH), raw, flags=re.M)
    if 'auth-user-pass' not in raw: raw+='\nauth-user-pass '+str(AUTH)+'\n'
    raw+='\nscript-security 0\nverb 3\nconnect-retry-max 2\nconnect-timeout 12\nresolv-retry infinite\nnobind\npersist-key\npersist-tun\npull-filter ignore "block-outside-dns"\n'
    return raw

def setup_ns(slot):
    s=SLOTS[slot]; ns=s['ns']
    sh(f'ip netns add {ns} 2>/dev/null || true', check=False)
    sh(f'ip link show {s["veth_host"]} >/dev/null 2>&1 || ip link add {s["veth_host"]} type veth peer name {s["veth_ns"]}', check=False)
    sh(f'ip link set {s["veth_ns"]} netns {ns} 2>/dev/null || true', check=False)
    sh(f'ip addr replace {s["host_ip"]}/24 dev {s["veth_host"]}', check=False)
    sh(f'ip link set {s["veth_host"]} up', check=False)
    sh(f'ip netns exec {ns} ip addr replace {s["ns_ip"]}/24 dev {s["veth_ns"]}', check=False)
    sh(f'ip netns exec {ns} ip link set lo up', check=False)
    sh(f'ip netns exec {ns} ip link set {s["veth_ns"]} up', check=False)
    sh(f'ip netns exec {ns} ip route replace default via {s["host_ip"]} dev {s["veth_ns"]}', check=False)

def xray_config(slot):
    s=SLOTS[slot]
    p=CFG/f'xray-{slot}.json'
    cfg={"log":{"loglevel":"warning"},"inbounds":[{"listen":s['ns_ip'],"port":s['ns_port'],"protocol":"socks","settings":{"udp":True,"auth":"noauth"},"tag":"socks-in"}],"outbounds":[{"protocol":"freedom","tag":"direct"}]}
    p.write_text(json.dumps(cfg,indent=2))
    return p

def pidfile(slot, name): return STATE/f'{slot}.{name}.pid'

def kill_pidfile(slot,name):
    pf=pidfile(slot,name)
    if pf.exists():
        try:
            pid=int(pf.read_text().strip()); os.kill(pid, signal.SIGTERM); time.sleep(1)
            try: os.kill(pid, signal.SIGKILL)
            except ProcessLookupError: pass
        except Exception: pass
        pf.unlink(missing_ok=True)

def start_slot(slot, ovpn_text, meta):
    ensure_dirs(); setup_ns(slot)
    for n in ['openvpn','xray','socat']: kill_pidfile(slot,n)
    s=SLOTS[slot]; ns=s['ns']
    ovpn=CFG/f'{slot}.ovpn'; ovpn.write_text(ovpn_text)
    xp=xray_config(slot)
    xo=open(LOG/f'xray-{slot}.log','ab'); oo=open(LOG/f'openvpn-{slot}.log','ab')
    x=subprocess.Popen(['ip','netns','exec',ns,XRAY,'-c',str(xp)], stdout=xo, stderr=xo)
    pidfile(slot,'xray').write_text(str(x.pid))
    time.sleep(1)
    o=subprocess.Popen(['ip','netns','exec',ns,'openvpn','--config',str(ovpn)], stdout=oo, stderr=oo)
    pidfile(slot,'openvpn').write_text(str(o.pid))
    time.sleep(18)
    so=open(LOG/f'socat-{slot}.log','ab')
    soc=subprocess.Popen(['socat',f'TCP-LISTEN:{s["host_port"]},bind=127.0.0.1,reuseaddr,fork',f'TCP:{s["ns_ip"]}:{s["ns_port"]}'], stdout=so, stderr=so)
    pidfile(slot,'socat').write_text(str(soc.pid))
    meta.update({'slot':slot,'ts':int(time.time())})
    (STATE/f'{slot}.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2))

def socks_ip(port, timeout=10):
    try:
        return sh(f'curl -4sS --socks5-hostname 127.0.0.1:{port} --max-time {timeout} https://api.ipify.org', check=False, timeout=timeout+3).strip()
    except Exception: return ''

def google204(port):
    try:
        return sh(f'curl -4sS -o /dev/null -w "%{{http_code}}" --socks5-hostname 127.0.0.1:{port} --max-time 10 https://www.google.com/generate_204', check=False, timeout=13).strip()
    except Exception: return '000'

def ip_meta(ip):
    if not ip: return {}
    try:
        txt=urllib.request.urlopen(f'http://ip-api.com/json/{ip}?fields=status,country,countryCode,regionName,city,isp,as,proxy,hosting,query', timeout=6).read().decode()
        return json.loads(txt)
    except Exception as e: return {'error':str(e)}

def deploy(slot, exclude_ips=None):
    exclude_ips=set(exclude_ips or [])
    cands=fetch_candidates(60)
    head=cands[:12]; random.shuffle(head); cands=head+cands[12:]
    last=[]
    for c in cands:
        if c['ip'] in exclude_ips: continue
        try:
            start_slot(slot, ovpn_from_candidate(c), {'entry_ip':c['ip'],'host':c['host'],'speed':c['speed'],'ping':c['ping']})
            port=SLOTS[slot]['host_port']
            ip=socks_ip(port); code=google204(port); meta=ip_meta(ip)
            ok=bool(ip and code=='204' and meta.get('countryCode')=='KR' and not meta.get('proxy') and not meta.get('hosting'))
            st=json.loads((STATE/f'{slot}.json').read_text())
            st.update({'final_ip':ip,'code204':code,'ip_meta':meta,'quality_ok':ok,'checked_ts':int(time.time())})
            (STATE/f'{slot}.json').write_text(json.dumps(st,ensure_ascii=False,indent=2))
            last.append({'entry':c['ip'],'final':ip,'code':code,'country':meta.get('countryCode'),'proxy':meta.get('proxy'),'hosting':meta.get('hosting')})
            if ok: return st
        except Exception as e:
            last.append({'entry':c.get('ip'),'error':str(e)})
            with (LOG/f'deploy-{slot}.log').open('a') as f:
                f.write(f'{time.time()} {c.get("ip")} ERR {e}\n')
    raise SystemExit(json.dumps({'error':f'no usable KR candidate for {slot}','last':last[-10:]}, ensure_ascii=False))

def status():
    res={}
    for slot,s in SLOTS.items():
        ip=socks_ip(s['host_port'],6); code=google204(s['host_port']) if ip else '000'; meta=ip_meta(ip) if ip else {}
        saved={}
        fp=STATE/f'{slot}.json'
        if fp.exists():
            try: saved=json.loads(fp.read_text())
            except Exception: pass
        res[slot]={'port':s['host_port'],'ip':ip,'code204':code,'meta':meta,'saved':saved}
    print(json.dumps(res,ensure_ascii=False,indent=2))

if __name__=='__main__':
    ensure_dirs()
    cmd=sys.argv[1] if len(sys.argv)>1 else 'status'
    if cmd=='deploy':
        slot=sys.argv[2]
        exclude=sys.argv[3:]
        print(json.dumps(deploy(slot, exclude), ensure_ascii=False, indent=2))
    elif cmd=='status': status()
    elif cmd=='fetch': print(json.dumps(fetch_candidates(int(sys.argv[2]) if len(sys.argv)>2 else 10), ensure_ascii=False, indent=2))
    elif cmd=='setup':
        for sl in SLOTS: setup_ns(sl)
    elif cmd=='stop':
        for sl in (sys.argv[2:] or SLOTS.keys()):
            for n in ['openvpn','xray','socat']: kill_pidfile(sl,n)
    else: raise SystemExit('usage: deploy A|B / status / fetch / setup / stop')
