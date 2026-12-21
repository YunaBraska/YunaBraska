# iPhone and iPad App Store CI/CD

The iPhone and iPad use one signed IPA. A stable release can upload that IPA for the App Store. Products that opt into TestFlight can also upload a beta after a successful main-branch snapshot. Neither upload submits an app for review.

Use `app-version` to resolve the UTC date once and pass it to both Store packages. Both validate the calendar date before importing certificates. `apple-toolchain` selects the latest stable Xcode on the runner. The iOS SDK minimum still applies.

Keep snapshot builds independent by commit. The shared TestFlight workflow queues up to 100 waiting deliveries per repository so a later build does not replace a waiting one. Builds can finish in a different order than their merges. Check the commit SHA when verifying a delivery.

For products with the standard Store packaging scripts, call `wc_apple_testflight.yml` after the snapshot check. Set `app_name` and `bundle_id`, and enable `ios` only for products that ship on iPhone and iPad. The beta uses the UTC date without leading zeros and the package workflow's build number. It creates no GitHub tag or release and does not select a build for the public listing. A new dispatch creates a new build number. In App Store Connect, enable automatic distribution on an internal TestFlight group to give its existing testers access after Apple processes a compliant build. This does not invite anyone to test.

```mermaid
flowchart LR
  R[Stable release version] --> S[Apple Distribution certificate and profile]
  S --> A[Product adapter builds a signed IPA]
  A --> C[Shared identifier, version, architecture and signature checks]
  C --> P[One-day IPA artifact]
  P --> U[Shared App Store Connect upload]
```

The package workflow validates one signed arm64 IPA. It requires the registered bundle identifier, the stable marketing version, the GitHub run build number, an embedded Store profile and exactly the iPhone and iPad device families. The shared package and upload checks inspect the exact IPA for known payment and updater markers. They also require a non-empty camera purpose string when the app or its embedded code imports known iOS video capture APIs. Remove unused APIs where practical. The product owns truthful text and runtime permission tests. This is a targeted preflight, not a substitute for Apple validation or App Review.

## Product contract

Each Store-ready product calls `wc_ios_app_store.yml` with its stable version and registered bundle ID. It supplies only this executable adapter:

```sh
scripts/package-ios-app-store.sh "$APP_STORE_MARKETING_VERSION" "$APP_STORE_BUILD_NUMBER"
```

The shared workflow provides `APP_STORE_BUILD=1`, `APP_STORE_BUNDLE_ID`, `APP_STORE_TEAM_ID`, `IOS_APP_STORE_DISTRIBUTION_IDENTITY`, `IOS_APP_STORE_PROFILE_NAME`, `IOS_APP_STORE_PROFILE_PATH` and `IOS_APP_STORE_PROFILE_UUID`. The adapter creates exactly:

```text
dist/app-store/<App>.ipa
```

The shared `apple-signing` action imports the distribution certificate into a private keychain. The packaging step points Xcode's preferences home at the job directory containing the profile. Preserve `OTHER_CODE_SIGN_FLAGS` when generating an Xcode project. For direct signing, pass `--keychain "$MACOS_SIGNING_KEYCHAIN"` to `codesign`. Check this in the adapter before updating the workflow reference. Cleanup removes the job keychain and profile.

Product code owns its toolchain, app resources, runtime tests and platform-specific entitlements. The reusable workflow owns certificate import, profile matching, final IPA validation, artifact retention and upload compatibility. Product adapters must compile donation links out when `APP_STORE_BUILD=1`. The shared validation rejects IPAs containing donation links to GitHub Sponsors, Buy Me a Coffee, Ko-fi, or Liberapay. Direct distributions may retain them.

The [weekly check](AUTOMATION.md) proposes runner upgrades. Each job sets `DEVELOPER_DIR` to the newest stable Xcode already installed. This works offline and leaves the Mac's default unchanged. It records the active SDK and checks the IPA's SDK is at least 27, ahead of [Apple's April 2027 requirement](https://developer.apple.com/app-store/submitting/). The SDK floor does not raise an app's deployment target.

The shared policy check also rejects nested `.lproj` directories, UN M.49 region codes, and the known App Store Connect rejection of `cnr` in native iOS localization declarations. Use [Apple's bundle language IDs](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPInternational/LanguageandLocaleIDs/LanguageandLocaleIDs.html) for native resources. App-managed translations do not need to be removed or relabeled when their language is not accepted as a native bundle localization.

On a Mac, you can [test a signed app copy with rcodesign](MACOS_APP_STORE.md#check-a-signature-without-changing-the-mac-keychain) before packaging the IPA.

## Secrets

Each repository uses its own Base64 values. A provisioning profile is tied to one bundle ID and must never be shared across products.

| Secret | Content |
| --- | --- |
| `IOS_DISTRIBUTION_CERTIFICATE` | PKCS#12 export of Apple Distribution. |
| `IOS_DISTRIBUTION_CERTIFICATE_PASSWORD` | Password for that export. |
| `IOS_APP_STORE_PROFILE` | App Store provisioning profile for the product identifier. |

The existing `MACOS_NOTARY_KEY`, `MACOS_NOTARY_KEY_ID` and `MACOS_NOTARY_ISSUER_ID` App Store Connect API key is reused by `wc_macos_app_store_upload.yml`. No second upload credential is needed. An accepted upload still requires Apple processing. TestFlight invitations, App Store metadata and App Review submission remain separate product actions.
