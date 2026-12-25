# hass-whatsup-wacli-notifier

## Summary

Provide two-way WhatsApp transport for Home Assistant through a locally
installed `wacli` binary. Each configured destination has a native notify
entity for outbound messages; incoming messages become HA events for
automations to handle and reply to. Pairing survives HA upgrades. The
integration does not execute HA actions or run a conversation agent itself.

## Approach

1. Pair one WhatsApp sender and create separate entries for synced contacts
   or joined groups. Each entry owns a stable notify entity.
2. Build pinned upstream source as a static Linux amd64 artifact in CI,
   publish it with an integration release, then prove that it executes in a
   supported Home Assistant instance and persists in its configuration directory
   without broader permissions.
3. Keep the executable and paired session separate from integration source and
   from each other. Serialize bounded CLI sends. Run supervised inbound feeds
   and publish authenticated, deduplicated events for configured chats.
4. Require explicit `/status` access approval for one group. The integration
   replies with its version and notify entity IDs; other received messages
   remain events for HA automations to handle.
5. Validate failure behavior with automated tests and real send/receive checks
   on a non-production instance before deploying more broadly.

## Current scope

### Destinations and outbound messages

- Keep one paired sender and one private `wacli` store per HA instance. Allow
  multiple config entries, each bound to one approved group JID or one contact
  chosen from the paired account's synced contacts. Reject duplicate destination
  entries and a second sender. Each entry owns one stable notify entity; existing
  group entries migrate without changing their entity unique ID or pairing.
- Text continues through `notify.send_message`, targeting the entity for that
  destination. Home Assistant's notify action has no media fields, so register
  `wacli_notify.send_media` with one notify `entity_id`, one `source`, optional
  caption, optional safe filename, and mode `auto|image|video|audio|document`.
  Image/video modes appear inline in WhatsApp; document mode is an attachment.
  The action must never accept an arbitrary recipient override.
- `source` may be an HA `media-source://` identifier, an HA-allowed local path,
  or a URL. Copy it to a private temporary file before invoking `wacli send
  file`, enforce a 20 MiB cap and bounded fetch/send time, and delete the
  temporary file in `finally`. Never log the URL, path, caption, or contact JID.
- Public URLs require HTTPS. Private-LAN HTTP(S) hosts require an exact host
  entry in that destination's options; no wildcards, credentials in URLs, or
  redirects. Block loopback, link-local, multicast and unspecified addresses.
  Resolve the host through a connector that pins and checks the chosen IP so
  DNS rebinding cannot bypass the rule. Never fetch arbitrary URLs from
  WhatsApp messages or untrusted inbound content.
- Share one client and send lock across entries. On re-pair, preserve every
  destination and reload entries so unavailable notify entities recover.
  Removing one entry must not remove the shared paired store. A send timeout
  remains an unknown outcome, not an automatic retry.
- A successful send means WhatsApp accepted the message, not that any recipient
  received or read it. Critical alerts retain an independent notification path.
- Preserve WhatsApp's lightweight text formatting; do not render HTML or
  convert arbitrary Markdown into WhatsApp syntax.

### Inbound events and built-in status

- One supervised `sync --follow` process shares the paired store across all
  destinations. It posts message webhooks only to HA loopback using a private
  on-disk HMAC secret. The unauthenticated HA HTTP view requires both loopback
  origin and a valid signature over the exact bounded request body.
- A read-only `messages wait --exclude-local-sends` process receives messages
  sent from the paired account's phone or other linked devices. Only these
  same-account messages are accepted from this feed; sends made by this `wacli`
  installation are excluded by its durable local-send marker. A shared message
  ID deduplicator covers the webhook and wait feeds.
- Publish `wacli_notify_message` only for configured chats, incoming messages,
  and timestamps no older than 10 minutes. Reply automatically to exact
  `/status` only in one status-enabled group. An explicit option authorizes
  either one selected synced contact in that group or all of its current
  members. The all-member mode must verify membership live for each request
  and fail closed if that lookup fails or is incomplete. Direct chats cannot
  request status. The reply reports the installed integration version and each
  configured destination's type, display name, and notify entity ID, not
  automations or scripts. It never exposes phone numbers or JIDs. No command event
  is emitted, so older event-based status automations cannot send a duplicate.
- Suppress duplicate `(chat, message ID)` pairs with a bounded, persisted hash
  cache. On process exit, reconnect with bounded backoff; on logout, request
  reauthentication. Cap the local wacli store at 50,000 messages and 500 MiB.
  Webhook delivery and deduplication are best effort, not an exactly-once queue.
- The integration emits ordinary-message events and sends its own status
  reply; it does not execute HA device actions. No incoming text becomes an
  arbitrary service call.
- Automations can implement a reply bot using `wacli_notify_message` for
  harmless text and reply through the group's notify entity. A conversation agent is optional
  HA configuration, not part of this integration. It must not receive
  unrestricted authority over gates or other security-sensitive devices.
- Do not track delivery receipts or ingest inbound media. Events and replies
  are best effort, not a guaranteed command queue.

## Recipient model

- Pair one sender account per HA instance. Configure multiple destinations
  from that account's joined groups and synced contacts, one per entry. Use
  the stable JID, not the mutable display name, for the entity unique ID.
- Group membership is managed in WhatsApp, not in HA. The paired phone may
  send messages to a configured group; the local `wacli` installation's own
  sends are excluded from inbound events to prevent reply loops.
- Neither `notify.send_message` data nor message text may override an entry's
  configured destination. Multiple paired sender accounts are out of scope.

## Installation and storage

- Storage decision: use HA's configuration directory; no additional
  container volume or external secret service is required. Do not place the
  session in HA's managed `.storage` directory or in a web-served directory.
- The integration repository contains source, tests, and pinned binary metadata,
  not a vendored `wacli` executable.
- During explicit setup, select a supported architecture and download one pinned
  binary artifact. Verify its SHA-256 against a value shipped with the integration
  before installation. Never fetch an unpinned `latest` release at runtime.
- The upstream Linux release is glibc-linked and cannot run in Alpine-based
  HA containers. CI builds an amd64 musl-static artifact from pinned upstream
  commit `9ea2306036d44679a6b5f7ebb9c0b832d2cb048d`, verifies no ELF
  interpreter, and ships its checksum in the integration release ZIP. Do not
  silently fall back to an unverified dynamic binary. Other architectures need
  their own reviewed builds.
- Install the executable under `wacli/bin/` and keep the authenticated
  store under `wacli/store/`, relative to HA's configuration directory. Both
  survive HA restarts and upgrades. A
  binary update must never replace or remove the store.
- Require owner-only permissions on the store and test that HA's configuration
  directory permits execution and SQLite locking. Create the store with mode `0700` and session
  files with mode `0600`; never relax those permissions to fix setup. If a check
  fails, stop setup with a clear error rather than changing broad filesystem
  permissions.
- Treat HA configuration backups and any host-level copies of that directory as
  containing WhatsApp session keys. Protect them accordingly; after a restore,
  verify the session and re-pair if it is no longer valid. Keep the store out of
  Git, diagnostics exports, and ordinary log output.
- After setup, normal startup and sending do not depend on GitHub availability.
  Binary updates are explicit, verified, and tested separately from integration
  updates.

## Pairing and lifecycle

- The HA config flow first installs and verifies the binary, then starts
  `wacli auth --phone ... --events` for phone-code pairing. Show the code only in
  the authenticated HA flow, and do not log it.
- Confirm pairing with `wacli auth status --json` before creating active notify
  entities. Keep initial sync bounded so onboarding cannot grow the store without
  limit. Add QR pairing later if the HA flow can refresh expiring QR payloads.
- Detect revoked or missing sessions and mark the entities unavailable. Offer a
  re-pair flow that preserves recipient configuration.
- Never log session keys, pairing codes, full phone numbers, or message contents
  in routine diagnostics.

## Sending and errors

- Validate outbound text before invoking `wacli`: reject empty/all-whitespace
  messages, NUL and unsupported control characters, and messages over a
  documented size limit. Normalize line endings, but preserve meaningful
  whitespace, Hebrew, emoji, and WhatsApp formatting markers. Report rejected
  input rather than silently stripping content.
- Pass text as a single argument to `wacli send text --message` without a shell
  or `--message-escapes`. Use `--no-preview` by default so URLs remain clickable
  text without causing an implicit network fetch for link metadata.
- Allow WhatsApp's native text markers, such as `*bold*`, `_italic_`,
  `~strikethrough~`, and backtick-based monospace. Do not claim support for
  HTML or full Markdown, and do not escape valid formatting markers away.
- Do not put raw message text or recipient identifiers in routine logs, error
  messages, or diagnostics exports.
- Invoke the binary with an argument array, never a shell string. Serialize
  sends sharing a store, enforce a bounded timeout, and parse machine-readable
  results and exit status.
- A successful `wacli` send confirms WhatsApp server acceptance, not delivery
  to the recipient device. Do not mark a notification as delivered based only on
  `sent: true`.
- Surface authentication, connection, timeout, and recipient-specific failures
  to HA. Do not blindly retry an ambiguous timeout because the message may
  already have been submitted. Preserve enough non-sensitive diagnostics to
  distinguish accepted, failed, and unknown outcomes.
- Critical automations retain an independent fallback channel until WhatsApp
  reliability has been measured in use.

## Failure flows

Define each failure by detection, visible HA state, action result, and recovery.
Do not equate an unavailable entity with an action error: HA may skip an
unavailable notify target and only log a warning.

| Condition | Detection and HA state | Send treatment | Recovery |
| --- | --- | --- | --- |
| Sender session revoked or lost | Auth or live-connect check reports logout; notify entities become unavailable and a reauthentication prompt is raised. | Do not claim a send succeeded. If a send discovers the logout before HA marks the entity unavailable, fail that action visibly. | Re-pair the same sender without deleting recipients or the stored configuration; send a new test message. |
| WhatsApp or network temporarily unavailable | Bounded connectivity check or send fails; expose a degraded/unavailable state and a concise diagnostic. | Do not queue alerts indefinitely. Report a definite failure when known, and do not retry a send whose outcome is uncertain. | Recheck with backoff; restore availability only after a successful health check or send. |
| Binary missing, incompatible, or not executable; store locked or unwritable | Startup or command preflight fails; notify entities are unavailable and HA shows an actionable setup/repair error. | Do not attempt a send or change broad file permissions automatically. | Repair the binary or store, then rerun preflight without re-pairing unless the session was actually lost. |
| Send acknowledged by WhatsApp | `wacli` returns a message ID and `sent: true`. | Record server acceptance only, not delivery to every phone or group member. | No automatic resend. |
| Send times out after possible submission | Command outcome is unknown. | Report `unknown`, not `failed` or `delivered`; do not automatically retry and risk a duplicate. | Inspect history/receipts where possible, then decide whether a manual resend is appropriate. |

For critical alerts, the proposed default is to send through another channel
independently of WhatsApp rather than only after a WhatsApp action fails. HA can skip an
unavailable notify entity, and even an acknowledged WhatsApp send is not proof
of delivery. A failure-only fallback would reduce duplicate alerts but cannot
cover those cases reliably. Confirm this policy before production use.

## Acceptance criteria

1. A test HA instance exposes one stable notify entity per configured group or
   contact and can send a real text message and media without a helper container.
2. Renaming a destination preserves its entity unique ID and paired session;
   adding another destination does not require a second sender.
3. HA restart, container recreation, and integration update preserve the binary
   and private store; a binary update preserves the paired session.
4. A message from a configured chat produces one `wacli_notify_message` event;
   an installation-local send produces none. Messages from a paired phone or
   linked device in the same group can also be received.
5. Only an approved group sender or a member verified live at request time
   receives a built-in `/status` reply. Direct chats, stale or replayed messages,
   and failed membership checks never get a status reply.
6. `/status` reports the installed version and each destination's type, name,
   and notify entity ID once on a non-production HA instance, without running a status automation
   or executing any HA device service.
7. Offline, revoked-session, unsupported-architecture, bad-checksum, no-exec,
   and ambiguous-timeout cases fail safely with actionable diagnostics.

## Release versioning

- Use a calendar version in `YYYY.MM.DD` form in `manifest.json` and in packaged
  binary metadata. The stable release tag is `vYYYY.MM.DD`; a PR beta uses
  `vYYYY.MM.DD-beta.pr<PR>.g<commit12>.r<run>` so each passing PR run identifies
  its source commit. Older `-pr<PR>-<run>` beta tags remain promotable.
- A release package must reject malformed dates or a tag that does not match
  the manifest version. Publish at most one stable release for a given date.
- Beta creation uses read-only PR CI followed by a trusted artifact publisher.
  Stable promotion requires a merged PR, byte-for-byte matching integration
  source and a reproducible rebuild of the pinned binary, dated changelog notes,
  and approval of the `official-release` GitHub environment. Never execute PR
  code with the beta publisher's write-scoped token.

## References

- https://contributors.home-assistant.io/core/entities/notify/
- https://github.com/openclaw/wacli/blob/main/docs/auth.md
- https://github.com/openclaw/wacli/blob/main/docs/send.md
- https://github.com/openclaw/wacli/blob/main/docs/doctor.md
- https://contributors.home-assistant.io/core/integrations/reauth-reconfigure/
- https://www.home-assistant.io/docs/automation/building-blocks/
