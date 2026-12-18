"""Validate crawler-facing files without requiring JS or a network."""
from html.parser import HTMLParser
from pathlib import Path
import unittest
from xml.etree import ElementTree

SITE = Path(__file__).resolve().parents[1] / "site"
BASE = "https://eun-si123.github.io/html-kernel-os/"
PAGES = {"index.html": "", "live/index.html": "live/", "play.html": "play.html"}
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


class Links(HTMLParser):
    def __init__(self, document):
        super().__init__()
        self.canonical = []
        self.hrefs = []
        self.feed(document)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "link" and values.get("rel") == "canonical":
            self.canonical.append(values.get("href"))
        if tag == "a":
            self.hrefs.append(values.get("href"))


class SiteDiscoveryTests(unittest.TestCase):
    def test_sitemap_and_canonical_match_public_pages(self):
        sitemap = ElementTree.parse(SITE / "sitemap.xml")
        locations = [entry.text for entry in sitemap.findall(
            f"{SITEMAP_NS}url/{SITEMAP_NS}loc"
        )]
        self.assertCountEqual(locations, [BASE + path for path in PAGES.values()])
        for filename, path in PAGES.items():
            with self.subTest(filename=filename):
                document = Links((SITE / filename).read_text(encoding="utf-8"))
                self.assertEqual(document.canonical, [BASE + path])

    def test_plain_text_summary_is_discoverable_without_scripts(self):
        home = Links((SITE / "index.html").read_text(encoding="utf-8"))
        self.assertIn("./llms.txt", home.hrefs)
        summary = (SITE / "llms.txt").read_text(encoding="utf-8")
        self.assertTrue(summary.startswith("# HTMLK "))
        self.assertIn(BASE + "htmlk-language.json", summary)
        self.assertIn("/docs/STATUS.md", summary)
