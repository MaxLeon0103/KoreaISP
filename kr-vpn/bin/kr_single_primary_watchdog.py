#!/usr/bin/env python3
import json, os, subprocess, sys, time
from pathlib import Path

BASE=Path('/root/kr-vpn')
STATE=BASE/'state'
LOG=BASE/'logs'/'single-primary-watchdog.log'
MAN=str(BASE/'bin'/'kr_host_manager.py')
XUI_CFG=Path('/usr/local/x-ui/bin/config.json')
LOCK=STATE/'single-primary-watchdog.lock'
WD_STATE=STATE/'single_primary_watchdog.json'
SLOTS={
    'A': {'port':1080, 'selector':'master', 'tag':'proxy-master'},
    'B': {'port':1090, 'selector':'slave',  'tag':'proxy-slave'},
}
FAIL_THRESHOLD=int(os.environ.get('KR_WD_FAIL_THRESHOLD','2'))
INTERVAL=int(os.environ.get('KR_WD_INTERVAL','45'))
DEPLOY_TIMEOUT=int(os.environ.get('KR_WD_DEPLOY_TIMEOUT','720'))


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    line=f"{time.strftime('%F %T')} {msg}"
    print(line, flush=True)
    with LOG.open('a') as f:
        f.write(line+'\n')


def run(cmd, timeout=60):
    p=subprocess.run(cmd, shell=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    return p.returncode, (p.stdout or '').strip()


def read_json(path, default=None):
    try: return json.loads(Path(path).read_text())
    except Exception: return default if default is not None else {}


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2))


def slot_state(slot):
    return read_json(STATE/f'{slot}.json', {})


def active_slot():
    raw='master'
    try: raw=(STATE/'active_selector').read_text().strip()
    except Exception: pass
    if raw in ('slave','B','b','proxy-slave'): return 'B'
    return 'A'


def set_active(slot):
    meta=SLOTS[slot]
    (STATE/'active_selector').write_text(meta['selector'])
    # Update live config immediately, then restart x-ui so wrapper also enforces persistence.
    try:
        d=read_json(XUI_CFG,{})
        bals=(d.setdefault('routing',{}).setdefault('balancers',[{}]))
        if not bals: bals.append({})
        bals[0]['tag']='proxy-balancer'
        bals[0]['selector']=[meta['tag']]
        bals[0].pop('strategy', None)
        XUI_CFG.write_text(json.dumps(d, ensure_ascii=False, indent=2))
    except Exception as e:
        log(f'WARN update xui config failed: {e}')
    c,o=run('systemctl restart x-ui && sleep 2 && systemctl is-active x-ui', 40)
    log(f'set_active {slot} selector={meta["tag"]} rc={c} out={o[-200:]}')
    return c==0 and 'active' in o


def live_code(slot, timeout=8):
    port=SLOTS[slot]['port']
    c,o=run(f"curl -4sS -o /dev/null -w '%{{http_code}}' --socks5-hostname 127.0.0.1:{port} --max-time {timeout} https://www.google.com/generate_204", timeout+4)
    return (o or '')[-3:]


def live_ip(slot, timeout=8):
    port=SLOTS[slot]['port']
    for url in ('https://api.ipify.org','https://ipv4.icanhazip.com','https://v4.ident.me'):
        try:
            c,o=run(f"curl -4sS --socks5-hostname 127.0.0.1:{port} --max-time {timeout} {url}", timeout+4)
            text=(o or '').strip().splitlines()[-1] if o else ''
            if text.count('.')==3 and len(text) <= 15:
                return text
        except Exception:
            pass
    return ''


def live_ok(slot):
    code=live_code(slot)
    return code=='204', code


def excludes(extra=None):
    vals=[]
    for sl in ('A','B'):
        st=slot_state(sl)
        for k in ('final_ip','entry_ip'):
            v=st.get(k)
            if v and v not in vals: vals.append(v)
    for v in extra or []:
        if v and v not in vals: vals.append(v)
    return vals


def deploy(slot):
    ex=' '.join(excludes())
    log(f'deploy {slot} begin excludes={ex}')
    c,o=run(f'timeout {DEPLOY_TIMEOUT} python3 {MAN} deploy {slot} {ex}', DEPLOY_TIMEOUT+30)
    log(f'deploy {slot} rc={c} tail={o[-1200:]}')
    ok,code=live_ok(slot)
    ip=live_ip(slot) if ok else ''
    log(f'deploy {slot} verify ok={ok} code={code} ip={ip}')
    return ok


def load_wd():
    d=read_json(WD_STATE,{})
    d.setdefault('fails', {'A':0,'B':0})
    d.setdefault('last_action_ts', 0)
    return d


def save_wd(d):
    write_json(WD_STATE,d)


def tick():
    wd=load_wd()
    statuses={}
    for sl in ('A','B'):
        ok,code=live_ok(sl)
        ip=live_ip(sl, timeout=5) if ok else ''
        statuses[sl]={'ok':ok,'code':code,'ip':ip}
        wd['fails'][sl]=0 if ok else int(wd['fails'].get(sl,0))+1
    cur=active_slot()
    other='B' if cur=='A' else 'A'
    log(f"status active={cur} A={statuses['A']} failsA={wd['fails']['A']} B={statuses['B']} failsB={wd['fails']['B']}")
    save_wd(wd)

    # Current healthy: keep route. If backup has been bad long enough, refill backup in background path (sequential here).
    if statuses[cur]['ok']:
        if wd['fails'].get(other,0) >= FAIL_THRESHOLD:
            log(f'backup {other} failed threshold; refill backup while current {cur} stays active')
            deploy(other)
            wd=load_wd(); wd['fails'][other]=0; save_wd(wd)
        return True

    # Current unhealthy. If backup is healthy, switch single active route to backup.
    if wd['fails'].get(cur,0) >= FAIL_THRESHOLD:
        if statuses[other]['ok']:
            log(f'active {cur} failed; switch to healthy backup {other}')
            set_active(other)
            wd=load_wd(); wd['fails'][cur]=0; save_wd(wd)
            # Now repair old current as backup.
            deploy(cur)
            return True
        else:
            log(f'active {cur} failed and backup {other} not healthy; repair active {cur}')
            if deploy(cur):
                set_active(cur)
                wd=load_wd(); wd['fails'][cur]=0; save_wd(wd)
                return True
            log(f'active {cur} repair failed; try backup {other} as emergency candidate')
            if deploy(other):
                set_active(other)
                wd=load_wd(); wd['fails'][other]=0; save_wd(wd)
                return True
            return False
    return statuses[cur]['ok']


def main():
    STATE.mkdir(parents=True, exist_ok=True)
    # crude single instance lock
    fd=os.open(str(LOCK), os.O_CREAT|os.O_RDWR, 0o644)
    try:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:
        log('another watchdog instance is running; exit')
        return 2
    if '--once' in sys.argv:
        return 0 if tick() else 1
    log(f'start single-primary watchdog interval={INTERVAL}s threshold={FAIL_THRESHOLD}')
    while True:
        try:
            tick()
        except Exception as e:
            log(f'ERR tick {type(e).__name__}: {e}')
        time.sleep(INTERVAL)

if __name__ == '__main__':
    raise SystemExit(main() or 0)
