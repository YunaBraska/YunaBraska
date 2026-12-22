from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import base64
import os
import plistlib
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[4]


class IosAppStoreWorkflowTest(unittest.TestCase):
    def test_public_downloads_do_not_depend_on_any_store(self):
        workflow = (ROOT / ".github/workflows/wc_app_delivery.yml").read_text()
        release = workflow.split("\n  release:\n")[1].split("\n\n  ")[0]
        self.assertNotIn("needs:", release)
        self.assertIn("inputs.mode == 'release'", release)
        self.assertIn("github.event_name == 'workflow_dispatch'", release)
        self.assertIn("github.event.repository.default_branch", release)
        self.assertIn("name: app-release", release)
        self.assertNotRegex(workflow, r"(?m)^\s*contents: write")

    def test_apple_targets_are_isolated_and_preflight_never_uploads(self):
        workflow = (ROOT / ".github/workflows/wc_app_delivery.yml").read_text()
        apple = workflow.split("\n  apple:\n")[1].split("\n\n  ")[0]
        self.assertIn("inputs.mode == 'snapshot' || inputs.mode == 'distribution'", apple)
        self.assertIn("fail-fast: false", apple)
        self.assertIn("platform: ${{ matrix.platform }}", apple)
        store = (ROOT / ".github/workflows/wc_apple_delivery.yml").read_text()
        self.assertIn("needs.candidate.result == 'success'", store)
        self.assertIn("needs.candidate.outputs.build == ''", store)
        for platform in ("macos", "ios"):
            self.assertIn(f"uses: ./.github/workflows/wc_{platform}_app_store.yml", store)
            self.assertIn(f"needs.{platform}.result == 'success'", store)

    @unittest.skipUnless(sys.platform == "darwin", "Requires macOS stat")
    def test_signed_native_package_size_is_advisory_but_missing_or_empty_files_fail(self):
        source = (ROOT / ".github/workflows/wc_macos_app_store.yml").read_text()
        block = source.split("Record signed package size")[1].split("run: |")[1].split("\n      - ")[0]
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "dist/app-store/Example.pkg"
            package.parent.mkdir(parents=True)
            for size in (None, 0, 80000001):
                if size is not None:
                    with package.open("wb") as file:
                        file.truncate(size)
                result = subprocess.run(["sh", "-ec", block], cwd=tmp, text=True, capture_output=True,
                                        env={**os.environ, "PACKAGE": str(package)})
                self.assertEqual(result.returncode == 0, bool(size), result.stderr)
                if size:
                    self.assertIn("measured_bytes=80000001 target_bytes=80000000", result.stderr)

    def test_native_inputs_are_downloaded_from_the_qualified_run_before_signing(self):
        for platform in ("macos", "ios"):
            package = (ROOT / f".github/workflows/wc_{platform}_app_store.yml").read_text()
            self.assertIn("run-id: ${{ inputs.qualified_run }}", package)
            self.assertIn("native-package-store-" + platform + "-", package)
            if platform == "ios":
                self.assertIn("name: native-package-store-ios-arm64-", package)
            self.assertLess(package.index("inputs.qualified_run"), package.index("id: signing"))
        delivery = (ROOT / ".github/workflows/wc_apple_delivery.yml").read_text()
        self.assertIn("needs.candidate.outputs.run || github.run_id", delivery)
        self.assertNotIn("inputs.prebuilt ||", delivery)

    def setUp(self):
        self.workflow = (ROOT / ".github/workflows/wc_ios_app_store.yml").read_text(encoding="utf-8")

    def test_packages_one_signed_iphone_and_ipad_app(self):
        for required in (
            "IOS_DISTRIBUTION_CERTIFICATE",
            "IOS_APP_STORE_PROFILE",
            "scripts/package-ios-app-store.sh",
            "dist/app-store/${APP_NAME}.ipa",
            'xcrun lipo "${app}/${executable}" -verify_arch arm64',
            "UIDeviceFamily:0",
            "UIDeviceFamily:1",
            "codesign --verify --deep --strict",
            "ios-app-store-package",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.workflow)

    @contextmanager
    def mac_store_import(self, installer):
        action = ROOT / ".github/actions/apple-signing"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            # Only these utilities and the test security command are reachable.
            for exe in ("bin/sh", "bin/rm", "bin/cat", "bin/mv", "bin/chmod", "usr/bin/awk",
                        "usr/bin/mktemp", "usr/bin/base64", "usr/bin/uuidgen"):
                (root / Path(exe).name).symlink_to("/" + exe)
            security = root / "security"
            security.write_text("""#!/bin/sh
case "$1" in
  create-keychain) > "$4" ;;
  import|set-keychain-settings|unlock-keychain|set-key-partition-list) ;;
  cms)
    [ "$5" = -k ] && [ "$6" = "$KEYCHAIN" ] || { echo "Job keychain required" >&2; exit 1; }
    cat "$4" ;;
  find-identity)
    echo '1) APP "Mac App Distribution: Fixture"'
    if [ "$INSTALLER" = yes ]; then echo '2) PKG "Mac Installer Distribution: Fixture"'; fi ;;
  delete-keychain) rm "$2" ;;
  *) exit 2 ;;
esac
""")
            security.chmod(0o700)
            profile = {"Name": "Test", "UUID": "ABCD", "TeamIdentifier": ["TEAM"],
                       "Entitlements": {"com.apple.application-identifier": "TEAM.test"}}
            env = dict(PATH=temp, RUNNER_TEMP=temp, GITHUB_ACTION_PATH=str(action), GITHUB_OUTPUT=str(root / "output"),
                       DISTRIBUTION="macos", CERTIFICATE="QQ==", INSTALLER_CERTIFICATE="Qg==", CERTIFICATE_PASSWORD="test",
                       BUNDLE_ID="test", PROFILE=base64.b64encode(plistlib.dumps(profile)).decode(),
                       INSTALLER="yes" if installer else "no")
            result = subprocess.run(["/bin/sh", action / "import.sh"], env=env, text=True, capture_output=True)
            yield root, result

    @unittest.skipUnless(sys.platform == "darwin", "Store profiles require PlistBuddy")
    def test_mac_profile_is_readable_after_embedding_but_signing_material_stays_private(self):
        with self.mac_store_import(installer=True) as (root, result):
            self.assertEqual(result.returncode, 0, result.stderr)
            output = dict(line.split("=", 1) for line in (root / "output").read_text().splitlines())
            keychain = Path(output["keychain"])
            self.assertEqual(keychain.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual(keychain.stat().st_mode & 0o777, 0o600)
            embedded = root / "Fixture.app/Contents/embedded.provisionprofile"
            embedded.parent.mkdir(parents=True)
            subprocess.run(["/bin/cp", output["profile_path"], embedded], umask=0o022, check=True)
            self.assertEqual(embedded.stat().st_mode & 0o777, 0o644)

    @unittest.skipUnless(sys.platform == "darwin", "Store profiles require PlistBuddy")
    def test_missing_installer_identity_fails_and_removes_the_job_directory(self):
        with self.mac_store_import(installer=False) as (root, result):
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Missing Mac Installer Distribution identity", result.stderr)
            self.assertFalse(list(root.glob("apple-signing.*")))
            self.assertFalse((root / "output").exists())

    def test_store_signing_probe_is_bounded_before_compilation(self):
        for platform in ("ios", "macos"):
            source = (ROOT / f".github/workflows/wc_{platform}_app_store.yml").read_text()
            setup = source.split("id: signing", 1)[1].split("Build Store App", 1)[0]
            self.assertIn("timeout-minutes: 5", setup)
        profile = (ROOT / ".github/actions/apple-signing/store-profile.sh").read_text()
        self.assertIn('codesign --keychain "$KEYCHAIN"', profile)
        self.assertIn('productsign --keychain "$KEYCHAIN"', profile)

    def test_store_imports_are_scoped_to_the_packaging_job(self):
        for platform in ("ios", "macos"):
            source = (ROOT / f".github/workflows/wc_{platform}_app_store.yml").read_text()
            with self.subTest(platform=platform):
                self.assertNotIn("Apple-Actions/import-codesign-certs", source)
                self.assertIn("uses: $/.github/actions/apple-signing", source)
                self.assertIn(f"distribution: {platform}", source)
                self.assertIn("MACOS_SIGNING_KEYCHAIN: ${{ steps.signing.outputs.keychain }}", source)
                self.assertNotIn("${HOME}/Library", source)
                self.assertIn("uses: $/.github/actions/apple-signing/cleanup", source.split("if: always()")[-1])
                self.assertLess(source.index("apple-signing/cleanup"), source.index("actions/upload-artifact@"))
                if platform == "macos":
                    self.assertLess(source.index("uses: $/.github/actions/check-apple-store"),
                                    source.index("uses: $/.github/actions/apple-signing/installer"))
                    self.assertIn("identity: ${{ steps.signing.outputs.installer_identity }}", source)
                else:
                    self.assertIn('OTHER_CODE_SIGN_FLAGS', source)

    def test_profile_and_signed_app_must_match_the_registered_identifier(self):
        profile = (ROOT / ".github/actions/apple-signing/store-profile.sh").read_text()
        self.assertIn('test "$profile_identifier" = "$team_id.$BUNDLE_ID"', profile)
        self.assertIn('test "${signed_identifier}" = "${TEAM_ID}.${BUNDLE_ID}"', self.workflow)
        self.assertIn('test "$(/usr/libexec/PlistBuddy -c \'Print :CFBundleIdentifier\' "${plist}")" = "${BUNDLE_ID}"', self.workflow)

    def test_only_stable_installations_are_selected_by_version_in_an_offline_job(self):
        with tempfile.TemporaryDirectory() as root:
            script = ROOT / ".github/actions/apple-toolchain/select-xcode.py"
            candidates = []
            for name, version, kind in [("Xcode_28", "28", "Beta"), ("Xcode_27.9", "27.9", "GM"),
                                        ("Xcode_27.10_Release_Candidate", "27.10", "GM"),
                                        ("Xcode_30\nOTHER=1", "30", "GM")]:
                app = Path(root) / f"{name}.app/Contents"
                developer = app / "Developer"
                (developer / "usr/bin").mkdir(parents=True)
                (developer / "usr/bin/xcodebuild").touch()
                (app / "version.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": version}))
                (app / "Resources").mkdir()
                (app / "Resources/LicenseInfo.plist").write_bytes(plistlib.dumps({"licenseType": kind}))
                candidates.append(developer)
            command = [sys.executable, "-I", script]
            result = subprocess.run(command + candidates, text=True, capture_output=True, check=True)
            self.assertEqual(result.stdout.strip(), str(candidates[2].resolve()))
            unavailable = subprocess.run(command + candidates[:1], text=True, capture_output=True)
            self.assertNotEqual(unavailable.returncode, 0)
            self.assertIn("stable Xcode", unavailable.stderr)

    def test_apple_builds_use_the_brewfile_without_installing_or_upgrading(self):
        workflow = (ROOT / ".github/workflows/wc_swift_build_common.yml").read_text()
        commands = [line.strip() for line in workflow.splitlines() if "brew bundle " in line]
        self.assertEqual(commands, ["brew bundle check --no-upgrade --verbose",
                                    "tools=$(brew bundle exec -- /usr/bin/printenv PATH)"])
        self.assertIn('export PATH="$tools:$PATH"', workflow)
        self.assertIn("if test -f Brewfile; then", workflow)

    def test_apple_builds_select_xcode_for_the_job_only(self):
        action = (ROOT / ".github/actions/apple-toolchain/action.yml").read_text()
        self.assertIn("DEVELOPER_DIR=", action)
        self.assertIn('>> "$GITHUB_ENV"', action)
        for command in ("setup-xcode@", "sudo", "xcode-select --switch", "xcode-select -s"):
            self.assertNotIn(command, action)

    def test_apple_builds_use_the_same_stable_toolchain_and_marketing_version(self):
        workflows = ROOT / ".github/workflows"
        runner = next(line.split()[-1] for line in (workflows / "test-ios-app-store.yml").read_text().splitlines()
                      if line.strip().startswith("runs-on:"))
        self.assertRegex(runner, r"^xcode-[1-9][0-9]*$")
        for name in ("ios_app_store", "macos_app_store", "apple_delivery", "swift_build_common", "cpp_macos_build"):
            workflow = (workflows / f"wc_{name}.yml").read_text()
            with self.subTest(worker=name):
                label = f'["{runner}", "macos-15-intel"]' if name == "cpp_macos_build" else f"runs-on: {runner}\n"
                self.assertIn(label, workflow)
                if name == "cpp_macos_build":
                    self.assertIn("runs-on: ${{ matrix.runner }}", workflow)
                    self.assertIn("name: \"🍎 ${{ startsWith(matrix.runner, 'xcode-') && 'macos-latest' || matrix.runner }}\"", workflow)
                self.assertIn("uses: $/.github/actions/apple-toolchain", workflow)
                self.assertNotIn("/Applications/Xcode_", workflow)
                if name != "cpp_macos_build":
                    self.assertIn("uses: $/.github/actions/app-version", workflow)

    def test_date_version_has_one_spelling_and_no_future_or_snapshot(self):
        command = [sys.executable, ROOT / ".github/actions/app-version/version.py"]
        now = datetime.now(timezone.utc).date()
        actual = subprocess.check_output(command, text=True).strip()
        today = datetime.now(timezone.utc).date()
        self.assertIn(actual, {f"version={d.year}.{d.month}.{d.day}" for d in (now, today)})
        self.assertEqual(subprocess.check_output(command + ["2024.2.29"], text=True), "version=2024.2.29\n")
        for value in ("", "1.0.0", "v2024.3.1", "2024.02.29", "2025.2.29", "2025.4.31",
                      "9999.1.1", "2025.3.1-SNAPSHOT", "2025.2.1\nversion=anything"):
            with self.subTest(value=value):
                result = subprocess.run(command + [value], text=True, capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")


@unittest.skipUnless(sys.platform == "darwin", "Signing checks require macOS")
class IsolatedSigningTest(unittest.TestCase):
    script = ROOT / ".github/actions/apple-signing/preflight/check.py"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.app = self.work / "Test App.app"
        self.binary = self.app / "Contents/MacOS/probe"
        self.binary.parent.mkdir(parents=True)
        shutil.copy("/usr/bin/true", self.binary)
        (self.app / "Contents/Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": "example.test", "CFBundleExecutable": "probe", "CFBundlePackageType": "APPL",
            "CFBundleVersion": "1", "CFBundleShortVersionString": "1.0.0",
        }))

    def run_check(self, signer, certificate, password, **options):
        env = dict(APP=str(self.app), TMPDIR=str(self.work), RCODESIGN=signer,
                   CERTIFICATE=certificate, CERTIFICATE_PASSWORD=password, **options)
        result = subprocess.run([sys.executable, "-I", self.script], env=env, text=True, capture_output=True)
        self.assertNotIn(password, result.stdout + result.stderr)
        self.assertNotIn(certificate, result.stdout + result.stderr)
        self.assertFalse(list(self.work.glob("apple-signing-check.*")))
        self.assertEqual(self.binary.read_bytes(), Path("/usr/bin/true").read_bytes())
        self.assertFalse((self.app / "Contents/_CodeSignature").exists())
        return result

    def test_refuses_an_unverified_signer(self):
        result = self.run_check("/usr/bin/true", "test-certificate", "test-password", RUNNER_TEMP=str(self.work))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unexpected rcodesign binary", result.stderr)

    def test_mac_store_identity_cannot_fall_back_to_direct_signing(self):
        permissions = self.work / "Store.entitlements"
        permissions.write_bytes(plistlib.dumps({"com.apple.application-identifier": "EXAMPLE123.example.test"}))
        result = self.run_check("/usr/bin/true", "test-certificate", "test-password",
                                RUNNER_TEMP=str(self.work), ENTITLEMENTS=str(permissions))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("require an embedded profile", result.stderr)

    def test_bundle_must_match_the_whole_app_id_after_the_prefix(self):
        permissions = self.work / "Store.entitlements"
        permissions.write_bytes(plistlib.dumps({"com.apple.application-identifier": "EXAMPLE123.other.example.test"}))
        (self.app / "Contents/embedded.provisionprofile").touch()
        result = self.run_check("/usr/bin/true", "test-certificate", "test-password",
                                RUNNER_TEMP=str(self.work), ENTITLEMENTS=str(permissions))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bundle identifier", result.stderr)

    @unittest.skipUnless(os.environ.get("RCODESIGN"), "Set RCODESIGN to the official binary to test signing")
    def test_signs_only_the_copy_and_cleans_up_on_success_and_bad_password(self):
        password = secrets.token_hex(16)
        (self.work / "cert.conf").write_text(
            "[req]\ndistinguished_name=dn\n[dn]\n[code]\nbasicConstraints=critical,CA:FALSE\n"
            "keyUsage=critical,digitalSignature\nextendedKeyUsage=codeSigning\n")
        subprocess.run(["/usr/bin/openssl", "req", "-config", "cert.conf", "-extensions", "code",
                        "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "1",
                        "-subj", "/CN=Test", "-keyout", "key", "-out", "cert"], cwd=self.work,
                       stderr=subprocess.PIPE, check=True)
        archive = subprocess.check_output(["/usr/bin/openssl", "pkcs12", "-export", "-inkey", "key",
                                           "-in", "cert", "-passout", "env:TEST_PASSWORD"],
                                          cwd=self.work, env={"TEST_PASSWORD": password})
        certificate = base64.b64encode(archive).decode()
        signer = os.environ["RCODESIGN"]
        result = self.run_check(signer, certificate, password)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("App signature verified", result.stdout)
        rejected = self.run_check(signer, certificate, "wrong-password")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("rcodesign failed", rejected.stderr)


if __name__ == "__main__":
    unittest.main()
