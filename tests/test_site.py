"""Static website smoke tests. These are NOT browser or kernel execution tests."""
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
import ast
import re
import unittest
from urllib.parse import urljoin, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.references = []
        self.anchors = []
        self.scripts = []
        self.stylesheets = []
        self.images = []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.append(a["id"])
        if "aria-controls" in a:
            self.references.append(a["aria-controls"])
        if tag == "a" and "href" in a:
            self.anchors.append((a["href"], a.get("target"), a.get("rel", "")))
        if tag == "img":
            self.images.append(a["src"])
        if tag == "source" and "srcset" in a:
            self.images.extend(item.split()[0] for item in a["srcset"].split(","))
        if tag == "script" and "src" in a:
            self.scripts.append(a["src"])
        if tag == "link" and a.get("rel") == "stylesheet":
            self.stylesheets.append(a.get("href"))


class PageChrome(HTMLParser):
    """Collect the shared masthead and footer of one page.

    The site keeps one navigation and one footer on every page, written by hand
    (there is no site build step), so the tests have to guard against drift.
    """

    def __init__(self):
        super().__init__()
        self.stack = []
        self.nav = []
        self.footer = []
        self._link = None
        self._text = []

    def _inside(self, kind):
        return any(flag == kind for _, flag in self.stack)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get('class') or '').split()
        flag = 'nav' if tag == 'nav' and 'nav' in classes else (
            'footer' if tag == 'footer' and 'footer' in classes else '')
        self.stack.append((tag, flag))
        if tag == 'a' and (self._inside('nav') or self._inside('footer')):
            self._link = {'href': a.get('href'), 'current': a.get('aria-current')}
            self._text = []

    def handle_data(self, data):
        if self._link is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self._link is not None:
            label = ' '.join(''.join(self._text).split())
            if self._inside('nav'):
                self.nav.append({'label': label, 'href': self._link['href'],
                                 'current': self._link['current']})
            elif self._inside('footer'):
                self.footer.append(self._link['href'])
            self._link = None
        while self.stack:
            name, _ = self.stack.pop()
            if name == tag:
                break


class SiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (SITE / "index.html").read_text(encoding="utf-8")
        cls.parser = PageParser()
        cls.parser.feed(cls.html)

    def test_referenced_panels_and_navigation_targets_exist(self):
        self.assertEqual(len(self.parser.ids), len(set(self.parser.ids)))
        ids = set(self.parser.ids)
        for ref in self.parser.references:
            self.assertIn(ref, ids)
        for href, _, _ in self.parser.anchors:
            if href.startswith("#"):
                self.assertIn(href[1:], ids, f"missing section: {href}")

    def test_assets_exist_and_js_syntax_can_be_checked(self):
        self.assertIn("./app.js", self.parser.scripts)
        self.assertIn("./styles.css?v=20261225-panels1", self.parser.stylesheets)
        for asset in self.parser.scripts + self.parser.stylesheets:
            asset_path = asset.split("?", 1)[0]
            self.assertTrue((SITE / asset_path).is_file(), asset)

    def test_external_links_protect_reverse_tab(self):
        for href, target, rel in self.parser.anchors:
            if target == "_blank":
                self.assertTrue(href.startswith("https://"))
                self.assertIn("noopener", rel.split())
                self.assertIn("noreferrer", rel.split())

    def test_the_site_reports_tested_boot_and_limits(self):
        self.assertIn("QEMU(BIOS)에서 커널 예제", self.html)
        self.assertIn("읽기 전용", self.html)
        self.assertIn("./play.html", self.html)
        self.assertIn("다중 프로세서(SMP) 동작은 아직 검증하지 않았습니다", self.html)
        self.assertIn("M5 Live에서 Ring 3", self.html)
        for name in ("M3", "M4", "M5", "M6"):
            self.assertIn(f'<span class="milestone-no">{name}</span>', self.html)
        self.assertNotIn("파일 시스템·스케줄러·실기기 부팅은 아직 미구현", self.html)
        self.assertRegex(self.html, r'<html lang="ko">')

    def test_published_native_example_count_matches_the_qemu_corpus(self):
        # Read the declared corpus without importing a script that runs QEMU.
        runner = ROOT / "scripts/test_native_kernel.py"
        programs = next(ast.literal_eval(node.value)
                        for node in ast.parse(runner.read_text(encoding="utf-8")).body
                        if isinstance(node, ast.Assign)
                        and any(isinstance(t, ast.Name) and t.id == "PROGRAMS"
                                for t in node.targets))
        self.assertIn(f"커널 예제 {len(programs)}개", self.html)
        self.assertIn("Linux에서는 직접·간접 재귀를 max_depth와 4 MiB 스택 예산 안에서 허용합니다", self.html)
        self.assertIn("HTMLK_STACK_OVERFLOW, 종료 코드 68", self.html)
        self.assertNotIn("직접·간접 재귀는 컴파일 단계에서 거부합니다", self.html)

    def test_browser_laboratory_has_static_assets_and_truthful_status(self):
        html = (SITE / "play.html").read_text(encoding="utf-8")
        script = (SITE / "play.js").read_text(encoding="utf-8")
        self.assertTrue((SITE / "play.css").is_file())
        self.assertTrue((SITE / "vendor/libv86.mjs").is_file())
        self.assertTrue((SITE / "vendor/v86.wasm").is_file())
        self.assertTrue((SITE / "vendor/v86-bochs-vga.js").is_file())
        self.assertTrue((SITE / "vendor/cpu-worker.js").is_file())
        self.assertIn("options.cpu_worker_url = './vendor/cpu-worker.js'", script)
        self.assertIn("mount(buffer, demo, false)", script)
        self.assertIn('id="boot-output"', html)
        self.assertIn('id="boot-start"', html)
        self.assertIn("serial0-output-byte", script)
        self.assertIn('value="video" selected', html)
        self.assertIn("html-kernel-video.iso", script)
        self.assertIn('id="boot-replay"', html)
        self.assertIn('id="replay-speed"', html)
        self.assertIn('id="display-fullscreen"', html)
        self.assertIn("serialVerified", script)
        self.assertIn("playRecordedSerial", script)
        self.assertIn("requestFullscreen()", script)
        self.assertIn("가상 CPU의 실행 속도는 바뀌지 않습니다", script)
        self.assertIn("BIOS가 VGA에", html)
        pages = (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8")
        self.assertIn("html-kernel-video.iso public/html-kernel-video.iso", pages)
        for filename in ("kernel.html", "framebuffer-kernel.html",
                         "math-kernel.html", "functions-kernel.html",
                         "scoped-functions-kernel.html", "else-kernel.html",
                         "u32-kernel.html", "signed-bits-kernel.html"):
            self.assertIn(f"examples/{filename} public/examples/{filename}", pages)
            self.assertIn(f"source: '{filename}'", script)
            self.assertTrue((ROOT / "examples" / filename).is_file())
        for control in ("vm-pace", "vm-pause", "boot-latest", "boot-events",
                        "boot-source", "boot-source-note", "boot-source-path",
                        "live-tag"):
            self.assertIn(f'id="{control}"', html)
        self.assertIn("screen-put-char", script)
        self.assertIn("recordVgaCell", script)
        self.assertIn("latestEvent.textContent = kind", script)
        self.assertIn("가상 CPU 실행 재개", script)
        self.assertIn("sourceLineForLiteral", script)
        self.assertIn("output.textContent = serial", script)
        self.assertIn("machine.run()", script)
        self.assertIn("machine.stop()", script)
        self.assertIn("관찰 모드", script)
        self.assertIn("ELF 커널과 Limine 부트로더", html)
        self.assertIn("python scripts/test_video_screen.py", pages)
        self.assertIn("html-kernel.iso", script)
        self.assertIn("html-kernel-math.iso", script)
        self.assertIn("html-kernel-functions.iso", script)
        self.assertIn("html-kernel-scoped.iso", script)
        self.assertIn("html-kernel-else.iso", script)
        self.assertIn("html-kernel-u32.iso", script)
        self.assertIn("html-kernel-signed.iso", script)
        self.assertIn('value="signed"', html)
        self.assertIn('value="u32"', html)
        self.assertIn('value="branches"', html)
        self.assertIn('value="scoped"', html)
        self.assertIn('value="functions"', html)
        self.assertIn('id="kernel-demo"', html)
        self.assertIn("condition PASS", script)
        self.assertIn("./vendor/v86.wasm", script)
        self.assertIn("물리 PC에서의 동작은 검증하지 않았습니다", html)

    def test_small_site_fixes_keep_accessibility_and_commands_truthful(self):
        home = (SITE / "index.html").read_text(encoding="utf-8")
        live = (SITE / "live/index.html").read_text(encoding="utf-8")
        script = (SITE / "play.js").read_text(encoding="utf-8")
        self.assertNotIn('aria-live="polite" aria-live="polite"', home)
        self.assertEqual(home.count('id="copy-code" aria-live="polite"'), 1)
        self.assertIn("<code>python3 scripts/htmlk.py check</code>", live)
        self.assertIn("<code>python3 scripts/htmlk.py build</code>", live)
        self.assertNotIn("<code>htmlk check</code>", live)
        self.assertNotIn("<code>htmlk build</code>", live)
        demo = script[script.index("function useDemo()"):
                      script.index("function onSerialByte")]
        self.assertIn("start.textContent = '부팅 시작';", demo)
        stop = script[script.index("stop.addEventListener('click'"):]
        self.assertIn("start.textContent = '다시 부팅';", stop)

    def test_editorial_layout_preserves_functionality_and_accessibility(self):
        home = (SITE / "index.html").read_text(encoding="utf-8")
        lab = (SITE / "play.html").read_text(encoding="utf-8")
        css = (SITE / "styles.css").read_text(encoding="utf-8")
        lab_css = (SITE / "play.css").read_text(encoding="utf-8")
        for text in ('class="skip-link"', 'id="main"'):
            self.assertIn(text, home)
            self.assertIn(text, lab)
        for text in ('id="tab-html"', 'id="tab-c"', 'id="copy-code"'):
            self.assertIn(text, home)
        for text in ('aria-current="page"', 'id="boot-stop"',
                     'id="iso-download"', 'aria-live="polite"',
                     'id="screen_container"'):
            self.assertIn(text, lab)
        for key in ("basic", "math", "functions", "scoped",
                    "branches", "u32", "signed"):
            self.assertIn(f'value="{key}"', lab)
        for text in ("--paper:", "--ink:", "focus-visible", "prefers-reduced-motion:reduce"):
            self.assertIn(text, css)
        self.assertIn('href="./styles.css?v=20261225-panels1"', home)
        self.assertIn('href="./styles.css?v=20261225-panels1"', lab)
        self.assertIn('href="./play.css?v=20261225-panels1"', lab)
        self.assertIn("@media(max-width:480px)", lab_css)
        self.assertIn("aspect-ratio: 4/3", lab_css)
        self.assertIn("object-fit: contain", lab_css)
        self.assertIn("grid-template-columns: minmax(0,1fr)", lab_css)
        self.assertIn(".split-evidence", lab_css)
        self.assertIn(".boot-events", lab_css)
        self.assertIn(".source-view", lab_css)
        # The instrument panels are one shared component in styles.css; the
        # page stylesheets only set their column split and inner content.
        self.assertIn(".tool-grid", css)
        self.assertIn(".panel-head", css)
        self.assertIn(".panel-index", css)
        for local in (".lab-pane", ".trace-panel", ".lab-grid", ".trace-grid"):
            self.assertNotIn(local, lab_css)
        self.assertNotIn("@import", css)
        self.assertNotIn("linear-gradient(", css)
        self.assertNotIn("radial-gradient(", css)

    def test_os_color_scheme_on_home_and_boot_lab(self):
        home = (SITE / "index.html").read_text(encoding="utf-8")
        lab = (SITE / "play.html").read_text(encoding="utf-8")
        css = (SITE / "styles.css").read_text(encoding="utf-8")
        for page in (home, lab):
            self.assertIn('media="(prefers-color-scheme: light)"', page)
            self.assertIn('media="(prefers-color-scheme: dark)"', page)
        self.assertIn('color-scheme: light;', css)
        self.assertIn('@media (prefers-color-scheme: dark)', css)
        self.assertIn('color-scheme: dark;', css)
        self.assertIn('--paper: #0b0b0e;', css)
        self.assertIn('.lab-status-bar', css)
        boot_css = (SITE / "play.css").read_text(encoding="utf-8")
        # The lab chrome (status bar, panes) now takes its dark surfaces from the
        # shared tokens in styles.css, so the page-level dark override that was
        # added for the 2026-11-23 cascade is gone on purpose. Page CSS must not
        # reintroduce a hard-coded light surface that would beat the tokens.
        self.assertNotIn('background:#efede5', boot_css)
        self.assertIn('var(--sunken)', boot_css)
        self.assertIn('play.css?v=20261225-panels1', lab)

    def test_cover_uses_the_compiler_starter_and_recorded_boot_output(self):
        starter = (ROOT / "examples/starters/hello.html").read_text(encoding="utf-8")
        code = re.search(r'<pre class="sample"[^>]*><code>(.*?)</code>', self.html, re.S)
        self.assertIsNotNone(code)
        self.assertEqual(unescape(code.group(1)), starter[starter.index("<program>"):].strip())
        kernel = (ROOT / "examples/kernel.html").read_text(encoding="utf-8")
        output = "\n".join(re.findall(r"<print>(.*?)</print>", kernel))
        self.assertIn(f"<code>{output}</code>", self.html)

    def test_site_fragment_links_and_images_resolve_in_the_pages_subdirectory(self):
        pages = {}
        for path in ("index.html", "play.html", "live/index.html"):
            parser = PageParser()
            parser.feed((SITE / path).read_text(encoding="utf-8"))
            pages["/html-kernel-os/" + path] = parser
        for path, parser in pages.items():
            for href, _, _ in parser.anchors:
                url = urlsplit(urljoin("https://site.test" + path, href))
                if url.netloc == "site.test" and url.fragment:
                    target = url.path + "index.html" if url.path.endswith("/") else url.path
                    self.assertIn(target, pages)
                    self.assertIn(url.fragment, pages[target].ids, href)
            for image in parser.images:
                url = urlsplit(urljoin("https://site.test" + path, image))
                self.assertEqual(url.netloc, "site.test")
                self.assertTrue(url.path.startswith("/html-kernel-os/assets/"))
                self.assertTrue((SITE / url.path.removeprefix("/html-kernel-os/")).is_file())

    def test_copy_button_and_tabs_have_handlers(self):
        js = (SITE / "app.js").read_text(encoding="utf-8")
        self.assertIn("navigator.clipboard.writeText", js)
        self.assertIn("aria-selected", js)
        self.assertIn("keydown", js)

    def test_every_page_shares_one_navigation_and_one_footer(self):
        """One site, not three: identical masthead targets and footer links.

        Targets are compared after resolving them against each page's own
        directory, so live/index.html legitimately writes ../index.html.
        """
        pages = {
            "index.html": SITE / "index.html",
            "play.html": SITE / "play.html",
            "live/index.html": SITE / "live" / "index.html",
        }
        navs = {}
        footers = {}
        for name, path in pages.items():
            chrome = PageChrome()
            chrome.feed(path.read_text(encoding="utf-8"))
            base = "https://site.test/" + name
            navs[name] = [
                (link["label"], urljoin(base, link["href"] or ""), link["current"])
                for link in chrome.nav
            ]
            footers[name] = sorted(urljoin(base, href or "") for href in chrome.footer)

        reference = navs["index.html"]
        self.assertGreaterEqual(len(reference), 5, "primary nav is incomplete")
        own_path = {
            "index.html": "/index.html",
            "play.html": "/play.html",
            "live/index.html": "/live/",
        }
        for name in pages:
            self.assertEqual(
                [(label, href) for label, href, _ in navs[name]],
                [(label, href) for label, href, _ in reference],
                f"{name} navigation differs from index.html",
            )
            current = [href for _, href, flag in navs[name] if flag == "page"]
            self.assertEqual(len(current), 1, f"{name} must mark exactly one current page")
            self.assertEqual(urlsplit(current[0]).path, own_path[name],
                             f"{name} marks the wrong navigation item as current")

        self.assertEqual(footers["index.html"], footers["play.html"])
        self.assertEqual(footers["index.html"], footers["live/index.html"])

    def test_boot_image_catalog_lists_the_eight_published_images(self):
        """The eight demos are visible as one list and still drive the select."""
        lab = (SITE / "play.html").read_text(encoding="utf-8")
        script = (SITE / "play.js").read_text(encoding="utf-8")
        demos = ["video", "basic", "math", "functions", "scoped",
                 "branches", "u32", "signed"]
        self.assertEqual(lab.count('data-demo="'), len(demos))
        for demo in demos:
            option = re.search(fr'<option value="{demo}"[^>]*>([^<]+)</option>', lab)
            self.assertIsNotNone(option)
            title = option.group(1)
            self.assertIn(f'<b>{title}</b>', lab)
            self.assertRegex(lab, fr'data-demo="{demo}"[^>]*aria-label="{re.escape(title)} 선택"')
            self.assertIn(f'aria-label="{title} ISO 내려받기"', lab)
        self.assertIn('id="catalog"', lab)
        self.assertIn("querySelectorAll('[data-demo]')", script)
        self.assertIn("selection.dispatchEvent(new Event('change'))", script)
        # Catalog rows must not become a second copy of the demo table.
        self.assertEqual(script.count("iso: '"), len(demos))

    def test_source_panel_command_and_footer_name_the_shipped_example(self):
        """The Source code tab, its command and its output label name the file they show."""
        home = (SITE / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("human-agent-human-agent", home)
        commands = re.findall(
            r"python3 scripts/htmlk_check\.py (examples/\S+) --target linux", home)
        self.assertEqual(len(commands), 1)
        example = commands[0]
        self.assertEqual(example, "examples/human-agent-hello.html")
        source_path = ROOT / example
        self.assertTrue(source_path.is_file(), example)
        panel = re.search(
            r'<div id="panel-html"[^>]*>\s*<pre[^>]*><code>(.*?)</code>', home, re.S)
        self.assertIsNotNone(panel)
        self.assertEqual(unescape(panel.group(1)),
                         source_path.read_text(encoding="utf-8").rstrip("\n"))
        tab = re.search(r'<button[^>]*id="tab-html"[^>]*>([^<]*)</button>', home)
        self.assertIsNotNone(tab)
        self.assertEqual(tab.group(1), Path(example).name)
        self.assertIn(f"{example} · Linux 출력 · 3 3 3 4294967296", home)


if __name__ == "__main__":
    unittest.main()
