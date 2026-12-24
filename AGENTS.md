# Agent guidance

This repository is a Home Assistant custom integration for `wacli`. Keep changes
focused and reviewable. These principles adapt the guidance used in the
`hass-control4` integration.

## Think before changing code

- Read setup, config-flow, entity, and installer paths before editing them.
- State assumptions and surface security or deployment tradeoffs rather than
  guessing. For changes affecting a live home, identify failure and rollback.
- Treat the approved spec as the source of truth; do not silently expand v1 into
  media, inbound messages, or command execution.

## Keep changes surgical

- Make the smallest change that meets the request. Avoid adjacent refactors and
  speculative options.
- Never commit session databases, phone numbers, pairing codes, tokens, binaries,
  or local deployment data. Keep sensitive values out of logs and test output.
- Invoke `wacli` with argument arrays, not a shell command. Treat CLI output and
  incoming data as untrusted.

## Verify the outcome

- Define observable success criteria and test failure paths before deployment.
- Cover setup failure, retry, reload, unload, reauthentication, entity unique ID,
  and availability. Release processes and temporary files after partial setup.
- Test checksums, architecture mismatch, permissions, binary absence, timeouts,
  uncertain sends, and HA restart. Do not claim delivery from server acceptance.
- Run relevant tests and validation checks. If a check cannot run, report it.
- Review the diff for unrelated edits before finishing.
