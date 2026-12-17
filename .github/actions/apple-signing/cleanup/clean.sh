#!/bin/sh
set -eu
[ -n "$KEYCHAIN" ] || exit 0
work=${KEYCHAIN%/*}
test "${work%/*}" = "${RUNNER_TEMP%/}"
test ! -L "$work"
case "${work##*/}" in apple-signing.??????) ;; *) exit 1 ;; esac
test "$KEYCHAIN" = "$work/signing.keychain-db"
trap 'rm -rf "$work"' EXIT
if [ -f "$KEYCHAIN" ]; then security delete-keychain "$KEYCHAIN"; fi
