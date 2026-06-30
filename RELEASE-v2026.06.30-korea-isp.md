# KoreaISP v2026.06.30

This release is a sanitized operational backup of the Korean ISP landing-IP VPN stack.

## Included

- `/root/kr-vpn/bin` management scripts
- local xray SOCKS helper configs
- OpenVPN config templates/snapshots with secrets removed
- lightweight Telegram bot
- systemd service references and resource-limit notes
- detailed README restore and troubleshooting guide

## Validation performed before backup

- A SOCKS `127.0.0.1:1080` returned Korean exit IP and Google 204.
- B SOCKS `127.0.0.1:1090` returned Korean exit IP and Google 204.
- x-ui, watchdog, and lightweight bot services were active.
- Repository was sanitized for tokens/API keys/private material.

## Restore warnings

Secrets must be restored privately. Do not deploy directly with placeholder tokens. Verify x-ui selector persistence and A/B SOCKS egress before exposing clients.
