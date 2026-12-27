# hass-whatsup-wacli-notifier

<img src="custom_components/wacli_notify/brand/icon.png" alt="WACLI notifier icon" width="112">

## About

This integration connects Home Assistant to WhatsApp through
[`wacli`](https://github.com/openclaw/wacli). Each configured contact or group
has a [Notify API](https://www.home-assistant.io/integrations/notify/) entity:
send text with `notify.send_message` or media with `wacli_notify.send_media`.
Messages received from configured chats become Home Assistant events, so your
automations can interpret them, act, and reply through the same notify entity.
The integration does not run arbitrary HA actions or an AI conversation agent.
See the [spec](spec.md) and [changelog](CHANGELOG.md).

## Why

- Use the same `notify.send_message` action as other Home Assistant notifiers.
- Control Home Assistant from WhatsApp through your own automations, with
  replies sent back through notify entities.

  <img src="docs/images/ha-bot-chat-example.png" alt="HA bot group chat with a command and reply" width="600">

- Assign a WhatsApp group or person to a notify entity for sending messages,
  and handle their replies through Home Assistant events.
- No separate service or container to manage; the paired session survives HA
  restarts.

<!-- ha-marketplace:exclude-start -->
## Install

Home Assistant must run on Linux x86_64 (amd64) or aarch64 (arm64).
The installer selects the matching verified static `wacli` binary.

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
6. To enable the built-in `/status` reply, open **Configure** on one group
   destination. Choose **One selected person in this group** or
   **All current members of this group**. Status access is disabled by default and is not available in
   one-to-one chats.
7. Send `/status` in that group to receive the integration version, destination
   types and names, and notify entity IDs. Messages sent from the paired phone
   qualify; messages sent by this installation are excluded to prevent reply loops.
<!-- ha-marketplace:exclude-end -->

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
  caption: "\U0001F6A8 Motion detected. See the snapshot."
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
integration entry and add `camera.lan` to **Allowed hostlist**:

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

### Incoming messages and status

Incoming messages from configured chats appear on Home Assistant's event bus
as `wacli_notify_message` events. An automation can react to the message and
reply with `notify.send_message` using that chat's notify entity. For example,
someone sends `ping` in a group, an HA automation receives the event, and the
group's notify entity sends back `pong`. Messages sent by this integration are
not fed back into HA, avoiding reply loops.

In a group with status access enabled, `/status` gets an automatic reply with
the integration version and configured destination types, names, and notify
entity IDs. No HA automation is needed for that reply. Other slash text remains
an ordinary message and does not invoke an integration command. See the
[spec](spec.md) for the event fields and security model.

### Reply bot for ordinary text

This automation demonstrates a two-way bot without a cloud model. It replies
`pong` to an ordinary `ping` message in one configured group. Replace
`YOUR_GROUP_JID@g.us` with the `chat_jid` from a
`wacli_notify_message` event and replace the notify entity with that group's
entity ID:

```yaml
alias: WhatsApp Group Ping Bot
triggers:
  - trigger: event
    event_type: wacli_notify_message
    event_data:
      chat_jid: YOUR_GROUP_JID@g.us
conditions:
  - condition: template
    value_template: >-
      {{ trigger.event.data.text | lower | trim == 'ping' }}
actions:
  - action: notify.send_message
    target:
      entity_id: notify.whatsapp_home
    data:
      message: pong
mode: single
```

### Optional natural-language reply bot

If you have a dedicated, read-only HA conversation agent, pass ordinary group
messages to [`conversation.process`](https://www.home-assistant.io/actions/conversation.process/)
and send its reply back to that group. Replace both JIDs and the entity IDs
with values from your own HA setup. `YOUR_APPROVED_SENDER_JID` should be the
`sender_jid` shown in a received `wacli_notify_message` event. Do not use an
agent that can control security-sensitive devices.

```yaml
alias: WhatsApp Read-only Conversation Bot
triggers:
  - trigger: event
    event_type: wacli_notify_message
    event_data:
      chat_jid: YOUR_GROUP_JID@g.us
      sender_jid: YOUR_APPROVED_SENDER_JID
conditions:
  - condition: template
    value_template: >-
      {{ trigger.event.data.text | trim != '' and
         not (trigger.event.data.text | trim).startswith('/') }}
actions:
  - action: conversation.process
    data:
      agent_id: conversation.read_only_agent
      text: "{{ trigger.event.data.text }}"
    response_variable: agent_response
  - action: notify.send_message
    target:
      entity_id: notify.whatsapp_home
    data:
      message: "{{ agent_response.response.speech.plain.speech }}"
mode: single
```

The conversation agent is separate HA configuration; this integration only
delivers the message and sends the reply. It does not require a cloud model,
but the agent you choose may use one. The filter excludes slash text so
`/status` remains the integration's built-in reply.

### Built-in status

The integration replies to an authorized `/status` in its configured group:

```text
Integration: hass-whatsup-wacli-notifier
Version: YYYY.MM.DD
Destinations (2):
- Group: Home Automation Alerts -> notify.whatsapp_home
- Person: Alex -> notify.whatsapp_person
```

It does not attempt to discover automations or scripts that use those entities.
Older automations listening for `wacli_notify_command` will no longer receive
`/status`; you can remove an old status-reply automation after upgrading.
