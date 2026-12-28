# Release Process

Releases are built from pull requests. A passing PR gets an immutable beta;
after that exact PR head is merged, the protected `Official release` workflow
promotes its beta to a stable release. Do not manually retag a beta or run
`gh release create` for a stable version.

## Prepare a release

1. Choose a new `YYYY.MM.DD` version. Stable tag `vYYYY.MM.DD` must not already
   exist; the repository permits only one stable release per date.
2. Update `version` in
   [manifest.json](custom_components/wacli_notify/manifest.json),
   [binary.json](custom_components/wacli_notify/binary.json), and
   [binary-arm64.json](custom_components/wacli_notify/binary-arm64.json).
   Keep the verified URL and SHA-256 for unchanged binaries. If a binary
   changes, build and verify it on its native runner before updating that pin.
   Packaging replaces both URLs with the candidate's tag.
3. Add a `## YYYY.MM.DD` section to [CHANGELOG.md](CHANGELOG.md) with the
   features that will ship. The stable workflow uses this section verbatim as
   release notes; an `Unreleased` section is not included.
4. Run the local checks, commit the changes on a branch, and open a PR against
   `main`:

   ```sh
   python3 -m unittest discover -s tests -v
   python3 scripts/release_notes.py YYYY.MM.DD
   git diff --check
   ```

## Create and test the beta

Every passing PR automatically runs `PR checks` and then `Publish PR beta`.
The result is a prerelease tagged
`vYYYY.MM.DD-beta.pr<PR>.g<commit12>.r<run>`. The PR workflow has read-only
permissions; a separate trusted workflow validates its artifacts before
publication. Do not create or edit the beta tag manually.

Wait for both workflows to pass, then find the exact tag with
`gh release list --limit 10`. Test that beta on a non-production Home Assistant
instance. If the PR changes afterward, wait for the new beta: promotion requires
the tag's commit to equal the PR's final head commit. Betas are not for
critical alerts.

## Promote to official

1. Merge the release PR into `main`. A version-changing merge starts `Official
   release` automatically. The workflow finds the published beta for that PR's
   final head commit and checks its tag, version, and merge identity. Ordinary
   merges without a manifest version change skip release promotion. The
   environment allows deployments only from `main`.
2. Open the `Official release` run in GitHub Actions and check the candidate
   beta and version in `validate`. After `prepare` completes the tests, binary
   comparisons, and packaging, use
   **Review deployments** to approve or reject the `official-release`
   environment. Approval publishes the already-verified bundle.
3. If a release PR was merged before automatic triggering was added, start the
   same protected workflow manually with its final beta tag, then review the
   deployment:

   ```sh
   BETA_TAG='vYYYY.MM.DD-beta.pr7.g0123456789ab.r123456789'
   gh workflow run official-release.yml --ref main -f beta_tag="$BETA_TAG"
   ```

The prepare job tests the merged source, compares its integration package
with the beta, rebuilds both static binaries and compares each byte-for-byte
with the matching beta binary. The publish job checks that `main` has not moved
since the run started and that its integration and changelog still match the
reviewed candidate. It then tags that current `main` commit and creates
`vYYYY.MM.DD` with dated changelog notes. Reject an unexpected candidate
rather than approving it.

If approving from the CLI, use the run ID from the workflow URL. There is no
`gh approve` command for this environment:

```sh
RUN_ID='123456789' # replace with the ID from the workflow URL
ENV_ID=$(gh api repos/mike-dubman/hass-whatsup-wacli-notifier/environments/official-release --jq .id)
gh api --method POST "repos/mike-dubman/hass-whatsup-wacli-notifier/actions/runs/$RUN_ID/pending_deployments" \
  -F "environment_ids[]=$ENV_ID" -f state=approved -f comment='Reviewed release candidate'
```

Verify the run succeeded and the stable release is not marked as a prerelease:

```sh
gh run view "$RUN_ID"
gh release view "vYYYY.MM.DD" --json isPrerelease,assets,url
```

The stable release should contain `wacli-linux-amd64`, `wacli-linux-arm64`,
`hass-whatsup-wacli-notifier.zip`, `wacli_notify-hacs.zip`, and
`LICENSE.wacli`. A failed or rejected promotion leaves the beta intact; fix
the cause and rerun the workflow rather than bypassing its checks.
