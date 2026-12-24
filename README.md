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

## Send media

Use **Developer tools > Actions > `wacli_notify.send_media`** with the notify
entity for the destination. For example:

```yaml
action: wacli_notify.send_media
data:
  entity_id: notify.whatsapp_home
  source: /media/camera.jpg
  caption: Camera snapshot
  mode: image
```

`source` can be an HA media-source ID, an HA-allowed local file, or a direct
HTTP(S) URL. The maximum file size is 20 MiB. Public URLs require HTTPS. To
use a private-LAN camera URL, open **Configure** on that destination's
integration entry and add its exact hostname or IP to **Allowed private media
hosts**. Redirects and URLs with credentials are rejected. `mode: image` or
`video` displays inline; `document` sends an attachment. The same action works
in automations and scripts.
