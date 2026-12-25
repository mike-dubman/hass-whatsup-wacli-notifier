# hass-whatsup-wacli-notifier

<img src="custom_components/wacli_notify/brand/icon.png" alt="WACLI notifier icon" width="112">

## About

This integration connects Home Assistant to WhatsApp through
[`wacli`](https://github.com/openclaw/wacli). Each configured contact or group
has a [Notify API](https://www.home-assistant.io/integrations/notify/) entity:
send text with `notify.send_message` or media with `wacli_notify.send_media`.
Messages received from configured chats become Home Assistant events, so your
automations can interpret them, act, and reply through the same notify entity.
The integration does not run actions or an AI conversation agent by itself.
See the [spec](spec.md) and [changelog](CHANGELOG.md).

## Why

- Use the same `notify.send_message` action as other Home Assistant notifiers.
- Build two-way WhatsApp automations from receive events and notify replies.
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
6. To enable command events, open **Configure** on one group destination and
   choose **One selected person in this group** or **All current members of this
   group**. The latter includes gate commands: adding a group member grants
   them command access. Commands are disabled by default and never accepted
   from one-to-one chats.
7. Send `/status` in that group and use the read-only example below to verify
   a receive-and-reply automation. Messages sent from the paired phone qualify;
   messages sent by this installation are excluded to prevent reply loops.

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

### Incoming messages and commands

The integration runs one supervised `wacli sync --follow` listener for the
paired sender. Recent messages from configured chats produce
`wacli_notify_message` events with `entry_id`, `chat_jid`, `sender_jid`,
`message_id`, `timestamp`, `text`, and `media_type`. Messages from other chats
and sends made by this `wacli` installation are ignored. Messages sent from a
phone or other linked device on the same account can be received. A recognized `/boiler`, `/wicket`, `/gate`,
`/test`, `/loop`, or `/status` message also produces `wacli_notify_command` only
when command access is enabled for that group. **One selected person** accepts
only that synced contact. **All current members** checks live group membership
for every recognized command and rejects the command if the lookup fails.
Direct chats never produce command events. Same-account messages use `wacli`'s
read-only message-wait feed, which excludes this installation's own sends;
other incoming messages continue through the signed local webhook. The
command event adds `command`, an `args` list, and `chat_id: wacli` for shared
HA reply scripts. Group administrators
must treat membership changes as physical-access changes when gate automations
consume these events.

Receiving an event does not execute a Home Assistant action or send a reply.
Connect the authorized command event to your own HA automation or script, and
use the group's notify entity for replies. Do not use the general message event
to open a gate. The listener accepts only signed callbacks from local loopback;
callbacks older than 10 minutes are ignored. WhatsApp history and webhook
delivery are best effort, so this is not a guaranteed command queue.

### Reply bot for ordinary text

This automation demonstrates a two-way, read-only bot without a cloud model.
It responds to an ordinary `status` or `how is HA?` message in one configured
group; slash commands continue through the separate authorized command event.
Replace `YOUR_GROUP_JID@g.us` with the `chat_jid` from a
`wacli_notify_message` event and replace the notify entity with that group's
entity ID:

```yaml
alias: WhatsApp Group Status Bot
triggers:
  - trigger: event
    event_type: wacli_notify_message
    event_data:
      chat_jid: YOUR_GROUP_JID@g.us
conditions:
  - condition: template
    value_template: >-
      {{ trigger.event.data.text | lower | trim in ['status', 'how is ha?'] }}
actions:
  - action: notify.send_message
    target:
      entity_id: notify.whatsapp_home
    data:
      message: >-
        Home Assistant is responding at {{ now().strftime('%Y-%m-%d %H:%M:%S') }}.
        Entities: {{ states | count }}.
mode: single
```

### Optional natural-language reply bot

If you have a dedicated, read-only HA conversation agent, pass ordinary group
messages to [`conversation.process`](https://www.home-assistant.io/actions/conversation.process/)
and send its reply back to that group. Replace both JIDs and the entity IDs
with values from your own HA setup. `YOUR_APPROVED_SENDER_JID` should be the
`sender_jid` shown in a received `wacli_notify_message` event. Do not use an
agent that can control gates or other security-sensitive devices.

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
but the agent you choose may use one. The filter excludes slash commands so
they remain on the separately authorized `wacli_notify_command` path.

### Read-only status example

The integration authenticates the sender and emits the command event; your HA
automation decides what to do with it. This example replies to `/status` in
the approved group without controlling any device. Replace the notify entity
with your group's entity ID:

```yaml
alias: WhatsApp Status Reply
triggers:
  - trigger: event
    event_type: wacli_notify_command
    event_data:
      command: /status
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.chat_id == 'wacli' and trigger.event.data.args | length == 0 }}"
actions:
  - action: notify.send_message
    target:
      entity_id: notify.whatsapp_home
    data:
      message: >-
        Home Assistant is responding at {{ now().strftime('%Y-%m-%d %H:%M:%S') }}.
        Entities: {{ states | count }};
        unavailable: {{ states | selectattr('state', 'eq', 'unavailable') | list | count }}.
mode: single
```
