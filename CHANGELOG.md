# Changelog

## Unreleased

- Multiple WhatsApp destinations, each with its own notify entity, using one paired sender.
- Select joined groups or synced contacts in Home Assistant; existing group entries migrate in place.
- `wacli_notify.send_media` sends images, video, audio, or documents from approved HA media sources, local files, or bounded URLs.
- Per-destination exact-host allowlisting for private-LAN media URLs.

## 2026.12.24

- Initial send-only Home Assistant notify entity for one WhatsApp group.
- Phone-code pairing and reauthentication through the Home Assistant UI.
- Plain-text validation, bounded CLI calls, and explicit ambiguous-send errors.
- Pinned static Linux amd64 `wacli` build with SHA-256 verification and persistent session storage.
- Local integration icon for Home Assistant's Devices & services UI.
- Automated PR beta builds and reviewer-gated official release promotion.
- Marketplace and HACS source installation with a pinned static binary;
  release ZIPs remain available for manual installation.
