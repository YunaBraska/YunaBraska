#!/bin/sh
set -eu
umask 077
keychain=$1
work=${keychain%/*}
trap 'rm -f "$work/cert.p12"' EXIT
password=$(uuidgen)
security create-keychain -p "$password" "$keychain"
security set-keychain-settings -lut "$KEYCHAIN_TIMEOUT" "$keychain"
security unlock-keychain -p "$password" "$keychain"
import_certificate() {
  printf '%s' "$1" | base64 -D > "$work/cert.p12"
  shift
  security import "$work/cert.p12" -k "$keychain" -P "$CERTIFICATE_PASSWORD" "$@" >/dev/null
}
if [ "$DISTRIBUTION" = macos ]; then
  # When both certificates use the same key, only its first import sets access.
  import_certificate "$CERTIFICATE" -T /usr/bin/codesign -T /usr/bin/productsign
  import_certificate "$INSTALLER_CERTIFICATE" -T /usr/bin/productsign
else
  import_certificate "$CERTIFICATE" -T /usr/bin/codesign
fi
security set-key-partition-list -S "$PARTITIONS" -s -k "$password" "$keychain" >/dev/null

# Even with --keychain, codesign looks up identities in the user search list.
# Only extend it on disposable GitHub runners. delete-keychain removes the entry.
if [ "${RUNNER_ENVIRONMENT:-}" = github-hosted ] && [ "${GITHUB_SERVER_URL:-}" = https://github.com ] && [ -z "${ACT:-}" ]; then
  search=$(security list-keychains -d user)
  printf '%s\n"%s"\n' "$search" "$keychain" | xargs security list-keychains -d user -s
fi
