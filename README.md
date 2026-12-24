# hass-whatsup-wacli-notifier

<img src="custom_components/wacli_notify/brand/icon.png" alt="WACLI notifier icon" width="112">

## About

A send-only Home Assistant notify entity for one WhatsApp group, powered by
[`wacli`](https://github.com/openclaw/wacli). It sends plain text; inbound
messages, commands and media are not supported.

## Why

- No extra Python package, sidecar container or continuously running listener.
- A Linux amd64 static binary built in public CI from a pinned upstream `wacli`
  source commit, with a checked SHA-256 before installation.
- Pairing and group selection in the Home Assistant UI; the session stays in
  HA's configuration directory across restarts and upgrades.
- Explicit failures for invalid input, missing pairing and uncertain sends.

This is **not** an upstream-published `wacli` binary or an official WhatsApp
integration. It needs WhatsApp connectivity and a one-time GitHub artifact
download during setup. Server acceptance is not proof of phone delivery, so
keep another channel for critical alerts.

The integration source is MIT-licensed. Release assets include the separate
upstream MIT license notice for `wacli`.

## Install

Requires a Home Assistant instance running on Linux x86_64 with a writable
configuration directory that permits executing the installed binary. This can
be Home Assistant OS, Container, Supervised, or Core; the installation method
does not determine the path. HACS installation is not supported yet.

1. Find your HA configuration directory, the folder containing
   `configuration.yaml`. It is often `/config` for HA OS or Container, but can
   be elsewhere for a Core installation.
2. Download `hass-whatsup-wacli-notifier.zip` from a reviewed
   [release](https://github.com/mike-dubman/hass-whatsup-wacli-notifier/releases).
   Extract the ZIP into that configuration directory, preserving its paths.
   Check that `custom_components/wacli_notify/manifest.json` exists there.
   Use a beta prerelease only for non-critical testing.
3. Restart Home Assistant and add **hass-whatsup-wacli-notifier** under
   **Settings > Devices & services**.
4. Enter the sender number in international format, complete phone-code pairing,
   and choose a WhatsApp group that account has joined.
5. Use `notify.send_message` with the new notify entity for a non-critical test.
   Confirm another group member receives it before using it in automations.

The notify action accepts plain text and an optional title. It rejects media;
the recipient cannot be changed per message. The integration adds no device
triggers or conditions.

The binary and session live under `wacli/bin/` and `wacli/store/` inside the
configuration directory. Protect HA backups because the store contains session
keys. To remove the integration, delete it in Devices & services and remove
`custom_components/wacli_notify/` from that directory. If retiring the paired
device too, unlink it in WhatsApp before deleting its `wacli/` directory.

Maintainers: see [release.md](release.md) for beta and official release steps.
