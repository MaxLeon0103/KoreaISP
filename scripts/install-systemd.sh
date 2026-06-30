#!/usr/bin/env bash
set -euo pipefail
install -d /root/kr-vpn/bin /root/kr-vpn/configs /root/kr-bot-v1
install -m 0755 kr-vpn/bin/*.py /root/kr-vpn/bin/
install -m 0644 kr-vpn/configs/*.json /root/kr-vpn/configs/ 2>/dev/null || true
install -m 0644 kr-vpn/configs/*.ovpn /root/kr-vpn/configs/ 2>/dev/null || true
install -m 0644 kr-vpn/quality_config.py /root/kr-vpn/quality_config.py
install -m 0755 kr-bot-v1/kr_tg_bot_light.sh /root/kr-bot-v1/kr_tg_bot_light.sh
echo "Review systemd/*.service.txt, then install service units/drop-ins manually."
echo "After install: systemctl daemon-reload && systemctl enable --now kr-single-primary-watchdog kr-tg-bot-v1 x-ui"
