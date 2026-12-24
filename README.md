# hass-whatsup-wacli-notifier

<img src="custom_components/wacli_notify/brand/icon.png" alt="WACLI notifier icon" width="112">

## About

Home Assistant automations and scripts use its
[Notify API](https://www.home-assistant.io/integrations/notify/) to send alerts
through configured notification channels. This integration adds WhatsApp
contacts and groups as destinations using [`wacli`](https://github.com/openclaw/wacli).
Each configured destination has its own notify entity. Text uses
`notify.send_message`; images, video, audio, and documents use
`wacli_notify.send_media`. Receiving WhatsApp messages in Home Assistant is
planned for a future release. See the [spec](spec.md) for the design and the
[changelog](CHANGELOG.md) for available features.

## Why

- Use the same `notify.send_message` action as other Home Assistant notifiers.
- Pair one sender and choose synced contacts or joined groups in the Home Assistant UI.
- No separate service or container to manage; the paired session survives HA
  restarts.

## Install

1. In Home Assistant, open **Settings > Marketplace > Add from link**. Enter
   `https://github.com/mike-dubman/hass-whatsup-wacli-notifier` and select
   **Add**. Connect your GitHub account if the Marketplace prompts you.
2. Open **hass-whatsup-wacli-notifier** in the Marketplace and select
   **Install**. Confirm the version and select **Install** again. To test a PR
   beta instead, use the repository menu's **Install another version** option.
   Marketplace labels `main` by commit hash and PR betas by a tag containing
   `beta` and the source commit hash.
3. If setup does not open after installation, go to
   **Settings > Devices & services > Add integration** and select
   **hass-whatsup-wacli-notifier**. Restart Home Assistant first if prompted.
4. Enter the sender phone number in international format, complete pairing on
   that phone, and select a joined group or synced contact. To add another
   destination, use **Add integration** again with the same sender number.
5. Send a test message with
   [`notify.send_message`](https://www.home-assistant.io/actions/notify.send_message/).
   You can use the same action and notify entity in Home Assistant automations
   and scripts to send WhatsApp messages.

## Examples

Replace `notify.whatsapp_home` with the notify entity for your selected group
or contact. These actions work in Developer tools, automations, and scripts.

### Text message

Use Home Assistant's native notify action:

```yaml
action: notify.send_message
target:
  entity_id: notify.whatsapp_home
data:
  message: "\U0001F6A8 The garage door is open."
```

The `\U0001F6A8` YAML escape sends a siren emoji. Unicode emoji also work in
media captions.

### Inline image

Use a Home Assistant media-source ID and `mode: image`:

```yaml
action: wacli_notify.send_media
data:
  entity_id: notify.whatsapp_home
  source: media-source://media_source/local/camera.jpg
  mode: image
```

For inline video, use a video file and `mode: video`. For audio, use
`mode: audio` with an audio file. If `mode` is omitted, it defaults to `auto`.

### Text and media together

Add `caption` to send text with one image, video, or document in the same
WhatsApp message:

```yaml
action: wacli_notify.send_media
data:
  entity_id: notify.whatsapp_home
  source: /media/camera.jpg
  mode: image
  caption: "\U0001F6A8 Motion detected at the gate. See the snapshot."
```

### File attachment

Use an HA-allowed local path and `mode: document`:

```yaml
action: wacli_notify.send_media
data:
  entity_id: notify.whatsapp_home
  source: /media/report.pdf
  caption: Daily report
  mode: document
  filename: report.pdf
```

### Media from a URL

For a private-LAN camera URL, first open **Configure** on that destination's
integration entry and add `camera.lan` to **Allowed private media hosts**:

```yaml
action: wacli_notify.send_media
data:
  entity_id: notify.whatsapp_home
  source: http://camera.lan/snapshot.jpg
  caption: Camera snapshot
  mode: image
```

Public media URLs must use HTTPS and do not need an allowlist entry. Media is
limited to 20 MiB; redirects and URLs with credentials are rejected. The media
action sends to exactly one configured notify entity and does not accept a
recipient override.

Stickers are not currently exposed by this integration. Upstream `wacli` has a
separate sticker command; `wacli_notify.send_media` does not invoke it.
