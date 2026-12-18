#!/bin/sh
set -eu
umask 077
work=${KEYCHAIN%/*}
plist="$work/profile.plist"
trap 'rm -f "$plist"' EXIT
printf '%s' "$PROFILE" | base64 -D > "$work/profile"
security cms -D -i "$work/profile" > "$plist"
field() {
  /usr/libexec/PlistBuddy -c "Print :$1" "$plist"
}
team_id=$(field TeamIdentifier:0)
profile_name=$(field Name)
profile_uuid=$(field UUID)
case "$profile_uuid" in ''|*[!0-9A-Fa-f-]*) exit 1 ;; esac

if [ "$DISTRIBUTION" = ios ]; then
  profile_identifier=$(field Entitlements:application-identifier)
  identity=$(security find-identity -v -p codesigning "$KEYCHAIN" | sed -n 's/.*"\(Apple Distribution:.*\)"/\1/p' | sed -n '1p')
  directory="$work/Library/Developer/Xcode/UserData/Provisioning Profiles"
  mkdir -p "$directory"
  path="$directory/$profile_uuid.mobileprovision"
else
  profile_identifier=$(field Entitlements:com.apple.application-identifier)
  identities=$(security find-identity -v "$KEYCHAIN")
  identity=$(printf '%s\n' "$identities" | awk '/"Mac App Distribution:|"Apple Distribution:|"3rd Party Mac Developer Application:/ {print $2; exit}')
  installer=$(printf '%s\n' "$identities" | awk '/"Mac Installer Distribution:|"3rd Party Mac Developer Installer:/ {print $2; exit}')
  test -n "$installer" || { echo "Missing Mac Installer Distribution identity." >&2; exit 1; }
  printf 'installer_identity=%s\n' "$installer" >> "$GITHUB_OUTPUT"
  path="$work/profile.provisionprofile"
fi
test -n "$identity" || { echo "Missing Store distribution identity." >&2; exit 1; }
test "$profile_identifier" = "$team_id.$BUNDLE_ID" || { echo 'Profile does not match the app identifier.' >&2; exit 1; }
mv "$work/profile" "$path"
if [ "$DISTRIBUTION" = macos ]; then
  # cp preserves restrictive modes when embedding the profile in a root-owned installer.
  chmod 0644 "$path"
fi
{
  printf 'identity=%s\nteam_id=%s\n' "$identity" "$team_id"
  printf 'profile_name=%s\nprofile_uuid=%s\nprofile_path=%s\n' "$profile_name" "$profile_uuid" "$path"
} >> "$GITHUB_OUTPUT"
