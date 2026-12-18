#!/bin/sh
set -eu
: "${INSTALLER_IDENTITY:?Missing installer identity}" "${BUNDLE_ID:?Missing bundle identifier}"
case "$APP" in *.app) ;; *) echo 'Expected a .app bundle.' >&2; exit 1 ;; esac
test -d "$APP" && test ! -L "$APP" || { echo 'Missing or linked app.' >&2; exit 1; }
test -f "$MACOS_SIGNING_KEYCHAIN" || { echo 'Missing job keychain.' >&2; exit 1; }
package="${APP%.app}.pkg"
if [ -e "$package" ] || [ -L "$package" ]; then
  echo "Installer already exists: $package" >&2
  exit 1
fi

info="$APP/Contents/Info.plist"
identifier=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$info")
test "$identifier" = "$BUNDLE_ID" || { echo "Unexpected bundle identifier: $identifier" >&2; exit 1; }
category=$(/usr/libexec/PlistBuddy -c 'Print :LSApplicationCategoryType' "$info")
test -n "$category" || { echo 'Empty application category.' >&2; exit 1; }
if [ -d "$APP/Contents/Resources" ]; then
  find "$APP/Contents/Resources" -type d -name '*.bundle' -exec sh -ec '
    for bundle do
      id=$(/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" "$bundle/Contents/Info.plist")
      test -n "$id" || { echo "Missing resource bundle identifier: $bundle" >&2; exit 1; }
    done
  ' sh {} +
fi
codesign --verify --deep --strict --verbose=2 "$APP"
sandbox=$(codesign -d --xml --entitlements - "$APP" | plutil -extract 'com\.apple\.security\.app-sandbox' raw -expect bool -o - -)
test "$sandbox" = true || { echo 'Missing App Sandbox entitlement.' >&2; exit 1; }

stage=$(mktemp -d "${RUNNER_TEMP%/}/store-installer.XXXXXX")
trap 'rm -rf "$stage"' EXIT
trap 'exit 1' HUP INT TERM
productbuild --component "$APP" /Applications "$stage/unsigned.pkg"
productsign --keychain "$MACOS_SIGNING_KEYCHAIN" --sign "$INSTALLER_IDENTITY" "$stage/unsigned.pkg" "$stage/signed.pkg"
pkgutil --check-signature "$stage/signed.pkg"
mv "$stage/signed.pkg" "$package"
