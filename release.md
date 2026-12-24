# Release Process

The manifest and binary metadata use `YYYY.MM.DD`. A stable release uses tag
`vYYYY.MM.DD`; only one stable release can use a given date. Add a matching
section to [CHANGELOG.md](CHANGELOG.md) before building a candidate.
Marketplace and HACS install source files from `main` or a selected PR beta
tag. `binary.json` in source pins a previously verified static binary artifact;
CI requires its checksum to match the newly built binary. If the upstream
binary changes, publish and verify its new artifact before updating the source
pin. Releases also include `wacli_notify-hacs.zip` and
`hass-whatsup-wacli-notifier.zip` as downloadable archives.

## Beta

Every passing PR build publishes an unreviewed beta prerelease tagged
`vYYYY.MM.DD-beta.pr<PR>.g<commit12>.r<run>`. Marketplace shows `main` by
commit hash; the beta tag adds an explicit beta marker and source commit.
PR code runs with a read-only token. A separate
trusted workflow validates the artifact and publishes it without executing PR
code with write access. Betas are for non-critical testing only.

## Official

After the PR is merged, request promotion of its latest beta:

```sh
BETA_TAG='v2026.12.24-beta.pr1.g0123456789ab.r123456789' # replace with the reviewed beta tag
gh workflow run official-release.yml -f beta_tag="$BETA_TAG"
```

The workflow first validates that the beta comes from a merged PR, then waits
for approval of the `official-release` environment. After approval, it checks
that beta integration files match the merged source, rebuilds the pinned static
binary and compares it with the beta binary, runs tests, and publishes the
dated changelog section as GitHub release notes. The environment allows
deployments only from `main`.

Approve the pending run with **Review deployments** in GitHub, or use the
pending-deployments API (there is no `gh approve` command):

```sh
RUN_ID=$(gh run list --workflow official-release.yml --limit 1 --json databaseId --jq '.[0].databaseId')
ENV_ID=$(gh api repos/mike-dubman/hass-whatsup-wacli-notifier/environments/official-release --jq .id)
gh api --method POST "repos/mike-dubman/hass-whatsup-wacli-notifier/actions/runs/$RUN_ID/pending_deployments" \
  -F "environment_ids[]=$ENV_ID" -f state=approved -f comment='Reviewed release candidate'
```

Run `python3 -m unittest discover -s tests -v` locally before submitting a PR.
