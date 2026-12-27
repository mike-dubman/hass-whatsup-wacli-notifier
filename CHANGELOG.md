# Changelog

## 2026.12.27

- Add Marketplace catalog and hassfest validation in CI, with required
  integration metadata and a config-entry-only schema.
- Classify the integration as a cloud chat app for Marketplace browsing.
- Clarify the currently supported Home Assistant host architecture.
- Add native ARM64 builds and checksummed artifacts alongside amd64.
- Ship a 256x256 integration icon for Home Assistant brand validation.

## Unreleased

- Replace household-specific slash-command events with a built-in, authorized
  `/status` reply showing integration version, destination types and names, and
  registered notify entities.
- Keep other slash text as ordinary message events; remove the command event
  to avoid duplicate replies from older status automations.
- Simplify inbound documentation and status-access wording.

## 2026.12.25

- Supervised inbound `wacli sync --follow` listener with signed, loopback-only
  callbacks and bounded recent-message events for configured chats.
- Explicit group-and-sender approval, or live-verified all-member group access,
  for boiler, gate, and test command events;
  commands remain HA automation events, not direct service calls.
- Read-only `/status` command event and HA automation example for testing the
  receive/reply path without device integrations.
- Persistent duplicate suppression for command IDs and private webhook secret.
- Read-only same-account message feed that distinguishes phone/linked-device
  commands from sends made by this installation.
- Contact picker reads the running sync store without a conflicting refresh and
  includes larger synced contact lists.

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
