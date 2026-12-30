# GitHub releases

One stable version has one identity. The Git tag, GitHub Release title, artifact
filenames and package version use that exact version. A product name is never
prepended or appended to the GitHub Release title.

The shared `github-release` action owns publication. It accepts only
valid SemVer with an optional `v` prefix and prerelease suffix. It rejects
`*-snapshot`, regardless of letter case. A snapshot may publish to a snapshot package registry but never
creates a Git tag or GitHub Release.

Products prepare and verify their assets and optional release notes. They can
also pass a short prefix for generated notes. They do not invoke `gh release`.
The shared publisher then creates a draft with the exact version as its title,
uploads the files and compares their names and SHA-256 digests with GitHub's
draft. Sparkle feeds must point to a ZIP or DMG in that release with the
declared size. A failed upload or validation removes only the new draft and its new tag.
A lost publish response leaves the release intact. A retry accepts a published version
only if its tag resolves to the tested commit. A draft, a mismatched tag or a failed
lookup stops publication without modifying the existing release.
Store approval is asynchronous and is never a condition for this check.

Non-app callers use `wc_github_create_release.yml` with `contents: write`.
Only downloads from a different build `run_id` also need `actions: read`.

## Snapshot verification

On a push to main, the plan links the tested previews from a successful
same-repository PR with the same Git tree, UTC date and shared workflow revision.
The required CI check must cover the app. A different test merge, missing
package or unavailable evidence triggers a full build. Run Snapshot manually
to rebuild even when a matching preview exists.

The link does not copy files or extend their retention. Signing jobs only
use main sources or trusted main archives. Preflights and releases never
use the PR shortcut.

## App publication

Swift and native apps use `wc_app_delivery.yml`. Configure an `app-release`
environment in each app repository. Restrict it to the `main` branch, with
no tags or administrator bypass. Set the environment variable
`RELEASE_APP_CLIENT_ID` and environment secret `RELEASE_APP_PRIVATE_KEY`
(raw PEM) for the same private GitHub App. Install it only on approved app
repositories. Keep the key out of repository-wide secrets and build jobs.

Only the release job requests a token scoped to the calling repository.
It needs Contents and Workflows write access to [publish a tested commit](https://docs.github.com/en/rest/releases/releases#create-a-release)
even when workflow files on main have changed. The token is revoked after
the job. Missing credentials fail publication without a fallback. Snapshots
and preflights never request this token.

A repository token cannot publish to another app. The shared private key
can mint tokens for all installed repositories, so protect the workflows on
main in every app. Rotate the key across all environments before revoking
the previous key.

## Retry one destination

After the publisher makes the GitHub release public, each app runs
`distribution.yml`. Apple uploads run independently per platform, alongside
Chocolatey and Snap publication where supported. No distribution job can
create a tag, publish a GitHub release or send an app to App Review.

Snap tests both architectures on X11 and Wayland before publishing the installed
archives to `stable`. Only the distribution caller passes `SNAPCRAFT_STORE_CREDENTIALS`.
Use an [exported login](https://documentation.ubuntu.com/snapcraft/stable/how-to/publishing/authenticate/)
restricted to that snap and channel. PRs and standalone packaging never publish.
To recover a partial upload, check the Store revisions, then rerun only the
failed upload job. A superseded release cannot be retried.

For example, to recover only Chocolatey, choose the app's **Distribution**
workflow on `main`, or run:

```sh
gh workflow run distribution.yml --repo YunaBraska/SquadSpeak --ref main -f version=2026.12.22 -f target=chocolatey
```

Apple retries use the latest stable version. They check the original publisher,
tag SHA and main run, then look for an eligible build for that platform, version
and exact commit. An unresolved upload stops that platform. For a missed upload,
reuse the retained signed package when available. For apps with native Store inputs,
sign only the archives from the original run and exact commit. If they expired,
stop instead of substituting another build.
Use **Re-run failed jobs** for failures before publication, not a second release.

## Send an existing release to a store

Use [Store submission](https://github.com/YunaBraska/YunaBraska/actions/workflows/store-submission.yml)
on `main`. Choose the product, platform and latest stable version. Leave
`submit` off to preview. Run again with `submit` on only after checking the
candidate. Snapshots and preflights never submit a review. Apple submissions
always require an explicit request.
Do not retry after an ambiguous response until the store status is known.

- **Apple:** Prepare the version in App Store Connect and add it to a new
  review by itself. The workflow verifies the released bundle ID, platform,
  date, eligibility and export answer. Confirm the preview's build number
  in `apple_build` to submit that draft. It never replaces a build, changes
  declarations or submits other items. Configure `APPLE_REVIEW_KEY_ID`,
  `APPLE_REVIEW_ISSUER_ID` and `APPLE_REVIEW_KEY` (raw private key) for a
  [team key allowed to submit](https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/submit-an-app/).
  Keep the existing developer upload key separate.
- **Microsoft:** The workflow selects the retained MSIX from a main release run
  with successful publication and MSIX jobs on the tag commit, then checks the identity, version and
  architecture. Preview needs no Partner Center credentials. For an existing
  live product with no pending draft, the workflow skips the same published
  version and rejects downgrades or ambiguous package data. Configure the [Partner Center application](https://learn.microsoft.com/en-us/windows/apps/publish/msstore-dev-cli/github-actions)
  and `AZURE_AD_TENANT_ID`, `SELLER_ID`, `AZURE_AD_APPLICATION_CLIENT_ID`,
  `AZURE_AD_APPLICATION_SECRET`. The Store CLI submits the verified package.
  The [Monday dispatcher](AUTOMATION.md#microsoft-store-updates)
  also starts this workflow for new PodLord and SquadSpeak stable releases.

Keep these credentials only in the central repository. Product workflows
do not receive review credentials. Never enter credentials as run inputs.
