# KoreaISP

KoreaISP is a low-memory Korean ISP landing-IP stack for x-ui / Xray clients. It runs two Korean OpenVPN landing lines (A/B), exposes each line as a local SOCKS endpoint, and routes x-ui outbound traffic through exactly one active selector while keeping the second line online as hot standby. A lightweight Telegram panel bot provides status, manual switching, replacement, and source diagnostics.

> This repository is a sanitized operational backup. Secrets, runtime state, logs, Telegram offsets, API caches, and host-specific private credentials are intentionally excluded or replaced with placeholders.

## Architecture

```text
Client -> x-ui / Xray inbound -> proxy-balancer selector=[one tag only]
  -> proxy-master -> 127.0.0.1:1080 -> OpenVPN A -> Korean ISP exit
  OR
  -> proxy-slave  -> 127.0.0.1:1090 -> OpenVPN B -> Korean ISP exit

Telegram bot -> kr_host_manager.py / state files / x-ui selector
Watchdog     -> probes A/B SOCKS + Google 204, switches/repairs when needed
```

Important semantics:

- A/B are **primary + hot standby**, not random load balancing.
- x-ui selector must contain exactly one tag: `proxy-master` or `proxy-slave`.
- B stays online as hot standby but should not carry user traffic unless selected.
- On tiny hosts, the Python Telegram bot is replaced with a shell bot to avoid OOM.

## Current production baseline captured

- Host class: Debian 13 arm64 LXC/container-style VPS.
- Memory class: about 244 MiB, no usable swap.
- No Docker dependency.
- `/dev/net/tun` is expected.
- Active local SOCKS ports:
  - A: `127.0.0.1:1080`
  - B: `127.0.0.1:1090`
- x-ui panel port on the captured host was `4262`; SSH was a separate high port. Do not assume these ports on restore.

## Repository layout

```text
kr-vpn/bin/kr_host_manager.py              # Candidate fetch, pre-screen, OpenVPN deploy, xray SOCKS startup
kr-vpn/bin/kr_single_primary_watchdog.py   # Single-selector A/B watchdog and failover/repair loop
kr-vpn/bin/kr_vpn_manager.py               # Earlier/netns-oriented manager, kept for reference
kr-vpn/configs/*.ovpn                      # Sanitized captured OpenVPN configs/templates
kr-vpn/configs/xray-A.json                 # Local SOCKS helper config for A
kr-vpn/configs/xray-B.json                 # Local SOCKS helper config for B
kr-vpn/quality_config.py                   # Sanitized quality provider config
kr-bot-v1/kr_tg_bot_light.sh               # Lightweight Telegram panel bot
kr-bot-v1/kr_tg_bot.py                     # Original Python bot retained as reference, not recommended on 244M RAM hosts
systemd/*.service.txt                      # Captured systemd unit/drop-in text
config/*.example.*                         # Secret/config templates
docs/runtime-samples/                      # Sanitized runtime state examples
scripts/install-systemd.sh                 # Helper installer skeleton
```

## What is intentionally excluded

- Telegram bot tokens and chat credentials
- GitHub tokens and API keys
- OpenVPN auth files
- `/root/kr-vpn/state/` live state and PID files
- logs and caches
- historical `.bak*` files and backup directories
- pycache and compiled files
- x-ui database and certificates/private keys

## Restore / deployment guide

### 1. Prepare the target host

Recommended minimum for stable A/B hot standby:

- Debian 12/13 or compatible Linux
- `aarch64` or `x86_64` with matching xray binary
- 512 MiB RAM minimum; 1 GiB preferred
- `/dev/net/tun` available
- root or equivalent privileges
- Installed packages:

```bash
apt update
apt install -y openvpn curl jq python3 iproute2 systemd
```

For 244 MiB hosts, keep the lightweight shell bot and disable non-essential daemons such as `exim4`, `fail2ban`, or monitoring agents unless you have memory headroom.

### 2. Install x-ui / Xray

Install x-ui or 3x-ui first and create the inbound you want clients to use. Then ensure the generated Xray routing contains:

- Outbounds tagged `proxy-master` and `proxy-slave`
- A balancer tagged `proxy-balancer`
- Selector with exactly one current tag

Example selector state:

```json
{
  "tag": "proxy-balancer",
  "selector": ["proxy-master"]
}
```

Do **not** use random strategy for this stack.

### 3. Copy project files

```bash
mkdir -p /root/kr-vpn/bin /root/kr-vpn/configs /root/kr-bot-v1
cp -a kr-vpn/bin/*.py /root/kr-vpn/bin/
cp -a kr-vpn/configs/*.json /root/kr-vpn/configs/
cp -a kr-vpn/configs/*.ovpn /root/kr-vpn/configs/
cp -a kr-vpn/quality_config.py /root/kr-vpn/quality_config.py
cp -a kr-bot-v1/kr_tg_bot_light.sh /root/kr-bot-v1/
chmod +x /root/kr-vpn/bin/*.py /root/kr-bot-v1/kr_tg_bot_light.sh
```

### 4. Restore secrets privately

Create `/root/kr-vpn/configs/auth.txt` manually if using VPNGate-style auth:

```text
vpn
vpn
```

Edit `/root/kr-vpn/quality_config.py` and fill private keys from `config/quality_config.example.py`.

Edit `/root/kr-bot-v1/kr_tg_bot_light.sh` and set:

```bash
TOKEN='<telegram bot token>'
CHAT_ID='<your chat id>'
```

Never commit these values.

### 5. Configure systemd

Use `systemd/*.service.txt` as captured references. Install clean units, then reload:

```bash
systemctl daemon-reload
systemctl enable --now kr-single-primary-watchdog.service
systemctl enable --now kr-tg-bot-v1.service
systemctl enable --now x-ui.service
```

On tiny hosts, recommended limits:

```ini
# kr-tg-bot-v1.service
MemoryMax=45M
CPUQuota=20%
TasksMax=25

# kr-single-primary-watchdog.service
MemoryMax=55M
CPUQuota=25%
TasksMax=35
Environment=KR_WD_INTERVAL=90
Environment=KR_WD_DEPLOY_TIMEOUT=300

# x-ui.service
MemoryMax=150M
CPUQuota=80%
OOMScoreAdjust=-100

# ssh.service
OOMScoreAdjust=-900
```

### 6. Deploy or refresh A/B lines

```bash
cd /root/kr-vpn
python3 /root/kr-vpn/bin/kr_host_manager.py deploy A
python3 /root/kr-vpn/bin/kr_host_manager.py deploy B
```

Verify:

```bash
curl -4sS --socks5-hostname 127.0.0.1:1080 --max-time 10 https://api.ipify.org; echo
curl -4sS -o /dev/null -w '%{http_code}
' --socks5-hostname 127.0.0.1:1080 --max-time 10 https://www.google.com/generate_204

curl -4sS --socks5-hostname 127.0.0.1:1090 --max-time 10 https://api.ipify.org; echo
curl -4sS -o /dev/null -w '%{http_code}
' --socks5-hostname 127.0.0.1:1090 --max-time 10 https://www.google.com/generate_204
```

Both lines should return Korean IPs and `204`.

### 7. Telegram bot verification

```bash
systemctl status kr-tg-bot-v1.service --no-pager
tail -50 /root/kr-bot-v1/bot.log
```

Use `getWebhookInfo` to confirm no webhook conflicts when using polling:

```bash
curl -s "https://api.telegram.org/bot${TOKEN}/getWebhookInfo"
```

If the bot is active but silent, check:

- token is not redacted or placeholder
- only one polling process exists
- no `409 Conflict` from another `getUpdates` process
- `pending_update_count` and bot log text entries

## Operating notes

### A/B failover

The watchdog probes real SOCKS egress and Google 204. If active A fails and B is healthy, it switches the x-ui selector to B. If both fail, it repairs/deploys candidates sequentially.

### Quality gates

The captured stack uses conservative Korean ISP screening:

- proxycheck risk/proxy indicators
- ipregistry VPN/proxy/anonymous/Tor/relay/cloud indicators when available
- ipdata threats after final landing checks
- real OpenVPN + SOCKS + Google 204 verification before accepting a line

Entry IP and final landing IP can differ; the final landing IP is authoritative.

### Low-memory policy

On 244 MiB hosts:

- keep the shell bot, not the Python bot
- disable nonessential daemons
- do not run large all-candidate scans
- keep candidate source limits and request timeouts small
- protect SSH with `OOMScoreAdjust=-900`

## Troubleshooting

### Bot active but no replies

```bash
systemctl status kr-tg-bot-v1.service --no-pager
tail -80 /root/kr-bot-v1/bot.log
ps -eo pid,args | grep -E 'kr_tg_bot|getUpdates' | grep -v grep
curl -s "https://api.telegram.org/bot${TOKEN}/getWebhookInfo"
```

Common causes:

- token still equals `<TELEGRAM_BOT_TOKEN>`
- another getUpdates consumer causes 409 Conflict
- webhook is set while polling is used
- script syntax broke after editing

### SSH or bot OOM

```bash
journalctl -p warning --since '1 hour ago' | grep -Ei 'oom|killed'
free -h
ps -eo pid,pcpu,pmem,rss,args --sort=-rss | head -30
```

Disable nonessential services or reduce to cold standby if the host is too small.

### x-ui selector reverted

Some x-ui/3x-ui versions regenerate config. Verify after restart:

```bash
python3 - <<'PY'
import json
c=json.load(open('/usr/local/x-ui/bin/config.json'))
print(json.dumps(c.get('routing',{}).get('balancers',[]), indent=2))
PY
```

Selector must be exactly one tag.

## Security warnings

- Do not publish real Telegram tokens, GitHub PATs, x-ui DBs, private keys, or API keys.
- Do not run a second bot polling process for diagnostics; it causes Telegram 409 Conflict.
- Do not push live logs or state files; they can contain IPs, offsets, and operational details.
- Always back up production files before restoring a snapshot.
