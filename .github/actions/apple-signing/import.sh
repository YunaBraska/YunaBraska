#!/bin/sh
set -eu
umask 077
profile=''
case "$DISTRIBUTION" in
  developer-id)
    if [ "$REQUIRE_NOTARY" = true ] || [ -n "$NOTARY_KEY$NOTARY_KEY_ID$NOTARY_ISSUER" ]; then
      if [ -z "$NOTARY_KEY" ] || [ -z "$NOTARY_KEY_ID" ] || [ -z "$NOTARY_ISSUER" ]; then
        echo 'Developer ID notarization requires the key, key ID and issuer.' >&2
        exit 1
      fi
      profile=${NOTARY_PROFILE:?Missing notarization profile}
    fi
    if [ -z "$profile$CERTIFICATE$CERTIFICATE_PASSWORD" ]; then
      echo 'identity=-' >> "$GITHUB_OUTPUT"
      exit 0
    fi
    ;;
  ios|macos)
    : "${PROFILE:?Missing Store profile}" "${BUNDLE_ID:?Missing bundle identifier}"
    if [ "$DISTRIBUTION" = macos ]; then
      : "${INSTALLER_CERTIFICATE:?Missing installer certificate}"
    fi
    KEYCHAIN_TIMEOUT=21600
    PARTITIONS=apple-tool:,apple:,codesign:
    ;;
  *) echo 'Unknown Apple distribution.' >&2; exit 1 ;;
esac
if [ -z "$CERTIFICATE" ] || [ -z "$CERTIFICATE_PASSWORD" ]; then
  echo 'Developer ID or Store signing requires a certificate and its password.' >&2
  exit 1
fi

work=$(mktemp -d "${RUNNER_TEMP%/}/apple-signing.XXXXXX")
keychain="$work/signing.keychain-db"
cleanup() {
  rm -f "$work/key.p8"
  if [ "$ready" != true ]; then
    KEYCHAIN="$keychain" sh "$GITHUB_ACTION_PATH/cleanup/clean.sh"
  fi
}
ready=false
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
KEYCHAIN_TIMEOUT="$KEYCHAIN_TIMEOUT" PARTITIONS="$PARTITIONS" sh "$GITHUB_ACTION_PATH/keychain.sh" "$keychain"

if [ "$DISTRIBUTION" = developer-id ]; then
  identity=$(security find-identity -v -p codesigning "$keychain" | sed -n 's/.*"\(Developer ID Application:.*\)"/\1/p' | sed -n '1p')
  test -n "$identity" || { echo 'Missing Developer ID Application identity.' >&2; exit 1; }
  if [ -n "$profile" ]; then
    printf '%s' "$NOTARY_KEY" > "$work/key.p8"
    xcrun notarytool store-credentials "$profile" --keychain "$keychain" \
      --key "$work/key.p8" --key-id "$NOTARY_KEY_ID" --issuer "$NOTARY_ISSUER"
  fi
  printf 'identity=%s\nnotary_profile=%s\n' "$identity" "$profile" >> "$GITHUB_OUTPUT"
else
  KEYCHAIN="$keychain" sh "$GITHUB_ACTION_PATH/store-profile.sh"
fi
printf 'keychain=%s\n' "$keychain" >> "$GITHUB_OUTPUT"
ready=true
