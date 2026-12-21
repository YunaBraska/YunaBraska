# Mac App Store CI/CD

The direct and Store channels are separate. Direct releases remain Developer ID signed, notarized, and may use signed Sparkle feeds. A Store package is sandboxed, contains no Sparkle framework, and is signed with Mac App Distribution plus Mac Installer Distribution.

```mermaid
flowchart LR
  R[Stable release version] --> V[Store version and GitHub run build number]
  V --> S[Job keychain and profile]
  S --> A[Repository adapter builds signed app]
  A --> P[Shared package build and signing]
  P --> C[Check sandbox, identity, no Sparkle, package signature]
  C --> R[One-day review artifact]
  R --> U[Explicit upload workflow]
```

The package workflow verifies the final Store bundle's identifier, hardened signature, sandbox entitlement, absence of Sparkle, and signed installer package. Its one-day artifact contains only the signed `.pkg`, which is the sole file the upload workflow accepts. GitHub's hosted macOS runners have no usable GUI session, so starting a GUI app there is not a valid acceptance test. User-granted microphone, camera, screen-recording, audio-device, and network behavior remain product acceptance tests in a normal macOS login session.

The package workflow never uploads a build or submits an App Store version by itself. The separate `wc_macos_app_store_upload.yml` inspects the exact signed upload file before passing it to `xcrun altool`. The gate checks for known donation and external checkout links, in-app purchase APIs or configuration, and Sparkle files or configuration. It also runs for TestFlight and for products that build their own Store packages. Static checks cannot prove there are no dynamically constructed links or product-specific updaters. Product tests must still verify that Store builds expose no payments or independent update paths. The upload job never submits a version for App Review. A configured stable Swift release chains both jobs before its GitHub tag and release, so a failed Store upload cannot leave a successful public release behind.

## Contract

Each Store-ready product calls `wc_macos_app_store.yml` with the final stable release version. The product supplies its bundle name and Store bundle identifier. It must provide this executable adapter:

```sh
scripts/package-app-store.sh "$APP_STORE_MARKETING_VERSION" "$APP_STORE_BUILD_NUMBER"
```

The adapter receives these environment values:

| Value | Purpose |
| --- | --- |
| `APP_STORE_BUNDLE_ID` | Registered Store identifier. |
| `APP_STORE_MARKETING_VERSION` | Exact stable release version. |
| `APP_STORE_BUILD_NUMBER` | GitHub run ID. It always increases without a manual counter. |
| `APP_STORE_BUILD` | `1` for every Store package. Product adapters pass it into their build so Store-only source conditions can remove disallowed features. |
| `APP_STORE_TEAM_ID` | Team from the selected provisioning profile. |
| `MACOS_SIGNING_KEYCHAIN` | Private job keychain. Pass `--keychain "$MACOS_SIGNING_KEYCHAIN"` to each signing command. |
| `MACOS_APP_STORE_APPLICATION_IDENTITY` | Imported Mac App Distribution identity. |
| `MACOS_APP_STORE_PROFILE_NAME` | Imported profile name. |
| `MACOS_APP_STORE_PROFILE_PATH` | Imported profile path. |

It must create this signed app:

```text
dist/app-store/<App>.app
```

The shared workflow runs the same Store policy check on the app that the upload job runs on the installer. Remove donation links, purchase flows and automatic updaters from Store builds.

Projects that assemble their app from existing builds can use the same two steps after signing the app. Use the same pinned revision as the certificate import.

```yaml
- uses: YunaBraska/YunaBraska/.github/actions/check-apple-store@<commit>
  with:
    package: dist/app-store/Example.app
- uses: YunaBraska/YunaBraska/.github/actions/apple-signing/installer@<commit>
  with:
    app: dist/app-store/Example.app
    bundle_id: com.example.app
    keychain: ${{ steps.signing.outputs.keychain }}
    identity: ${{ steps.signing.outputs.installer_identity }}
```

The installer checks the bundle ID, category, resource metadata, signature and sandbox. Only a verified package appears next to the app. The job removes temporary packages even when signing fails. Keep the existing keychain cleanup step.

## Test a branch without publishing

Run both checks from the shared repository. Replace BRANCH with the branch name. The Mac check uses disposable certificates on GitHub-hosted runners. Neither check uploads a build.

```sh
gh workflow run test-ios-app-store.yml --ref BRANCH
gh workflow run test-swift-release.yml --ref BRANCH
```

### Check a signature without changing the Mac keychain

A native job may find its signing key and still report `unable to build chain to self-signed root`.
Apple's [certificate guide](https://developer.apple.com/documentation/technotes/tn3161-inside-code-signing-certificates/) explains why the intermediate certificate matters.

The optional [signing check](.github/actions/apple-signing/preflight/action.yml) signs a temporary copy directly from a PKCS#12 file.
It checks the copy with Apple's `codesign` and deletes it. No import, timestamp, notarization or upload takes place.
Run it only with trusted code on a Mac. The signing tool can read the private key.

1. Extract the [official rcodesign 0.29.0 macOS archive](https://github.com/indygreg/apple-platform-rs/releases/tag/apple-codesign%2F0.29.0) for your Mac. The check verifies the executable's SHA-256 before use.
2. Build the app. For Store builds, embed its provisioning profile and prepare the final entitlements plist.
3. Use the same check from a local terminal or a trusted workflow.

From the shared workflows checkout on a Mac, with the two certificate variables already loaded from trusted local storage:

```sh
APP=/path/to/Example.app RCODESIGN=/path/to/rcodesign \
  CERTIFICATE="$MACOS_SIGNING_CERTIFICATE" CERTIFICATE_PASSWORD="$MACOS_SIGNING_CERTIFICATE_PASSWORD" \
  python3 -I .github/actions/apple-signing/preflight/check.py
```

No Actions runner is required. For Store builds set `ENTITLEMENTS` to the final plist and use the certificate variables below.
In a workflow, pin the action to the reviewed commit. This example checks a direct Mac download.

```yaml
- uses: YunaBraska/YunaBraska/.github/actions/apple-signing/preflight@<commit>
  with:
    app: build/Example.app
    rcodesign: ${{ runner.temp }}/tools/rcodesign
  env:
    CERTIFICATE: ${{ secrets.MACOS_SIGNING_CERTIFICATE }}
    CERTIFICATE_PASSWORD: ${{ secrets.MACOS_SIGNING_CERTIFICATE_PASSWORD }}
```

For a Store build, add `entitlements: build/Example.entitlements` under `with` and use the matching Store secrets.

| Build | CERTIFICATE | CERTIFICATE_PASSWORD |
| --- | --- | --- |
| Mac App Store | MACOS_APP_STORE_APPLICATION_CERTIFICATE | MACOS_APP_STORE_CERTIFICATE_PASSWORD |
| iOS | IOS_DISTRIBUTION_CERTIFICATE | IOS_DISTRIBUTION_CERTIFICATE_PASSWORD |

To also build and verify a temporary Mac installer with `pkgutil`, pass `MACOS_APP_STORE_INSTALLER_CERTIFICATE` as `INSTALLER_CERTIFICATE` under `env`.
Expect `App signature verified.` and, for the installer, `Installer signature verified.`
The check compares the signed entitlements with your plist. For Store apps it also verifies the embedded profile, expiry, app ID, team and signing certificate.
Keep the existing release and Store checks. This test does not determine whether Apple will accept a submission.

To test with a disposable certificate, run `RCODESIGN=/absolute/path/to/rcodesign python3 .github/scripts/python/test/ios_app_storeTest.py` on macOS.

## Secrets

Every participating repository needs these Base64 values. They are Store-specific and do not replace the existing direct-release secrets.

| Secret | Content |
| --- | --- |
| `MACOS_APP_STORE_APPLICATION_CERTIFICATE` | PKCS#12 export of Mac App Distribution. |
| `MACOS_APP_STORE_INSTALLER_CERTIFICATE` | PKCS#12 export of Mac Installer Distribution. |
| `MACOS_APP_STORE_CERTIFICATE_PASSWORD` | Shared PKCS#12 password for both Store certificates. |
| `MACOS_APP_STORE_PROFILE` | Provisioning profile for that product's Store identifier. |

Never commit certificates, profiles, passwords, signing identities, or API keys. The shared `apple-signing` action imports the app and installer certificates into one private keychain. The workflow passes that keychain to `productsign`. The app adapter must pass it to `codesign` too, including nested frameworks. Update the adapter before updating its workflow reference.

On GitHub-hosted Macs, the action adds the job keychain to the search list so `codesign` can find the certificate. Cleanup removes the keychain, its entry and the profile. The default keychain stays unchanged. On local and self-hosted Macs the action leaves the search list alone. If `codesign` reports `no identity found` there, run the signed build on a GitHub-hosted Mac.

The upload workflow reuses the existing notarization API key. It is already an App Store Connect Team API key and is authorized for both notarization and Store uploads. Do not create duplicate upload-only secrets.

| Secret | Content |
| --- | --- |
| `MACOS_NOTARY_KEY_ID` | App Store Connect API key ID. |
| `MACOS_NOTARY_ISSUER_ID` | App Store Connect issuer ID. |
| `MACOS_NOTARY_KEY` | Downloaded `.p8` API private key. |

Apple requires an app record to be created in App Store Connect before the first upload. The upload produces a processed build. Screenshots, privacy answers, age rating, price, availability, and App Review submission stay separate product decisions.

## Direct updates

Homebrew owns upgrades for Homebrew installations. Direct GitHub downloads can use the signed macOS feed that is attached to every non-snapshot release. The .NET release workflow creates one feed per macOS architecture only when the product passes `macos_update_public_key` and provides `MACOS_UPDATE_PRIVATE_KEY`. The product embeds only the public key. Store builds do not receive a feed or update key.

## Adapter boundaries

Swift, .NET, and C++ need different archive commands. They share the same input, output, signing, validation, versioning, artifact, and publication boundary. Do not add toolchain switches to the reusable workflow. Keep toolchain setup and archive construction inside the product adapter.

## Product pages and listing material

The shared Pages job checks the built home, documentation, installation and privacy pages before deployment. For products with `docs/app-store/metadata.md` it also warns about missing listing fields and screenshot dimensions. Keep real English captures in `docs/app-store/screenshots/{mac,iphone,ipad}/en-US/` as appropriate. Do not copy credentials, customer data or internal review notes into public materials.

This check cannot establish what Apple has accepted. Confirm the selected build, [screenshot requirements](https://developer.apple.com/help/app-store-connect/reference/screenshot-specifications/), content rights, availability, privacy and export compliance in App Store Connect. Do not submit a replacement while a review is pending.
