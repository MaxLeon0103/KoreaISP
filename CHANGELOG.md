# Changelog

## v2026.06.30-korea-isp

- Initial sanitized GitHub backup of the KoreaISP VPN landing stack.
- Includes host-tun OpenVPN A/B manager, single-selector watchdog, lightweight Telegram bot, systemd references, sanitized xray/OpenVPN configs, and restore documentation.
- Documents low-memory hardening for 244 MiB hosts and A/B hot standby semantics.
- Excludes secrets, logs, caches, runtime state, historical backups, and private credentials.
