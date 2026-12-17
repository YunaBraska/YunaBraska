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
  security import "$work/cert.p12" -k "$keychain" -P "$CERTIFICATE_PASSWORD" -T "$2" >/dev/null
}
import_certificate "$CERTIFICATE" /usr/bin/codesign
if [ "$DISTRIBUTION" = macos ]; then
  import_certificate "$INSTALLER_CERTIFICATE" /usr/bin/productsign
fi
security set-key-partition-list -S "$PARTITIONS" -s -k "$password" "$keychain" >/dev/null
