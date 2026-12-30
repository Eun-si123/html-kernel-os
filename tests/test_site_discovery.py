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
        self.describedby = []
        self.hrefs = []
        self.feed(document)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "link":
            rels = values.get("rel", "").lower().split()
            if "canonical" in rels:
                self.canonical.append(values.get("href"))
            if "describedby" in rels:
                self.describedby.append((values.get("type"), values.get("href")))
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

    def test_pages_advertise_the_plain_text_summary_with_describedby(self):
        for filename in PAGES:
            with self.subTest(filename=filename):
                document = Links((SITE / filename).read_text(encoding="utf-8"))
                self.assertEqual(len(document.describedby), 1)
                media_type, href = document.describedby[0]
                self.assertEqual(media_type, "text/plain")
                self.assertTrue(href.endswith("llms.txt"))
                self.assertFalse(href.startswith("/"))
                self.assertEqual(((SITE / filename).parent / href).resolve(),
                                 (SITE / "llms.txt").resolve())

    def test_llms_txt_states_the_retrieval_and_evidence_contract(self):
        summary = (SITE / "llms.txt").read_text(encoding="utf-8")
        paragraph = next((line for line in summary.splitlines()
                          if line.startswith("Retrieval and evidence contract:")),
                         None)
        self.assertIsNotNone(paragraph)
        self.assertIn("source plus tests", paragraph)
        self.assertIn("docs/STATUS.md", paragraph)
        self.assertIn("docs/ROADMAP.md", paragraph)
        self.assertLess(paragraph.index("source plus tests"),
                        paragraph.index("docs/STATUS.md"))
        self.assertLess(paragraph.index("docs/STATUS.md"),
                        paragraph.index("docs/ROADMAP.md"))
        self.assertIn("not evidence of bare-metal hardware support", paragraph)
