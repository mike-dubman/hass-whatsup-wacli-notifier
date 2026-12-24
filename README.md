# hass-whatsup-wacli-notifier

<img src="custom_components/wacli_notify/brand/icon.png" alt="WACLI notifier icon" width="112">

A send-only Home Assistant notify entity for one WhatsApp group, powered by
[`wacli`](https://github.com/openclaw/wacli). It sends plain text; inbound
messages, commands and media are not supported.

## Why this integration

- No extra Python package, sidecar container or continuously running listener.
- A Linux amd64 static binary built in public CI from a pinned upstream `wacli`
  source commit, with a checked SHA-256 before installation.
- Pairing and group selection in the Home Assistant UI; the session survives
  container recreation in persistent `/config` storage.
- Explicit failures for invalid input, missing pairing and uncertain sends.

This is **not** an upstream-published `wacli` binary or an official WhatsApp
integration. It needs WhatsApp connectivity and a one-time GitHub artifact
download during setup. Server acceptance is not proof of phone delivery, so
keep another channel for critical alerts.

The integration source is MIT-licensed. Release assets include the separate
upstream MIT license notice for `wacli`.

## Install

Requires Home Assistant Container on Linux amd64 with persistent `/config`.
HACS installation is not supported yet.

1. Download `hass-whatsup-wacli-notifier.zip` from the latest **stable**
   [release](https://github.com/mike-dubman/hass-whatsup-wacli-notifier/releases),
   then extract it into HA's `/config` directory. The result must include
   `/config/custom_components/wacli_notify/`.
2. Restart Home Assistant and add **hass-whatsup-wacli-notifier** under
   **Settings > Devices & services**.
3. Enter the sender number in international format, complete phone-code pairing,
   and choose a WhatsApp group that account has joined.
4. Use `notify.send_message` with the new notify entity for a non-critical test.
   Confirm another group member receives it before using it in automations.

The notify action accepts plain text and an optional title. It rejects media;
the recipient cannot be changed per message. The integration adds no device
triggers or conditions.

The binary and session live in `/config/wacli/bin/` and `/config/wacli/store/`.
Protect HA backups because the store contains session keys. To remove the
integration, delete it in Devices & services and remove
`/config/custom_components/wacli_notify/`. If retiring the paired device too,
unlink it in WhatsApp before deleting `/config/wacli/`.

## Releases

`CHANGELOG.md` contains dated release notes. Every passing PR build publishes
an **unreviewed beta prerelease**. After the PR is merged, an official release
can be requested with `gh workflow run official-release.yml -f beta_tag=TAG`.
The `official-release` environment requires a reviewer approval before the
stable `vYYYY.MM.DD` release is published; only one stable release can use a
given date. The workflow checks that the beta package matches the merged source
and uses that date's changelog section as its release notes.

To approve a pending run in GitHub's UI, choose **Review deployments**. With
GitHub CLI, use the pending-deployments API (there is no `gh approve` command):

```sh
RUN_ID=$(gh run list --workflow official-release.yml --limit 1 --json databaseId --jq '.[0].databaseId')
ENV_ID=$(gh api repos/mike-dubman/hass-whatsup-wacli-notifier/environments/official-release --jq .id)
gh api --method POST "repos/mike-dubman/hass-whatsup-wacli-notifier/actions/runs/$RUN_ID/pending_deployments" \
  -F "environment_ids[]=$ENV_ID" -f state=approved -f comment='Reviewed release candidate'
```

Run `python3 -m unittest discover -s tests -v` locally before submitting a PR.
