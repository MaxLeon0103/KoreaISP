#!/usr/bin/env bash
set -uo pipefail
TOKEN='<TELEGRAM_BOT_TOKEN>'
CHAT_ID='1053306439'
API="https://api.telegram.org/bot${TOKEN}"
BASE=/root/kr-vpn
STATE=$BASE/state
LOG=/root/kr-bot-v1/bot.log
MAN=/root/kr-vpn/bin/kr_host_manager.py
XUI_CFG=/usr/local/x-ui/bin/config.json
KB='{"keyboard":[[{"text":"⚡ 快速状态"},{"text":"📊 详细状态"},{"text":"🧭 当前线路"}],[{"text":"🔁 刷新探测"},{"text":"📈 线路质量"},{"text":"📜 最近事件"}],[{"text":"📡 动态源"},{"text":"🅰️ 切到A"},{"text":"🅱️ 切到B"}],[{"text":"⚖️ A主B备"},{"text":"🔄 更换A IP"},{"text":"🔄 更换B IP"}]],"resize_keyboard":true,"is_persistent":true}'

log(){ printf '%s %s\n' "$(date '+%F %T')" "$*" >> "$LOG"; }
html_escape(){ sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
api(){ local method=$1 data=${2:-{}}; curl -4fsS --max-time 35 -H 'Content-Type: application/json' -d "$data" "$API/$method"; }
# curl helper: pass JSON as normal argument; avoid function-stdin pipelines under systemd.
api(){ local method=$1 data=${2:-{}}; curl -4fsS --max-time 35 -H 'Content-Type: application/json' -d "$data" "$API/$method"; }
send(){ local text=$1 payload; payload=$(jq -n --arg chat "$CHAT_ID" --arg text "$text" --argjson kb "$KB" '{chat_id:$chat,text:$text,parse_mode:"HTML",reply_markup:$kb}'); api sendMessage "$payload" >/dev/null 2>>"$LOG" || true; }
json_get(){ local f=$1 q=$2 d=${3:--}; jq -r "$q // \"$d\"" "$f" 2>/dev/null || echo "$d"; }
selector(){ python3 - <<'PY' 2>/dev/null || echo '?'
import json
try:
 d=json.load(open('/usr/local/x-ui/bin/config.json')); sel=(d.get('routing',{}).get('balancers') or [{}])[0].get('selector') or []
 print('A' if sel==['proxy-master'] else 'B' if sel==['proxy-slave'] else '?')
except Exception: print('?')
PY
}
live_code(){ local port=$1; curl -4sS -o /dev/null -w '%{http_code}' --socks5-hostname 127.0.0.1:$port --max-time 8 https://www.google.com/generate_204 2>/dev/null | tail -c 3; }
live_ip(){ local port=$1; for u in https://api.ipify.org https://ipv4.icanhazip.com https://v4.ident.me; do local x; x=$(curl -4sS --socks5-hostname 127.0.0.1:$port --max-time 8 "$u" 2>/dev/null | grep -Eo '([0-9]{1,3}\.){3}[0-9]{1,3}' | head -1); [ -n "$x" ] && { echo "$x"; return; }; done; echo ''; }
quick(){ local sel a b ac bc aq bq; sel=$(selector); a=$(json_get "$STATE/A.json" '.final_ip'); b=$(json_get "$STATE/B.json" '.final_ip'); ac=$(json_get "$STATE/A.json" '.code204' '000'); bc=$(json_get "$STATE/B.json" '.code204' '000'); aq=$(json_get "$STATE/A.json" '.quality_ok' 'false'); bq=$(json_get "$STATE/B.json" '.quality_ok' 'false'); cat <<EOF
🇰🇷 KR 快速状态
当前落地线路：$sel
A: $a / $ac / $([ "$aq" = true ] && echo OK || echo BAD)
B: $b / $bc / $([ "$bq" = true ] && echo OK || echo BAD)
模式：A/B 双热备（A当前主线，B在线热备）
EOF
}
block(){ local slot=$1 current=$2 refresh=$3 port=1080; [ "$slot" = B ] && port=1090; local f="$STATE/$slot.json" saved code lip isp region city entry tun ok active icon; saved=$(json_get "$f" '.final_ip'); code=$(json_get "$f" '.code204' '000'); [ "$refresh" = 1 ] && code=$(live_code $port); lip=$([ "$refresh" = 1 ] && live_ip $port || echo ''); isp=$(json_get "$f" '.ip_meta.isp'); region=$(json_get "$f" '.ip_meta.regionName'); city=$(json_get "$f" '.ip_meta.city'); entry=$(json_get "$f" '.entry_ip'); tun=$(json_get "$f" '.tun_ip'); q=$(json_get "$f" '.quality_ok' 'false'); ok='❌ 异常'; [ "$q" = true ] && [ "$code" = 204 ] && ok='✅ 合格'; active='备用'; [ "$current" = 1 ] && active='⭐️ 当前'; icon='🅰️'; [ "$slot" = B ] && icon='🅱️'; cat <<EOF
$icon $slot / $port $active｜$ok
  ├─ 记录IP：<code>$saved</code>
  ├─ 当前落地：<code>${lip:-$saved}</code>
  ├─ 实时探测：Google204=$code
  ├─ ISP：$isp
  ├─ 地区：$region / $city
  ├─ 入口：<code>$entry</code>
  └─ tun：$tun
EOF
}
panel(){ local refresh=${1:-0} sel a b good curip; sel=$(selector); a=$(json_get "$STATE/A.json" '.final_ip'); b=$(json_get "$STATE/B.json" '.final_ip'); curip='-'; [ "$sel" = A ] && curip=$a; [ "$sel" = B ] && curip=$b; local ac bc; if [ "$refresh" = 1 ]; then ac=$(live_code 1080); bc=$(live_code 1090); else ac=$(json_get "$STATE/A.json" '.code204' '000'); bc=$(json_get "$STATE/B.json" '.code204' '000'); fi; good='🔴 异常'; { [ "$sel" = A ] && [ "$ac" = 204 ]; } || { [ "$sel" = B ] && [ "$bc" = 204 ]; } && good='🟢 正常'; cat <<EOF
🎛️ <b>KR Exit Panel v2</b>
━━━━━━━━━━━━━━━
🔁 当前线路：$sel（单落地）
🌐 当前落地：<code>$curip</code>
🅰️ A候选：<code>$a</code> ｜ 🅱️ B候选：<code>$b</code>
💚 当前落地状态：$good
🔥 双热备模式：A/B 均在线，当前线异常可快速切换
🕒 刷新时间：$(date '+%H:%M:%S')
━━━━━━━━━━━━━━━
$(block A $([ "$sel" = A ] && echo 1 || echo 0) "$refresh")

$(block B $([ "$sel" = B ] && echo 1 || echo 0) "$refresh")
EOF
}
set_selector(){ local mode=$1 tag=proxy-master val=master; [ "$mode" = B ] && tag=proxy-slave && val=slave; echo "$val" > "$STATE/active_selector"; python3 - "$tag" <<'PY'
import json,sys
p='/usr/local/x-ui/bin/config.json'; tag=sys.argv[1]
d=json.load(open(p)); bals=d.setdefault('routing',{}).setdefault('balancers',[{}])
if not bals: bals.append({})
bals[0]['tag']='proxy-balancer'; bals[0]['selector']=[tag]; bals[0].pop('strategy',None)
open(p,'w').write(json.dumps(d,ensure_ascii=False,indent=2))
PY
systemctl restart x-ui >/dev/null 2>&1; sleep 2; printf '✅ 当前唯一落地已切换到 %s\n\n%s' "$mode" "$(quick)"; }
replace_slot(){ local slot=$1 other=A; [ "$slot" = A ] && other=B; local excludes; excludes="$(json_get "$STATE/$slot.json" '.final_ip') $(json_get "$STATE/$other.json" '.final_ip') $(json_get "$STATE/$slot.json" '.entry_ip') $(json_get "$STATE/$other.json" '.entry_ip')"; send "⏳ 正在更换 $slot 线，排除：$excludes"; local out rc; out=$(timeout 360 python3 "$MAN" deploy "$slot" $excludes 2>&1); rc=$?; printf '%s\n<code>%s</code>\n\n%s' "$([ $rc -eq 0 ] && echo '✅ 更换完成' || echo '❌ 更换失败')" "$(printf '%s' "${out: -3000}" | html_escape)" "$(panel 1)"; }
recent(){ local body=''; for f in "$LOG" "$BASE/logs/host-openvpn-A.log" "$BASE/logs/host-openvpn-B.log" "$BASE/logs/deploy-A.log" "$BASE/logs/deploy-B.log" "$BASE/logs/single-primary-watchdog.log"; do [ -f "$f" ] && body="$body--- $(basename "$f") ---\n$(tail -8 "$f")\n"; done; printf '📜 <b>最近事件</b>\n<code>%s</code>' "$(printf '%s' "${body: -3500}" | html_escape)"; }
source_text(){ local vg omg; vg=$(curl -4fsS --max-time 8 https://www.vpngate.net/api/iphone/ 2>/dev/null | awk -F, 'BEGIN{kr=0;total=0} !/^[$*#]/ && NF>14 {total++; if($7=="KR") kr++} END{print "VPNGate KR节点："kr" / 总节点："total}' || echo 'VPNGate 获取失败'); omg=$(curl -4fsS --max-time 8 'https://omgvpn.com/full/kr-south-korea-siheung-si-sk-broadband-co-ltd' 2>/dev/null | grep -o 'KR ~ SOUTH KOREA' | wc -l | awk '{print "OMG KR行："$1}' || echo 'OMG 获取失败'); printf '📡 <b>动态源状态</b>\n━━━━━━━━━━━━━━━\n%s\n%s' "$vg" "$omg"; }
handle(){ local text=$1; log "text=$text"; case "$text" in /start|菜单|menu) echo '✅ KR bot 在线。';; ⚡*) quick;; 📊*) panel 0;; 🔁*|📈*) panel 1;; 🧭*) quick;; 🅰️*) set_selector A;; 🅱️*) set_selector B;; ⚖️*) set_selector A;; 📜*) recent;; 📡*) source_text;; *更换A*) replace_slot A;; *更换B*) replace_slot B;; *) quick;; esac; }
main(){ log 'light bot start'; local off=0; while true; do local r payload; payload=$(jq -n --argjson off "$off" '{timeout:25,offset:$off}'); r=$(api getUpdates "$payload" 2>>"$LOG") || { log 'getUpdates failed'; sleep 5; continue; }; local n; n=$(echo "$r" | jq '.result|length' 2>/dev/null || echo 0); [ "$n" -eq 0 ] && continue; while read -r row; do local id text; id=$(echo "$row"|jq -r '.update_id'); text=$(echo "$row"|jq -r '.message.text // empty'); off=$((id+1)); [ -z "$text" ] && continue; send "$(handle "$text")"; done < <(echo "$r" | jq -c '.result[]'); done; }
main
