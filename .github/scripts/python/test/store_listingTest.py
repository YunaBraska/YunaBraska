import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CHECK = Path(__file__).resolve().parents[3] / "product-pages" / "check-listing.py"


class ListingTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.site = self.root / "_site"
        self.site.mkdir()
        self.listing = self.root / "docs/app-store/metadata.md"
        self.listing.parent.mkdir(parents=True)
        for page in ("index", "documentation", "install", "privacy"):
            (self.site / f"{page}.html").write_text("<h1>Product</h1>")

    def check(self):
        return subprocess.run([sys.executable, CHECK, "docs/site"], cwd=self.root, capture_output=True, text=True)

    def test_oauth_links_must_survive_rendering_in_the_first_10000_bytes(self):
        config = self.root / "docs/site/_data/oauth.yml"
        config.parent.mkdir(parents=True)
        config.write_text("oauth_client_id: https://example.org/\noauth_redirect_uri: demo://auth\n")
        canonical = '<link rel="canonical" href="https://example.org/">'
        callback = '<link href="demo://auth" rel="redirect_uri">'
        page = self.site / "index.html"
        page.write_text(canonical + callback)
        self.assertEqual(self.check().returncode, 0)
        for html in (canonical, callback, canonical + "<!--" + callback + "-->",
                     canonical + callback.replace("redirect_uri", "alternate REDIRECT_URI"),
                     canonical + callback.replace("demo:", "wrong:"), "é" * 5000 + canonical + callback):
            with self.subTest(html=html[:80]):
                page.write_text(html, encoding="utf-8")
                result = self.check()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("oauth.yml", result.stdout)
        page.write_text(canonical + callback)
        config.write_text(config.read_text() + "oauth_redirect_uri: demo://auth\n")
        self.assertNotEqual(self.check().returncode, 0)

    def test_downloads_allow_pending_stores_but_not_ambiguous_links(self):
        page = self.site / "install.html"
        row = '<details id="homebrew"><summary>Homebrew</summary><code>brew install app</code></details>'
        page.write_text(row + '<div id="apple-store">Submitted</div>')
        self.assertEqual(self.check().returncode, 0)
        for invalid in (row, '<a href="">Store</a>', '<a href="#">Store</a>'):
            with self.subTest(invalid=invalid):
                page.write_text(row + invalid)
                self.assertNotEqual(self.check().returncode, 0)

    def test_not_a_store_app_still_requires_public_privacy_page(self):
        self.assertEqual(self.check().returncode, 0)
        (self.site / "privacy.html").unlink()
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("privacy.html", result.stdout)

    def test_incomplete_listing_is_reported_without_stopping_documentation(self):
        self.listing.write_text("**Name:** Demo\n\n**Description (iOS):**\n")
        result = self.check()
        self.assertEqual(result.returncode, 0)
        for key in ("Privacy URL", "Description", "Mac", "iPhone", "iPad"):
            self.assertIn(key, result.stdout)
        self.assertNotIn("::error", result.stdout)

    def test_invalid_images_are_not_counted_as_evidence(self):
        self.listing.write_text("**Name:** Demo\n")
        folder = self.listing.parent / "screenshots/mac/en-US"
        folder.mkdir(parents=True)
        (folder / "demo.png").write_bytes(b"not an image")
        self.assertIn("Mac", self.check().stdout)
