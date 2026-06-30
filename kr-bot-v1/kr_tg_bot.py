#!/usr/bin/env python3
import csv, html, json, subprocess, time, urllib.request, re
from pathlib import Path
TOKEN='<TELEGRAM_BOT_TOKEN>'
CHAT_ID='1053306439'
API='https://api.telegram.org/bot'+TOKEN
BASE=Path('/root/kr-vpn'); STATE=BASE/'state'; LOG=Path('/root/kr-bot-v1/bot.log')
MAN='/root/kr-vpn/bin/kr_host_manager.py'
XUI_CFG=Path('/usr/local/x-ui/bin/config.json')
OMG_URL='https://omgvpn.com/full/kr-south-korea-siheung-si-sk-broadband-co-ltd'
KB_MAIN={"keyboard":[[{"text":"⚡ 快速状态"},{"text":"📊 详细状态"},{"text":"🧭 当前线路"}],[{"text":"🔁 刷新探测"},{"text":"📈 线路质量"},{"text":"📜 最近事件"}],[{"text":"📡 动态源"},{"text":"🅰️ 切到A"},{"text":"🅱️ 切到B"}],[{"text":"⚖️ A主B备"},{"text":"🔄 更换A IP"},{"text":"🔄 更换B IP"}]],"resize_keyboard":True,"is_persistent":True}

def esc(v):
    return html.escape(str(v), quote=False)

def log(s):
    LOG.parent.mkdir(parents=True,exist_ok=True)
    with LOG.open('a') as f:
        f.write(time.strftime('%F %T ')+str(s)+'\n')

def api(method,data=None,timeout=30):
    body=json.dumps(data or {}).encode()
    req=urllib.request.Request(API+'/'+method,data=body,headers={'Content-Type':'application/json'})
    return json.loads(urllib.request.urlopen(req,timeout=timeout).read().decode())

def send(text, markup=None):
    return api('sendMessage',{'chat_id':CHAT_ID,'text':text,'parse_mode':'HTML','reply_markup':markup or KB_MAIN},20)

def run(cmd,timeout=60):
    try:
        r=subprocess.run(cmd,shell=True,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=timeout)
        return r.returncode,(r.stdout or '').strip()
    except subprocess.TimeoutExpired as e:
        out=e.stdout if isinstance(e.stdout,str) else ''
        return 124,out.strip()

def read_json(path, default=None):
    try: return json.loads(Path(path).read_text())
    except Exception: return default if default is not None else {}

def line_state(slot):
    d=read_json(STATE/f'{slot}.json',{})
    return d, 1080 if slot=='A' else 1090

def live_code(port):
    c,o=run(f"curl -4sS -o /dev/null -w '%{{http_code}}' --socks5-hostname 127.0.0.1:{port} --max-time 8 https://www.google.com/generate_204",12)
    m=re.search(r'(\d{3})\s*$', o or '')
    return m.group(1) if m else '000'

def live_ip(port):
    for u in ['https://api.ipify.org','https://ipv4.icanhazip.com','https://v4.ident.me']:
        c,o=run(f"curl -4sS --socks5-hostname 127.0.0.1:{port} --max-time 8 {u}",11)
        m=re.search(r'(?:\d{1,3}\.){3}\d{1,3}', o or '')
        if m: return m.group(0)
    return ''

def selector():
    try:
        d=read_json(XUI_CFG,{})
        bals=(d.get('routing') or {}).get('balancers') or []
        sel=(bals[0].get('selector') if bals else []) or []
        if sel==['proxy-master']: return 'A'
        if sel==['proxy-slave']: return 'B'
        return '?'
    except Exception:
        return '?'

def fmt_uptime(ts):
    try: sec=max(0,int(time.time())-int(ts or 0))
    except Exception: return '?'
    h=sec//3600; m=(sec%3600)//60
    return f'{h}小时{m}分钟' if h else f'{m}分钟'

def block(slot,current=False, refresh=False):
    d,port=line_state(slot); m=d.get('ip_meta') or {}
    saved_ip=d.get('final_ip') or '-'
    lip=live_ip(port) if refresh else ''
    lcode=live_code(port) if refresh else (d.get('code204') or '000')
    # 刷新探测时必须实时 204 才算合格，避免历史 state 假阳性。
    ok = (d.get('quality_ok') is True and (lcode=='204' if refresh else (d.get('code204')=='204')))
    active='⭐️ 当前' if current else '备用'
    icon='🅰️' if slot=='A' else '🅱️'
    return "\n".join([
        f"{icon} {slot} / {port} {active}｜{'✅ 合格' if ok else '❌ 异常'}",
        f"  ├─ 记录IP：<code>{esc(saved_ip)}</code>",
        f"  ├─ 当前落地：<code>{esc(lip or saved_ip or '-')}</code>",
        f"  ├─ 实时探测：Google204={esc(lcode)}",
        f"  ├─ ISP：{esc(m.get('isp','-'))}",
        f"  ├─ 地区：{esc(m.get('regionName','-'))} / {esc(m.get('city','-'))}",
        f"  ├─ 入口：<code>{esc(d.get('entry_ip','-'))}</code>",
        f"  ├─ tun：{esc(d.get('tun_ip','-'))}",
        f"  └─ 已使用：{fmt_uptime(d.get('ts'))}",
    ])

def panel(refresh=False):
    sel=selector(); a,_=line_state('A'); b,_=line_state('B')
    if refresh:
        a_ok=(a.get('quality_ok') is True and live_code(1080)=='204')
        b_ok=(b.get('quality_ok') is True and live_code(1090)=='204')
    else:
        a_ok=(a.get('quality_ok') is True and a.get('code204')=='204')
        b_ok=(b.get('quality_ok') is True and b.get('code204')=='204')
    # 单落地模式：总状态只看当前 selector 对应线路；备用异常不影响当前主链路。
    good=(a_ok if sel=='A' else b_ok if sel=='B' else False)
    head="\n".join([
        "🎛️ <b>KR Exit Panel v2</b>",
        "━━━━━━━━━━━━━━━",
        f"🔁 当前线路：{esc(sel)}（单落地）",
        f"🌐 当前落地：<code>{esc((a if sel=='A' else b if sel=='B' else {}).get('final_ip','-'))}</code>",
        f"🅰️ A候选：<code>{esc(a.get('final_ip','-'))}</code> ｜ 🅱️ B候选：<code>{esc(b.get('final_ip','-'))}</code>",
        f"💚 当前落地状态：{'🟢 正常' if good else '🔴 异常'}",
        f"🕒 刷新时间：{time.strftime('%H:%M:%S')}",
        "━━━━━━━━━━━━━━━",
    ])
    return head+"\n"+block('A', sel == 'A', refresh)+"\n\n"+block('B', sel == 'B', refresh)

def quick():
    a,_=line_state('A'); b,_=line_state('B')
    return "\n".join([
        "🇰🇷 KR 快速状态",
        f"当前落地线路：{selector()}",
        f"A: {a.get('final_ip') or '-'} / {a.get('code204')} / {'OK' if a.get('quality_ok') else 'BAD'}",
        f"B: {b.get('final_ip') or '-'} / {b.get('code204')} / {'OK' if b.get('quality_ok') else 'BAD'}",
    ])

def source_text():
    lines=['📡 <b>动态源状态</b>','━━━━━━━━━━━━━━━']
    try:
        t=time.time(); txt=urllib.request.urlopen('https://www.vpngate.net/api/iphone/',timeout=8).read().decode('utf-8','ignore'); lat=int((time.time()-t)*1000)
        total=kr=0; sample=[]
        for line in txt.splitlines():
            if not line or line.startswith('*') or line.startswith('#'): continue
            try: r=next(csv.reader([line]))
            except Exception: continue
            if len(r)<15: continue
            total+=1
            if r[6]=='KR':
                kr+=1
                if len(sample)<5: sample.append(r[1])
        lines += ["🟢 <b>VPNGate</b>",f"  ├─ KR节点：{kr}",f"  ├─ 总节点：{total}",f"  ├─ 延迟：{lat} ms",'  └─ 样本：'+', '.join(sample)]
    except Exception as e:
        lines += ['🔴 <b>VPNGate</b>',f'  └─ 错误：{esc(e)}']
    try:
        t=time.time(); html_txt=urllib.request.urlopen(urllib.request.Request(OMG_URL,headers={'User-Agent':'Mozilla/5.0'}),timeout=8).read().decode('utf-8','ignore'); lat=int((time.time()-t)*1000)
        m=re.search(r'let\s+array\s*=\s*\[(.*?)\];', html_txt, re.S); rows=json.loads('['+m.group(1)+']') if m else []
        kr=[x for x in rows if 'KR ~ SOUTH KOREA' in str(x).upper()]
        lines += ["🟢 <b>OMG Siheung/SKBB</b>",f"  ├─ KR行：{len(kr)}",f"  └─ 延迟：{lat} ms"]
    except Exception as e:
        lines += ['🟡 <b>OMG</b>',f'  └─ 错误：{esc(e)}']
    for fp,name in [(STATE/'entry_allowlist.json','入口allowlist'),(STATE/'vpngate_only_prescreen.json','VPNGate预筛')]:
        if fp.exists():
            try:
                data=json.loads(fp.read_text()); n=len(data) if isinstance(data,list) else data.get('allow',data.get('allow_count','?'))
                lines.append(f"📦 {name}：{n}")
            except Exception: pass
    return '\n'.join(lines)

def _write_xui_selector(mode):
    d=read_json(XUI_CFG,{})
    bals=(d.get('routing') or {}).get('balancers') or []
    if not bals: return False
    if mode=='A': bals[0]['selector']=['proxy-master']
    elif mode=='B': bals[0]['selector']=['proxy-slave']
    else: raise ValueError('single-primary mode only supports A or B')
    bals[0].pop('strategy', None)
    XUI_CFG.write_text(json.dumps(d,ensure_ascii=False,indent=2))
    return True

def set_selector(mode):
    (STATE/'active_selector').write_text({'A':'master','B':'slave'}[mode])
    ok=_write_xui_selector(mode)
    c,o=run('systemctl restart x-ui && sleep 2 && systemctl is-active x-ui',35)
    return f"✅ 当前唯一落地已切换到 {mode}（config={'ok' if ok else 'missing-balancer'}）\n<code>{esc(o)}</code>\n\n"+quick()

def replace(slot):
    other='B' if slot=='A' else 'A'
    od,_=line_state(other); sd,_=line_state(slot)
    excludes=[x for x in [od.get('final_ip'), sd.get('final_ip'), od.get('entry_ip'), sd.get('entry_ip')] if x]
    send(f'⏳ 正在更换 {slot} 线，排除：{", ".join(excludes) or "无"}')
    c,o=run('timeout 360 python3 '+MAN+' deploy '+slot+' '+' '.join(excludes),390)
    return ('✅ 更换完成\n' if c==0 else '❌ 更换失败\n')+'<code>'+esc(o[-3500:])+'</code>\n\n'+panel(refresh=True)

def recent():
    body=''
    for fp in [LOG, BASE/'logs/host-openvpn-A.log', BASE/'logs/host-openvpn-B.log', BASE/'logs/deploy-A.log', BASE/'logs/deploy-B.log']:
        try: body += f'--- {fp.name} ---\n'+'\n'.join(fp.read_text(errors='ignore').splitlines()[-8:])+'\n'
        except Exception: pass
    return '📜 <b>最近事件</b>\n<code>'+esc(body[-3500:] or '暂无日志')+'</code>'

def main():
    off=0; log('bot start '+str(api('getMe',{},10).get('ok')))
    while True:
        try:
            r=api('getUpdates',{'timeout':25,'offset':off},35)
            for u in r.get('result',[]):
                off=max(off,u['update_id']+1); msg=u.get('message') or {}; text=(msg.get('text') or '').strip()
                if not text: continue
                log('text='+text)
                if text in ['/start','菜单','menu']: send('✅ KR bot 在线。')
                elif text.startswith('⚡'): send(quick())
                elif text.startswith('📊'): send(panel(False))
                elif text.startswith('🔁'): send(panel(True))
                elif text.startswith('🧭'): send('🧭 当前线路\n'+quick())
                elif text.startswith('🅰️'): send(set_selector('A'))
                elif text.startswith('🅱️'): send(set_selector('B'))
                elif text.startswith('⚖️'): send(set_selector('A'))
                elif text.startswith('📈'): send(panel(True))
                elif text.startswith('📜'): send(recent())
                elif text.startswith('📡'): send(source_text())
                elif '更换A' in text: send(replace('A'))
                elif '更换B' in text: send(replace('B'))
                else: send(quick())
        except Exception as e:
            log('ERR '+repr(e)); time.sleep(5)

if __name__=='__main__':
    main()
