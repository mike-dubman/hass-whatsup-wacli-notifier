# hass-whatsup-wacli-notifier

## Summary

Build a Home Assistant custom integration that sends WhatsApp alerts
through a locally installed `wacli` binary. It should expose native notify
entities, keep pairing state across HA upgrades, and report send failures without
claiming that WhatsApp server acceptance proves delivery. Validate first on a
non-production Home Assistant instance before deploying to a primary instance.

## Approach

1. Use one WhatsApp group as the version 1 destination. Do not expand to
   individual recipients without a new spec review.
2. Build the pinned upstream source as a static Linux amd64 artifact in CI,
   publish it with an integration release, then prove that it executes in a
   supported Home Assistant instance and persists in its configuration directory
   without broader permissions.
3. Implement a HA config flow for installation and pairing, plus native notify
  entities backed by bounded, serialized CLI calls. Keep the executable and
  session separate from integration source and from each other. Version 1 sends
  plain text only and does not run a continuous message listener.
4. Validate failure behavior with automated tests and real sends on a
   non-production instance. Deploy more broadly only after acceptance checks pass.

## Version scope

### Version 1: plain-text send-only MVP

- Provide pairing, one approved WhatsApp group destination, a native notify
  entity, plain-text sending, send diagnostics, and re-pairing.
- Do not accept media paths, media URLs, inline images, or file attachments in
  this version. Plain-text messages may contain links. Reject unsupported media
  options rather than silently dropping them.
- Do not receive messages, publish inbound HA events, process replies, track
  delivery receipts, or execute commands from WhatsApp. Do not start
  `wacli sync --follow` solely for notifications.
- A successful send means WhatsApp accepted the message, not that any recipient
  received or read it. Critical alerts retain an independent notification path.
- Preserve WhatsApp's lightweight formatting in text messages; version 1 does
  not render HTML or convert arbitrary Markdown into WhatsApp syntax.

### Version 2: multiple destinations and outbound media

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
- This release adds outbound media only. Inbound messages, replies and media
  receipt processing remain separate work requiring review.

### Future inbound release

- Add a supervised inbound listener that normalizes received WhatsApp messages
  into HA events. Do not execute commands or send automatic replies without a
  separate security review. Specify reconnect, backlog, and message retention
  behavior before implementing the listener.

### Future version: two-way commands and replies

- Build on the future inbound events, preserving transport-specific event
  data and sender identity for authorization.
- Follow a transport-neutral command architecture: incoming transport event ->
  authorization and deduplication -> HA automation or shared command handler ->
  HA script/service -> reply to the originating WhatsApp chat through `wacli`.
- Authorize both the chat/group and individual sender, reject messages sent by
  the paired account, and reject stale or replayed message IDs before invoking
  a command. Validate command length and syntax after authorization. Keep
  inbound text untrusted; it must never become an unrestricted HA service call
  or shell command.
- Separate read-only replies or status requests from commands that change home
  state. Gate-opening commands require their own explicit security review and
  approval before they can be enabled.
- Define safe reply correlation and any private webhook authentication in a
  later spec review. None is required for the version 1 send-only MVP.

## Recipient model

- Version 1 pairs one dedicated sender account and configures one WhatsApp
  group by its stable `@g.us` JID. The sender must be a group member.
- Expose one notify entity for the group. Use the JID, not the mutable group
  name, as its unique ID and send target.
- Group membership is managed in WhatsApp, not in HA. The sender account must
  be different from the personal account expected to receive a phone alert.
- Neither `notify.send_message` data nor message text may override the
  configured group. Individual recipients and multiple senders are out of
  scope for version 1.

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

## Version 1 acceptance criteria

1. A test HA instance exposes one stable notify entity for the configured group JID.
2. Pairing and a real send observed by a different WhatsApp account work
   without a separate helper container or a manually installed binary.
3. The group receives one message; a failed send is visible as
   a failure and does not duplicate a successful send.
4. Version 1 accepts plain text and rejects media options without sending a
   misleading text-only substitute.
5. Renaming the WhatsApp group preserves the entity's unique ID and the paired
   sender session.
6. HA restart, container recreation, and integration update preserve the binary
   and the private store; a binary update preserves the paired session.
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
