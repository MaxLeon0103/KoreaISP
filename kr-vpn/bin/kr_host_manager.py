#!/usr/bin/env python3
import base64, csv, html, json, os, random, re, signal, subprocess, sys, time, urllib.parse, urllib.request
from pathlib import Path
sys.path.insert(0, '/root/kr-vpn')
try:
    import quality_config as qc
except Exception:
    qc = None
BASE=Path('/root/kr-vpn'); CFG=BASE/'configs'; LOG=BASE/'logs'; STATE=BASE/'state'
XRAY='/usr/local/x-ui/bin/xray-linux-arm64.real'
VPNGATE='https://www.vpngate.net/api/iphone/'
OMG_FULL_URLS=[
    'https://omgvpn.com/full/kr-south-korea-siheung-si-sk-broadband-co-ltd',
]
AUTH=CFG/'auth.txt'
SLOTS={'A':{'port':1080,'dev':'tunA','table':'101'},'B':{'port':1090,'dev':'tunB','table':'102'}}
IP_RE=re.compile(r'^(?:\d{1,3}\.){3}\d{1,3}$')

def sh(cmd, check=False, timeout=60):
    return subprocess.run(cmd, shell=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, check=check).stdout

def ensure():
    for p in (CFG,LOG,STATE): p.mkdir(parents=True, exist_ok=True)
    AUTH.write_text('vpn\nvpn\n')

def pidfile(slot,name): return STATE/f'{slot}.{name}.pid'

def kill(slot,name):
    pf=pidfile(slot,name)
    if pf.exists():
        try:
            pid=int(pf.read_text().strip())
            os.kill(pid, signal.SIGTERM); time.sleep(1)
            try: os.kill(pid, signal.SIGKILL)
            except ProcessLookupError: pass
        except Exception: pass
        pf.unlink(missing_ok=True)

def cleanup_slot(slot):
    s=SLOTS[slot]
    kill(slot,'xray'); kill(slot,'openvpn')
    ip=STATE/f'{slot}.tunip'
    if ip.exists():
        old=ip.read_text().strip()
        sh(f'ip rule del from {old} table {s["table"]} 2>/dev/null')
        ip.unlink(missing_ok=True)
    sh(f'ip route flush table {s["table"]} 2>/dev/null')
    sh(f'ip link del {s["dev"]} 2>/dev/null')

def fetch_vpngate_api(limit=80):
    data=urllib.request.urlopen(VPNGATE, timeout=15).read().decode('utf-8','ignore')
    rows=[]
    for line in data.splitlines():
        if not line or line.startswith('*') or line.startswith('#'): continue
        rows.append(line)
    out=[]
    for r in csv.reader(rows):
        if len(r)<15: continue
        try:
            if r[6]!='KR' or not r[14]: continue
            out.append({'ip':r[1],'host':r[0],'score':int(r[2] or 0),'ping':int(r[3] or 9999),'speed':int(r[4] or 0),'b64':r[14],'source':'vpngate_api'})
        except Exception: pass
    return out[:limit]

def _urlopen_text(url, timeout=18):
    req=urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0'})
    return urllib.request.urlopen(req, timeout=timeout).read().decode('utf-8','ignore')

def fetch_omg_full(limit=300):
    """Parse OMG full page into entrance candidates only. Does NOT download ovpn configs."""
    out=[]; seen=set()
    for page in OMG_FULL_URLS:
        try:
            txt=_urlopen_text(page, 20)
        except Exception as e:
            with (LOG/'fetch-omg.log').open('a') as f: f.write(f'{time.time()} page {page} ERR {e}\n')
            continue
        rows=[]
        m=re.search(r'let\s+array\s*=\s*\[(.*?)\];', txt, re.S)
        if m:
            try: rows=json.loads('['+m.group(1)+']')
            except Exception: rows=[]
        for row in rows:
            parts=str(row).strip().split('•')
            if len(parts) < 7: continue
            host=parts[1]; users=parts[2]; ping_s=parts[3]; ports=parts[4]; location=parts[5]; ip=parts[6].strip()
            locu=location.upper()
            if 'KR ~ SOUTH KOREA' not in locu: continue
            if ('sk-broadband' in page.lower()) and ('SK BROADBAND' not in locu): continue
            if not IP_RE.match(ip) or ip in seen: continue
            mtcp=re.search(r'TCP:(\d+)', ports); mudp=re.search(r'UDP:(\d+)', ports)
            tcp=mtcp.group(1) if mtcp else 'N/A'; udp=mudp.group(1) if mudp else 'N/A'
            try: ping=int(float(ping_s))
            except Exception: ping=9999
            u=f'https://omgvpn.com/vpngateconnect.php?ip={ip}&tcp={tcp}&udp={udp}'
            seen.add(ip)
            out.append({'ip':ip,'host':host or 'omgvpn-siheung-skbb','score':0,'ping':ping,'speed':0,'location':location,'ports':ports,'connect_url':u,'source':'omgvpn_siheung_skbb'})
            if len(out)>=limit: break
    return out

def fetch(limit=80):
    # Entrance candidates only. OMG high-volume source first; VPNGate API remains fallback/union.
    out=[]; seen=set()
    for c in fetch_omg_full(min(max(limit,60),300)) + fetch_vpngate_api(min(limit,60)):
        key=c.get('ip')
        if not key or key in seen: continue
        seen.add(key); out.append(c)
    out.sort(key=lambda x:(0 if str(x.get('source','')).startswith('omgvpn') else 1, int(x.get('ping') or 9999), -int(x.get('speed') or 0), -int(x.get('score') or 0)))
    return out[:limit]

def ovpn_from_connect_url(url):
    chtml=_urlopen_text(url, 20)
    cfg_links=[html.unescape(m.group(0)) for m in re.finditer(r'vpngateconfig\.php\?[^"\' <]+', chtml)]
    best=None
    for cl in sorted(cfg_links, key=lambda x: ('type=2' not in x, 'udp' not in x.lower())):
        cu=urllib.parse.urljoin(url, cl)
        ov=_urlopen_text(cu, 20)
        if '<ca>' in ov and re.search(r'^remote\s+(?!N/A\b)\S+\s+\d+', ov, re.M):
            best=ov; break
    if not best: raise RuntimeError('no downloadable ovpn config')
    return best

def ovpn(c, slot):
    s=SLOTS[slot]
    if c.get('ovpn_text'):
        raw=c['ovpn_text']
    elif c.get('connect_url'):
        raw=ovpn_from_connect_url(c['connect_url'])
    else:
        raw=base64.b64decode(c['b64']+'===').decode('utf-8','ignore')
    # OpenVPN 2.6 / SoftEther compatibility, aligned with JP host approach.
    raw=re.sub(r'^(register-dns|block-outside-dns)\b.*$', '', raw, flags=re.M)
    raw=re.sub(r'^dhcp-option\b.*$', '', raw, flags=re.M)
    raw=re.sub(r'^data-ciphers\b.*$', '', raw, flags=re.M)
    raw=re.sub(r'^data-ciphers-fallback\b.*$', '', raw, flags=re.M)
    raw=re.sub(r'^proto\s+tcp\s*$', 'proto tcp-client', raw, flags=re.M)
    raw=re.sub(r'^auth-user-pass.*$', 'auth-user-pass '+str(AUTH), raw, flags=re.M)
    if 'auth-user-pass' not in raw: raw+='\nauth-user-pass '+str(AUTH)+'\n'
    # Remove options that can fight our host routing/device naming.
    raw=re.sub(r'^dev\s+\S+.*$', 'dev '+s['dev'], raw, flags=re.M)
    if not re.search(r'^dev\s+', raw, re.M): raw+='\ndev '+s['dev']+'\n'
    raw+='\nroute-nopull\npull-filter ignore "redirect-gateway"\npull-filter ignore "block-outside-dns"\ndata-ciphers AES-128-CBC:AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305\ndata-ciphers-fallback AES-128-CBC\nauth-nocache\nscript-security 0\nverb 3\nconnect-retry-max 1\nconnect-timeout 10\nresolv-retry infinite\nnobind\npersist-key\npersist-tun\n'
    return raw

def tun_ip(dev):
    out=sh(f"ip -4 -o addr show dev {dev} 2>/dev/null | awk '{{print $4}}' | cut -d/ -f1", timeout=5).strip().splitlines()
    return out[0].strip() if out else ''

def start_ovpn(slot,c):
    s=SLOTS[slot]; cleanup_slot(slot); ensure()
    p=CFG/f'{slot}.ovpn'; p.write_text(ovpn(c,slot))
    lf=open(LOG/f'openvpn-{slot}.log','ab')
    proc=subprocess.Popen(['openvpn','--config',str(p),'--writepid',str(pidfile(slot,'openvpn'))], stdout=lf, stderr=lf)
    pidfile(slot,'openvpn').write_text(str(proc.pid))
    ip=''
    for _ in range(24):
        time.sleep(2); ip=tun_ip(s['dev'])
        if ip: break
    if not ip: raise RuntimeError('tun ip not assigned')
    (STATE/f'{slot}.tunip').write_text(ip)
    sh(f'ip rule add from {ip} table {s["table"]} priority {1100 if slot=="A" else 1101} 2>/dev/null')
    sh(f'ip route replace default dev {s["dev"]} table {s["table"]}')
    return ip

def xray_conf(slot,tunip):
    s=SLOTS[slot]; p=CFG/f'xray-{slot}.json'
    cfg={"log":{"loglevel":"warning"},"inbounds":[{"listen":"127.0.0.1","port":s['port'],"protocol":"socks","settings":{"auth":"noauth","udp":True},"tag":"socks-in"}],"outbounds":[{"protocol":"freedom","sendThrough":tunip,"settings":{"domainStrategy":"UseIPv4"},"tag":"direct"}]}
    p.write_text(json.dumps(cfg,indent=2)); return p

def start_xray(slot,tunip):
    kill(slot,'xray')
    lf=open(LOG/f'xray-{slot}.log','ab')
    proc=subprocess.Popen([XRAY,'-c',str(xray_conf(slot,tunip))], stdout=lf, stderr=lf)
    pidfile(slot,'xray').write_text(str(proc.pid))
    time.sleep(2)

def curl_socks(port,url,timeout=10):
    out=sh(f'curl -4fsS --socks5-hostname 127.0.0.1:{port} --max-time {timeout} {url}', timeout=timeout+3)
    return out.strip()

def socks_ip(port):
    try:
        ip=curl_socks(port,'https://api.ipify.org',8).splitlines()[-1].strip()
        return ip if IP_RE.match(ip) else ''
    except Exception: return ''

def code204(port):
    try:
        out=sh(f'curl -4sS -o /dev/null -w "%{{http_code}}" --socks5-hostname 127.0.0.1:{port} --max-time 10 https://www.google.com/generate_204',timeout=13)
        return out.strip().splitlines()[-1]
    except Exception: return '000'

def meta(ip):
    if not IP_RE.match(ip or ''): return {}
    try:
        return json.loads(urllib.request.urlopen(f'http://ip-api.com/json/{ip}?fields=status,country,countryCode,regionName,city,isp,as,proxy,hosting,query', timeout=6).read().decode())
    except Exception as e: return {'error':str(e)}

def http_json(url, timeout=8):
    try:
        req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'})
        return json.loads(urllib.request.urlopen(req,timeout=timeout).read().decode())
    except Exception as e:
        return {'_error':str(e)}

def quota_error(j):
    txt=json.dumps(j).lower()
    return any(x in txt for x in ['quota','rate limit','limit exceeded','too many requests'])

def ipdata_quality(ip):
    if not qc: return {'ipdata_lookup_ok':False,'ipdata_threats':'?'}
    last={}
    for k in qc.IPDATA_API_KEYS:
        j=http_json(f'https://api.ipdata.co/{urllib.parse.quote(ip)}?api-key={k}',8); last=j
        if quota_error(j): continue
        th=j.get('threat') or j.get('threats') or {}
        if isinstance(th,dict):
            bools=[v for v in th.values() if isinstance(v,bool)]
            block=th.get('blocklists') or []
            n=sum(1 for v in bools if v)+ (len(block) if isinstance(block,list) else 0)
            return {'ipdata_lookup_ok':True,'ipdata_threats':n}
    return {'ipdata_lookup_ok':False,'ipdata_threats':'?','ipdata_error':str(last)[:80]}

def final_quality(ip):
    q={'risk_score':'?','proxy_type':'?','proxy_status':'?'}
    if not qc or not IP_RE.match(ip or ''): return q
    pc=http_json(f'https://proxycheck.io/v2/{urllib.parse.quote(ip)}?vpn=1&risk=1&key={qc.PROXYCHECK_API_KEY}',8)
    node=(pc.get(ip) or {}) if isinstance(pc,dict) else {}
    q.update({'proxy_status':node.get('proxy','?'),'proxy_type':node.get('type','?'),'risk_score':node.get('risk','?')})
    ir=http_json(f'https://api.ipregistry.co/{urllib.parse.quote(ip)}?key={qc.IPREGISTRY_KEY}',10)
    sec=ir.get('security') or {}; conn=ir.get('connection') or {}
    q.update({'ipr_lookup_ok':('_error' not in ir),'ipr_vpn':sec.get('is_vpn'),'ipr_proxy':sec.get('is_proxy'),'ipr_anonymous':sec.get('is_anonymous'),'ipr_tor':sec.get('is_tor'),'ipr_tor_exit':sec.get('is_tor_exit'),'ipr_relay':sec.get('is_relay'),'ipr_cloud':sec.get('is_cloud_provider'),'ipr_conn_type':conn.get('type')})
    q.update(ipdata_quality(ip))
    return q

def final_quality_ok(q):
    if q.get('ipdata_lookup_ok') is True:
        try:
            if int(q.get('ipdata_threats')) != 0: return False, f"ipdata_threats={q.get('ipdata_threats')}"
        except Exception: return False, 'ipdata_threats_unknown'
    for k in ('ipr_vpn','ipr_proxy','ipr_anonymous','ipr_tor','ipr_tor_exit','ipr_relay','ipr_cloud'):
        if str(q.get(k)).lower()=='true': return False, f'ipregistry {k}=true'
    if str(q.get('ipr_conn_type','')).lower()=='hosting': return False, 'ipregistry connection.type=hosting'
    try: risk=int(q.get('risk_score'))
    except Exception: return False, 'risk=unknown'
    ptype=q.get('proxy_type','?'); pstat=str(q.get('proxy_status','?')).lower()
    if risk > 19: return False, f'risk={risk}>=20'
    if pstat == 'yes': return False, f'proxycheck proxy=yes type={ptype} risk={risk}'
    if ptype in {'Datacenter','VPN','Proxy','Tor','HighFraud','OpenVPN'}: return False, f'proxy_type={ptype} blocked'
    if ptype not in {'Residential','Wireless','Business'}: return False, f'type={ptype} not allowed'
    return True,'ok'

def load_entry_cache():
    fp=STATE/'entry_quality_cache.json'
    if fp.exists():
        try: return json.loads(fp.read_text())
        except Exception: return {}
    return {}

def save_entry_cache(cache):
    (STATE/'entry_quality_cache.json').write_text(json.dumps(cache,ensure_ascii=False,indent=2))

def entry_basic_ok(c):
    ip=c.get('ip','')
    m=meta(ip)
    if m.get('countryCode')!='KR': return False, 'ip-api country!=KR', m
    isp=((m.get('isp') or '')+' '+(m.get('as') or '')).upper()
    src=str(c.get('source',''))
    # For this Siheung/SK Broadband source, require SK Broadband at the cheap ip-api stage.
    if src.startswith('omgvpn') and 'SK BROADBAND' not in isp: return False, 'ip-api isp not SK Broadband', m
    if m.get('proxy') is True: return False, 'ip-api proxy=true', m
    if m.get('hosting') is True: return False, 'ip-api hosting=true', m
    return True, 'ok', m

def entry_quality(ip, use_ipdata=False):
    q={'risk_score':'?','proxy_type':'?','proxy_status':'?','entry_lookup':True}
    if not qc or not IP_RE.match(ip or ''): return q
    pc=http_json(f'https://proxycheck.io/v2/{urllib.parse.quote(ip)}?vpn=1&risk=1&key={qc.PROXYCHECK_API_KEY}',8)
    node=(pc.get(ip) or {}) if isinstance(pc,dict) else {}
    q.update({'proxy_status':node.get('proxy','?'),'proxy_type':node.get('type','?'),'risk_score':node.get('risk','?')})
    ir=http_json(f'https://api.ipregistry.co/{urllib.parse.quote(ip)}?key={qc.IPREGISTRY_KEY}',10)
    sec=ir.get('security') or {}; conn=ir.get('connection') or {}
    q.update({'ipr_lookup_ok':('_error' not in ir),'ipr_vpn':sec.get('is_vpn'),'ipr_proxy':sec.get('is_proxy'),'ipr_anonymous':sec.get('is_anonymous'),'ipr_tor':sec.get('is_tor'),'ipr_tor_exit':sec.get('is_tor_exit'),'ipr_relay':sec.get('is_relay'),'ipr_cloud':sec.get('is_cloud_provider'),'ipr_conn_type':conn.get('type')})
    if use_ipdata:
        q.update(ipdata_quality(ip))
    else:
        q.update({'ipdata_lookup_ok':False,'ipdata_skipped':True})
    return q

def prescreen(target_allow=15, max_quality_checks=40, source_limit=250, use_ipdata=False):
    ensure()
    raw=fetch(source_limit)
    cache=load_entry_cache()
    allow=[]; rejects=[]; checked=0; seen=set()
    for c in raw:
        ip=c.get('ip')
        if not ip or ip in seen: continue
        seen.add(ip)
        ok,reason,basic=entry_basic_ok(c)
        item={k:c.get(k) for k in ('ip','host','source','ping','speed','location','ports','connect_url','b64') if k in c}
        item['ip_api']=basic
        if not ok:
            item['reject_reason']=reason; rejects.append(item); continue
        if ip in cache and cache[ip].get('ts',0) > int(time.time())-86400:
            q=cache[ip]['quality']; checked_cached=True
        else:
            if checked >= max_quality_checks:
                item['reject_reason']='quality_check_budget_exhausted'; rejects.append(item); continue
            q=entry_quality(ip,use_ipdata=use_ipdata); checked+=1; checked_cached=False
            cache[ip]={'ts':int(time.time()),'quality':q}
        item['entry_quality']=q; item['quality_cached']=checked_cached
        qok,qreason=final_quality_ok(q)
        if qok:
            allow.append(item)
            if len(allow)>=target_allow: break
        else:
            item['reject_reason']=qreason; rejects.append(item)
    save_entry_cache(cache)
    out={'ts':int(time.time()),'raw_candidates':len(raw),'unique_seen':len(seen),'quality_checks_new':checked,'ipdata_used':bool(use_ipdata),'allow_count':len(allow),'reject_count':len(rejects),'allow':allow,'rejects':rejects[:300]}
    (STATE/'entry_allowlist.json').write_text(json.dumps(allow,ensure_ascii=False,indent=2))
    (STATE/'entry_prescreen_report.json').write_text(json.dumps(out,ensure_ascii=False,indent=2))
    return out

def deploy(slot, exclude=None):
    exclude=set(exclude or [])
    report=prescreen(target_allow=15, max_quality_checks=40, source_limit=250, use_ipdata=False)
    cands=[c for c in report.get('allow',[]) if c.get('ip') not in exclude]
    last=[]
    for c in cands:
        try:
            tun=start_ovpn(slot,c); start_xray(slot,tun)
            port=SLOTS[slot]['port']; ip=socks_ip(port); code=code204(port); m=meta(ip)
            fq=final_quality(ip)  # final landed IP quality may use ipdata; only after connectivity succeeds.
            fq_ok,fq_reason=final_quality_ok(fq) if ip else (False,'no_ip')
            ok=bool(ip and code=='204' and m.get('countryCode')=='KR' and not m.get('proxy') and not m.get('hosting') and ip not in exclude and fq_ok)
            st={'slot':slot,'port':port,'entry_ip':c['ip'],'host':c.get('host'),'source':c.get('source'),'candidate_speed':c.get('speed'),'candidate_ping':c.get('ping'),'tun_ip':tun,'final_ip':ip,'code204':code,'ip_meta':m,'final_quality':fq,'quality_reason':fq_reason,'quality_ok':ok,'ts':int(time.time())}
            (STATE/f'{slot}.json').write_text(json.dumps(st,ensure_ascii=False,indent=2))
            last.append(st)
            if ok: return st
        except Exception as e:
            last.append({'entry_ip':c.get('ip'),'source':c.get('source'),'error':str(e)})
            with (LOG/f'deploy-{slot}.log').open('a') as f: f.write(f'{time.time()} {c.get("ip")} {e}\n')
    raise SystemExit(json.dumps({'error':'no usable candidate after prescreen','prescreen_allow':len(cands),'last':last[-8:]},ensure_ascii=False,indent=2))

def start_existing(slot):
    s=SLOTS[slot]
    cleanup_slot(slot); ensure()
    ovpn_path=CFG/f'{slot}.ovpn'
    if not ovpn_path.exists():
        raise SystemExit(f'missing {ovpn_path}')
    lf=open(LOG/f'openvpn-{slot}.log','ab')
    proc=subprocess.Popen(['openvpn','--config',str(ovpn_path),'--writepid',str(pidfile(slot,'openvpn'))], stdout=lf, stderr=lf)
    pidfile(slot,'openvpn').write_text(str(proc.pid))
    ip=''
    for _ in range(24):
        time.sleep(2); ip=tun_ip(s['dev'])
        if ip: break
    if not ip: raise RuntimeError('tun ip not assigned')
    (STATE/f'{slot}.tunip').write_text(ip)
    sh(f'ip rule add from {ip} table {s["table"]} priority {1100 if slot=="A" else 1101} 2>/dev/null')
    sh(f'ip route replace default dev {s["dev"]} table {s["table"]}')
    start_xray(slot,ip)
    return {'slot':slot,'tun_ip':ip,'port':s['port']}

def status():
    res={}
    for slot,s in SLOTS.items():
        ip=socks_ip(s['port']); code=code204(s['port']) if ip else '000'; m=meta(ip) if ip else {}
        saved={}; fp=STATE/f'{slot}.json'
        if fp.exists():
            try: saved=json.loads(fp.read_text())
            except Exception: pass
        res[slot]={'port':s['port'],'ip':ip,'code204':code,'meta':m,'saved':saved,'tun_ip':tun_ip(s['dev'])}
    print(json.dumps(res,ensure_ascii=False,indent=2))

if __name__=='__main__':
    ensure(); cmd=sys.argv[1] if len(sys.argv)>1 else 'status'
    if cmd=='fetch': print(json.dumps(fetch(int(sys.argv[2]) if len(sys.argv)>2 else 5),ensure_ascii=False,indent=2))
    elif cmd=='prescreen': print(json.dumps(prescreen(int(sys.argv[2]) if len(sys.argv)>2 else 40, int(sys.argv[3]) if len(sys.argv)>3 else 120),ensure_ascii=False,indent=2))
    elif cmd=='deploy': print(json.dumps(deploy(sys.argv[2], sys.argv[3:]),ensure_ascii=False,indent=2))
    elif cmd=='status': status()
    elif cmd=='start': print(json.dumps([start_existing(sl) for sl in (sys.argv[2:] or SLOTS.keys())],ensure_ascii=False,indent=2))
    elif cmd=='stop':
        for sl in (sys.argv[2:] or SLOTS.keys()): cleanup_slot(sl)
    else: raise SystemExit('usage: fetch|prescreen [target_allow] [max_quality_checks]|deploy A|B [exclude_ip]|status|start|stop')
