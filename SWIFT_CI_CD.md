# Swift CI/CD

For a stable release with an App Store target, check successful main snapshots of the same commit first.
The shared TestFlight workflow uses the GitHub run ID as the Apple build number. Reuse it only for the same
bundle ID, macOS platform and marketing version after Apple reports a valid, unexpired, Store-eligible build with
an export answer. Pending processing, missing compliance or an API error stops the upload. Check App Store
Connect before retrying. Without a matching build the normal signing and upload jobs run.
This does not select a build for review or submit a version.

```mermaid
flowchart LR
  PR[Pull request] --> B[Build and test]
  M[Merge] --> S[Snapshot build]
  S --> A[One-day Actions artifact]
  W[Weekly or manual release] --> R[Release build]
  R --> G[GitHub release]
  G --> U[Signed direct-update feed]
  G --> H[Tap updater]
  H --> P[Homebrew PR]
```

Every build checks out one commit, resolves one version, tests it, creates a universal macOS app, and writes `dist/<App>-<version>.zip` plus `dist/<App>-<version>.dmg`. The ZIP is the Homebrew asset; the DMG is the direct-install asset.

| Trigger | Version | Result |
| --- | --- | --- |
| Pull request | UTC `YYYY.M.D-SNAPSHOT` | Build and test only. |
| Merge | UTC `YYYY.M.D-SNAPSHOT` | Build, test and one-day Actions artifact. |
| Weekly release with source changes | UTC `YYYY.M.D` | Tag, GitHub release, ZIP and DMG. |
| Manual release | Same; `force` permits unchanged source | Same. |

Release detection ignores documentation, tests, examples, and `.github`. It releases for every other changed tracked file. A snapshot is never a release candidate. The `app-version` action owns the UTC date. The [apple-toolchain action](MACOS_APP_STORE.md#xcode-selection) selects Xcode and its bundled Swift for the job.

Snapshots never create GitHub tags, GitHub releases, Sparkle feeds, or Homebrew updates. Their snapshot coordinate is reused and the package files are retained as a one-day Actions artifact. An app can opt into a separate [internal TestFlight upload](IOS_APP_STORE.md) after its successful main snapshot. This does not submit a public Store version. For a documentation-only PR, `wc_app_changes.yml` skips the native build job without filtering out the required workflow. Missing comparison data triggers the normal build.

Reusable workflows declare the smallest permission ceiling needed by their nested jobs: `contents: read` for the build, and `actions: read` plus `contents: write` for the release. A caller may reduce that ceiling but cannot raise it; this is required for reusable workflows that call another reusable workflow.

The source repository can provide its existing `RELEASE_TOKEN` through `secrets: inherit`. The release wrapper explicitly forwards it to GitHub publication, where it replaces `github.token` for release lookup, creation, asset upload, publication and failure cleanup. Artifact downloads continue to use `github.token`. A configured token that fails authentication is not silently replaced with another identity.

Use a publisher credential with repository access and `workflow` scope for a classic token, or Contents write and Workflows write permissions for a fine-grained token or GitHub App. This is required when the tested commit's `.github/workflows` differs from the default branch, including when `main` moves during a build. GitHub's built-in token cannot obtain Workflows write permission. Without `RELEASE_TOKEN`, ordinary releases retain the built-in-token behavior, but historical workflow targets can fail with 403/404. Increasing the repository's default workflow permissions does not resolve that limitation. See [GitHub release authentication](https://docs.github.com/en/rest/releases/releases#create-a-release).

The publisher regression runs the actual publication shell against a simulated GitHub CLI boundary, including credential rejection and upload cleanup. Run it with `python3 -m unittest discover -s .github/scripts/python/test -p swift_releaseTest.py -v`. It does not validate the value, expiry or access of a repository secret. Credential rotation remains the repository owner's responsibility.

## Reuse

```yaml
# build-pr.yml
permissions:
  contents: read

jobs:
  build:
    uses: YunaBraska/YunaBraska/.github/workflows/wc_swift_build_common.yml@<FULL_COMMIT_SHA>
    with:
      ref: ${{ github.event.pull_request.head.sha }}
    secrets: inherit
```

```yaml
# build-merge.yml
permissions:
  contents: read

jobs:
  snapshot:
    uses: YunaBraska/YunaBraska/.github/workflows/wc_swift_snapshot.yml@<FULL_COMMIT_SHA>
    with:
      ref: ${{ github.sha }}
```

```yaml
# release.yml
# yuna-release: true
permissions:
  actions: read
  contents: write

jobs:
  release:
    uses: YunaBraska/YunaBraska/.github/workflows/wc_swift_release.yml@<FULL_COMMIT_SHA>
    with:
      force: ${{ inputs.force }}
      macos_update_public_key: ${{ vars.MACOS_UPDATE_PUBLIC_KEY }}
      release_notes_prefix: |
        ## Compatibility

        - Requires macOS 14 or later.
    secrets: inherit
```

`scripts/check.sh` is the repository's test entrypoint. `scripts/package.sh "${VERSION}"` must create the ZIP and DMG in `dist/`. The common workflow deliberately has no packaging knobs.

`release_notes_prefix` is optional. Use it only for a short product-specific
notice that belongs before GitHub's generated notes. It cannot be combined
with a complete `release_notes_file`.

## Signing

| Build | Behavior | Reason |
| --- | --- | --- |
| Pull request or snapshot | Ad-hoc signature | Test builds do not use release credentials. |
| Release | Developer ID signature and notarization | Requires `MACOS_SIGNING_CERTIFICATE`, `MACOS_SIGNING_CERTIFICATE_PASSWORD`, `MACOS_NOTARY_KEY`, `MACOS_NOTARY_KEY_ID`, and `MACOS_NOTARY_ISSUER_ID`. |

`MACOS_SIGNING_CERTIFICATE` is a base64-encoded PKCS#12 file. `MACOS_NOTARY_KEY` is the raw `.p8` PEM text. Partial configuration fails. Releases require both signing and notarization credentials. Each app's packaging script must sign and notarize its app and DMG and staple the tickets before distributing them. The release build checks the signed app inside every ZIP and validates the tickets for the app and DMG. The runner deletes its temporary keychain and credential files after every build.

## Direct updates

Set the repository variable `MACOS_UPDATE_PUBLIC_KEY` and the repository secret `MACOS_UPDATE_PRIVATE_KEY` to one product-specific Ed25519 key pair. A release validates that the two keys match. Snapshot builds neither embed the public key nor use the private key.

The common build removes the private update key before snapshot packaging. Repository secrets may be inherited by a pull-request workflow, but an unsigned snapshot must not fail because that key has no matching public release key.

The app package owns its Sparkle integration. It embeds the public key and feed URL, packages the Sparkle framework, writes a signed `appcast.xml` for the notarized DMG, and verifies that feed before upload. The common release workflow creates a draft, uploads every file in `dist`, then publishes it. If that upload or publication fails, it deletes its own draft and tag without deleting a pre-existing tag. The appcast and matching DMG therefore become visible together. This keeps product UI and package layout local while sharing key validation and publication.

### Signed update preflight

The normal release workflow accepts `macos_preflight: true` only on a manual run of the default branch. It uses the same signing and notarization steps as a release. GitHub publication and both Apple Store jobs are skipped. The package script uses `MACOS_UPDATE_DOWNLOAD_URL_PREFIX` when set to sign a feed for the local test server without changing the app bundle or signed update payload.

The disposable runner installs the previous stable Sparkle package, seeds the fixture at `.github/macos-upgrade-profile.json`, and accepts Sparkle's native update prompt. The check requires a new process after installation, the candidate's signature and code hash, and the same stored preferences after relaunch. The fixture has a `values` object with real product preferences. Without `file` it targets the bundle's UserDefaults domain. For a JSON profile, `file` is relative to the runner account's `Library` directory. Only synthetic non-secret preferences belong in the fixture. The report proves the upgrade and persistence, not hardware permission behavior.

## Homebrew

The app repository never writes the tap. Add these two markers to its cask or formula:

```ruby
# yuna-release: YunaBraska/example
# yuna-release-asset: Example-{version}.zip
```

The tap daily updater reads the latest stable GitHub release, verifies the asset checksum, and opens one `bot/maintenance-homebrew` PR. Weekly maintenance merges that green PR. See [automation ownership](AUTOMATION.md).

## App Store

Direct distribution and the Mac App Store are separate channels. Direct releases use Developer ID notarization and may use Sparkle. Store builds omit Sparkle, use App Store signing and use the App Store update channel. Apple requires Mac App Store apps to use Mac App Store update mechanisms: <https://developer.apple.com/app-store/review/guidelines/>.
