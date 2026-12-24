# Changelog

## 2026.12.24

- Native Home Assistant notify entities for joined WhatsApp groups and synced
  contacts, sharing one paired sender.
- Phone-code pairing and reauthentication through the Home Assistant UI;
  existing group entries migrate without changing their notify entity IDs.
- Text through `notify.send_message` and images, video, audio, or documents
  through `wacli_notify.send_media`, with a 20 MiB limit.
- HA media sources, approved local files, public HTTPS URLs, and exact-host
  allowlisting for private-LAN media URLs.
- Plain-text validation, bounded CLI calls, and explicit ambiguous-send errors.
- Pinned static Linux amd64 `wacli` build with SHA-256 verification and persistent session storage.
- Local integration icon for Home Assistant's Devices & services UI.
- Automated PR beta builds and reviewer-gated official release promotion.
- Marketplace and HACS source installation with a pinned static binary;
  release ZIPs remain available for manual installation.
