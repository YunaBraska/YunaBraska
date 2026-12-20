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

Release detection ignores documentation, tests, examples, and `.github`. It releases for every other changed tracked file. A snapshot is never a release candidate. The `app-version` action owns the UTC date. The `apple-toolchain` action selects the latest stable Xcode installed on the runner and its bundled Swift.

Snapshots never create GitHub tags, GitHub releases, Sparkle feeds, or Homebrew updates. Their snapshot coordinate is reused and the package files are retained as a one-day Actions artifact. An app can opt into a separate [internal TestFlight upload](IOS_APP_STORE.md) after its successful main snapshot. This does not submit a public Store version. For a documentation-only PR, `wc_app_changes.yml` skips the native build job without filtering out the required workflow. Missing comparison data triggers the normal build.

Use the [shared app publisher](GITHUB_RELEASES.md#app-publication) for releases. Builds and uploads use read access to repository contents. Only the final release job creates a short-lived write token.

The publisher regression runs the actual publication shell against a simulated GitHub CLI boundary, including credential rejection and upload cleanup. Run it with `python3 -m unittest discover -s .github/scripts/python/test -p swift_releaseTest.py -v`. It does not validate the value, expiry or access of a repository secret. Credential rotation remains the repository owner's responsibility.

## Reuse

Pin the reusable [Swift workflow](.github/workflows/wc_swift_release.yml) to the same full commit SHA in `build-merge.yml` and `release.yml`. Use `mode: snapshot` for merges. Map the manual `macos_preflight` input to `preflight` when checked and `release` otherwise. Forward the app name and bundle ID in both callers. The workflow reads `vars.MACOS_UPDATE_PUBLIC_KEY` from the app repository. PR builds default to `check` and neither sign nor upload. Grant `actions: read` and `contents: read`. Never pass signing secrets to untrusted pull requests.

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

For a key rotation, stage `MACOS_UPDATE_NEXT_PRIVATE_KEY` and its matching
`MACOS_UPDATE_NEXT_PUBLIC_KEY` only after updating the package script. The
preflight app reads `appcast-v2.xml`. Copy the resolved Sparkle `sign_update`
tool to `MACOS_UPDATE_BRIDGE_SIGNER` when set. The shared job signs the original
feed with the current key. Both feeds must reference the same notarized disk
image. The installed app must upgrade under the same Developer ID certificate.
This test cannot switch production keys or publish its loopback feed.
Keep the old key until the real bridge release and its signed feed have been
verified. Later releases must preserve that exact public feed for older clients.

The disposable runner installs the previous stable Sparkle package, seeds the fixture at `.github/macos-upgrade-profile.json`, and accepts Sparkle's native update prompt. The check requires a new process after installation, the candidate's signature and code hash, and the same stored preferences after relaunch. The fixture has a `values` object with real product preferences. Without `file` it targets the bundle's UserDefaults domain. For a JSON profile, `file` is relative to the runner account's `Library` directory. Only synthetic non-secret preferences belong in the fixture. The report proves the upgrade and persistence, not hardware permission behavior.

## Homebrew

The app repository never writes the tap. Add these two markers to its cask or formula:

```ruby
# yuna-release: YunaBraska/example
# yuna-release-asset: Example-{version}.zip
```

The tap verifies stable releases and merges its own updates after formula CI passes. See [automation ownership](AUTOMATION.md#homebrew-updates).

## App Store

Direct distribution and the Mac App Store are separate channels. Direct releases use Developer ID notarization and may use Sparkle. Store builds omit Sparkle, use App Store signing and use the App Store update channel. Apple requires Mac App Store apps to use Mac App Store update mechanisms: <https://developer.apple.com/app-store/review/guidelines/>.
