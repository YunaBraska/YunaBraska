"""Verify the language check against sparse-checkout-compatible Git trees."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CHECK = Path(__file__).resolve().parents[3] / "actions/app-languages/check.py"
CODES = "en zh-Hans hi es ar fr bn pt-BR id ur ru de ja pcm mr vi te sw ha tr sv".split()


class LanguageCheckTest(unittest.TestCase):
    def check(self, files, missing=None):
        with tempfile.TemporaryDirectory() as work:
            for name, body in files.items():
                target = Path(work) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(body)
            for args in (["init", "-q"], ["add", "."], ["-c", "user.name=Test", "-c",
                         "user.email=test@example.invalid", "commit", "-qm", "fixture"]):
                subprocess.run(["git", *args], cwd=work, check=True)
            result = subprocess.run([sys.executable, CHECK], cwd=work, text=True, capture_output=True)
            if missing:
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(missing, result.stderr)
            else:
                self.assertEqual(result.returncode, 0, result.stderr)

            return result.stdout

    def test_partial_catalogs_report_missing_keys_without_blocking_builds(self):
        files = {f"Resources/{code}.lproj/Localizable.strings": '"key" = "value";' for code in CODES}
        files["Resources/en.lproj/Localizable.strings"] += '\n"missing" = "value";'
        self.assertIn("::warning::", self.check(files))

    def test_swift_resources_include_variants_and_extra_languages(self):
        files = {f"Resources/{code}.lproj/Localizable.strings": '"key" = "value";' for code in CODES + ["it"]}
        self.check(files)
        del files["Resources/pcm.lproj/Localizable.strings"]
        files["Resources/pcm.lproj/InfoPlist.strings"] = '"NSCameraUsageDescription" = "value";'
        self.check(files, "pcm")

    def test_qt_catalogs_have_an_english_source(self):
        files = {f"ui/Test_{code}.ts": f'<TS language="{code}" sourcelanguage="en"/>' for code in CODES[1:]}
        self.check(files)
        del files["ui/Test_sv.ts"]
        self.check(files, "sv")

    def test_xcode_source_is_not_a_missing_translation(self):
        units = {code: {"stringUnit": {"value": "label"}} for code in CODES if code != "de"}
        def catalog():
            return {"Localizable.xcstrings": json.dumps({"sourceLanguage": "de", "strings": {"Titel": {"localizations": units}}})}
        self.check(catalog())
        del units["mr"]
        self.check(catalog(), "mr")

    def test_json_choices_do_not_count_if_empty(self):
        languages = [{"code": c, "text": {"title": "Label"}} for c in CODES]
        self.check({"ui/locales.json": json.dumps({"languages": languages})})
        languages[-1]["text"] = {}
        self.check({"ui/locales.json": json.dumps({"languages": languages})}, "sv")
        self.check({"README.md": "app"}, "No UI catalog")
