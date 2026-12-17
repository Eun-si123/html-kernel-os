#!/usr/bin/env python3
"""Opt-in Playwright checks against the locally assembled Pages artifact."""
from __future__ import annotations

import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
import time

from playwright.sync_api import Page, expect, sync_playwright


class StaticFiles(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def navigation(page: Page) -> None:
    for route in ("./", "play.html", "live/"):
        page.goto(route)
        page.evaluate("document.fonts.ready")
        for scheme in ("dark", "light"):
            page.emulate_media(color_scheme=scheme)
            for width in (320, 390, 768, 1024, 1280, 1920):
                page.set_viewport_size({"width": width, "height": 850})
                if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
                    raise AssertionError(f"Horizontal overflow on {route} at {width}px ({scheme})")
        expect(page.locator(".nav [aria-current=page]")).to_have_count(1)

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("./")
    page.locator(".menu").press("Enter")
    expect(page.locator(".nav a").first).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator(".menu")).to_be_focused()
    page.click(".menu")
    page.click('.nav a[href$="#code"]')
    expect(page.locator(".nav")).to_be_hidden()
    page.locator("#tab-html").press("ArrowRight")
    expect(page.locator("#panel-c")).to_be_visible()
    page.click("#copy-code")
    if "kernel_main" not in page.evaluate("navigator.clipboard.readText()"):
        raise AssertionError("Copy did not use the active tab")
    page.goto("live/#grammar-guide")
    page.fill("#grammar-search", "print")
    expect(page.locator("#grammar-list")).to_contain_text("<print>")
    print("Responsive layout, menu, tabs, clipboard and grammar passed")


def recovery(page: Page) -> None:
    """Fail one request at a time and retry in the same document."""
    def unavailable(route):
        route.fulfill(status=503, body="Unavailable")

    page.route("**/examples/framebuffer-kernel.html", unavailable, times=1)
    page.route("**/html-kernel-video.iso", unavailable, times=1)
    page.goto("play.html")
    expect(page.locator("#boot-source")).to_contain_text("503")
    page.click('[data-demo="video"]')
    expect(page.locator("#boot-source")).to_contain_text("<kernel")
    page.click("#boot-start")
    expect(page.locator("#boot-status")).to_contain_text("503")
    expect(page.locator("#boot-start")).to_be_enabled()
    expect(page.locator("#boot-replay")).to_be_disabled()
    expect(page.locator("#kernel-demo")).to_be_enabled()

    page.route("**/htmlk-language.json", unavailable, times=1)
    page.route("**/html-kernel-live.json", unavailable, times=1)
    page.goto("live/#grammar-guide")
    expect(page.locator("#grammar-status")).to_contain_text("503")
    expect(page.locator("#message")).to_contain_text("503")
    page.click("#grammar-guide summary")
    page.click("#grammar-guide summary")
    expect(page.locator("#grammar-list")).to_contain_text("<print>")
    page.fill("#html-editor", "한" * 1366)
    expect(page.locator("#editor-save")).to_be_disabled()
    expect(page.locator("#html-editor")).to_have_attribute("aria-invalid", "true")
    page.set_input_files("#local-iso", {
        "name": "small.iso", "mimeType": "application/octet-stream", "buffer": b"tiny",
    })
    page.click("#start")
    expect(page.locator("#message")).to_contain_text("64 KiB")
    expect(page.locator("#command")).to_be_disabled()
    page.click("#clear-files")
    expect(page.locator("#source")).to_contain_text("<kernel")
    expect(page.locator("#local-iso")).to_have_value("")
    expect(page.locator("#html-editor")).to_have_value("한" * 1366)
    print("Download, grammar, UTF-8 limit and file selection recovery passed")


def boot_lab(page: Page) -> None:
    page.goto("play.html")
    choices = page.locator("#kernel-demo option").evaluate_all("options => options.map(o => o.value)")
    if len(choices) != 8:
        raise AssertionError("Expected eight boot images")
    for demo in choices:
        page.select_option("#kernel-demo", demo)
        expect(page.locator(f'[data-demo="{demo}"]')).to_have_attribute("aria-pressed", "true")
        page.select_option("#vm-pace", "normal")
        page.click("#boot-start")
        tag = page.locator("#live-tag")
        expect(tag).to_have_text("출력 일치", timeout=45000)
        if not any(worker.url.endswith("/vendor/cpu-worker.js") for worker in page.workers):
            raise AssertionError(
                f"Boot Lab {demo} is not running its CPU in the Worker: "
                f"{[worker.url for worker in page.workers]}")
        if demo == "basic":
            recorded = page.text_content("#boot-output")
            page.click("#boot-replay")
            expect(tag).to_have_text("재생 중")
            expect(tag).to_have_text("출력 일치", timeout=15000)
            expect(page.locator("#boot-output")).to_have_text(recorded)
        page.click("#boot-stop")
        expect(page.locator("#kernel-demo")).to_be_enabled()
        expect(page.locator("#vm-pace")).to_be_enabled()
        print(f"Boot Lab {demo} COM1 verified")


def cpu_worker(page: Page, errors: list[str]) -> None:
    """The guest CPU runs off this thread, and a blocked worker still boots.

    The pinned host build starts `vendor/cpu-worker.js` as a dedicated Worker.
    Playwright lists that worker, which is an independent signal that the page
    is not the emulator's thread. The blocked case aborts the worker script once
    and expects the page's single in-thread retry to reach the COM1 shell.
    """
    page.goto("live/#machine")
    page.click("#start")
    expect(page.locator("#command")).to_be_enabled(timeout=45000)
    workers = [worker.url for worker in page.workers]
    if not any(url.endswith("/vendor/cpu-worker.js") for url in workers):
        raise AssertionError(f"The guest CPU is not in its Worker: {workers}")
    if "페이지 스레드에서 실행" in page.text_content("#journal-output"):
        raise AssertionError("The guest fell back to the page's thread although the worker loaded")
    page.click("#stop")
    expect(page.locator("#local-iso")).to_be_enabled()

    # One blocked request -> the page retries in its own thread and says so.
    def blocked(route):
        route.abort()

    page.route("**/vendor/cpu-worker.js", blocked)
    before = len(errors)
    page.goto("live/#machine")
    page.click("#start")
    expect(page.locator("#command")).to_be_enabled(timeout=90000)
    unexpected = [item for item in errors[before:]
                  if "worklet" not in item and "cpu-worker" not in item]
    # The prompt can only be reached if the retried machine booted: no second
    # page reload happens here, and the failed worker appears in the journal.
    blocked_workers = [worker.url for worker in page.workers
                       if worker.url.endswith("/vendor/cpu-worker.js")]
    if blocked_workers:
        raise AssertionError(f"The blocked CPU Worker still ran: {blocked_workers}")
    journal = page.text_content("#journal-output")
    if "페이지 스레드에서 실행" not in journal:
        raise AssertionError("The in-thread retry was not recorded: " + journal[:300])
    page.unroute("**/vendor/cpu-worker.js")
    page.click("#stop")
    # Chromium reports this one aborted worker script as a page error; that is
    # the injected fault, not a defect of the page. Keep every other error.
    del errors[before:len(errors)]
    errors.extend(unexpected)
    print("CPU Worker ran the guest, and a blocked worker fell back in-thread")


def live(page: Page, compiler: bool) -> None:
    page.goto("live/#machine")
    page.click("#start")
    expect(page.locator("#command")).to_be_enabled(timeout=45000)
    page.click('[data-command="cat /source.html"]')
    expect(page.locator("#romfs-match")).to_contain_text("바이트 일치")
    page.click('[data-command="run /apps/hello.hke"]')
    expect(page.locator("#terminal")).to_contain_text("M5_C_USER_FRAMES_RECLAIMED", timeout=15000)
    page.click("#journal-play")
    page.click("#journal-pause")
    page.click("#journal-step")
    page.click("#journal-follow")
    expect(page.locator("#journal-follow")).to_be_disabled()
    page.click("#stop")
    expect(page.locator("#local-iso")).to_be_enabled()
    print("M5 guest ran and reclaimed frames")
    if not compiler:
        return

    page.goto("live/#author")
    source = '<program><main><print value="31415"/><halt/></main></program>'
    page.fill("#html-editor", source)
    page.click("#browser-format")
    expect(page.locator("#browser-format-undo")).to_be_enabled(timeout=95000)
    page.click("#browser-format-undo")
    expect(page.locator("#html-editor")).to_have_value(source)
    page.click("#browser-compile")
    expect(page.locator("#browser-run-guest")).to_be_enabled(timeout=95000)
    expect(page.locator("#browser-save-hkex")).to_be_enabled()
    page.click("#browser-run-guest")
    expect(page.locator("#start")).to_be_disabled()
    expect(page.locator("#browser-run-status")).to_contain_text("31415", timeout=45000)
    expect(page.locator("#browser-run-evidence")).to_contain_text("M5_C_USER_FRAMES_RECLAIMED")
    page.click("#browser-run-stop")
    expect(page.locator("#start")).to_be_enabled()
    page.fill("#html-editor", source.replace("print", "prnt"))
    expect(page.locator("#browser-save-hkex")).to_be_disabled()
    expect(page.locator("#browser-reproduce")).to_be_disabled()
    expect(page.locator("#browser-run-evidence")).to_be_empty()
    page.click("#browser-compile")
    explanation = page.locator(".diagnostic-explain").first
    explanation.locator("summary").click(timeout=95000)
    expect(explanation.locator(".diagnostic-explain-fix")).to_be_visible()
    expect(page.locator(".diagnostic-frame").first).to_contain_text("HK101_TAG")
    expect(page.locator("#browser-compiler-output")).to_be_hidden()
    page.locator(".diagnostic-jump").first.click()
    expect(page.locator("#html-editor")).to_be_focused()
    expect(page.locator("#browser-run-guest")).to_be_disabled()
    print("Formatting, undo, compilation, changed guest output and diagnostics passed")


def measure(page: Page, runs: int, throttle: int) -> None:
    """Report main-thread blocking while the guest boots. Not a pass/fail gate.

    Timing depends on the host machine, so this prints numbers instead of
    asserting them: how long the COM1 prompt takes, how much of that time the
    page's own thread was blocked by long tasks (PerformanceObserver
    'longtask'), and how late a 16 ms timer ran. The CPU throttle (Chromium
    CDP) stands in for a slower device; 4x is used in the docs.
    """
    page.add_init_script("""
      window.__probe = {longTasks: [], timers: [], bootAt: 0};
      new PerformanceObserver(list => {
        for (const entry of list.getEntries()) {
          window.__probe.longTasks.push({start: entry.startTime, duration: entry.duration});
        }
      }).observe({entryTypes: ['longtask']});
      let due = performance.now();
      setInterval(() => {
        const now = performance.now();
        window.__probe.timers.push(now - due);
        due = now + 16;
      }, 16);
    """)
    if throttle > 1:
        session = page.context.new_cdp_session(page)
        session.send("Emulation.setCPUThrottlingRate", {"rate": throttle})
    reports = []
    for run in range(1, runs + 1):
        # A unique query forces a new document, so the init script above runs.
        page.goto(f"live/?measure={run}#machine")
        expect(page.locator("#source-hash")).to_contain_text("SHA-256", timeout=60000)
        page.evaluate("() => { window.__probe.bootAt = performance.now(); window.__probe.timers.length = 0; }")
        started = time.monotonic()
        page.click("#start")
        expect(page.locator("#command")).to_be_enabled(timeout=120000)
        boot_ms = int((time.monotonic() - started) * 1000)
        sample = page.evaluate("""() => {
          const probe = window.__probe;
          const boot = probe.longTasks.filter(t => t.start >= probe.bootAt);
          const late = probe.timers.slice().sort((a, b) => a - b);
          const pick = (items, q) => items.length
            ? Math.round(items[Math.min(items.length - 1, Math.floor(items.length * q))]) : 0;
          return {
            longTasks: boot.length,
            longTaskTotalMs: Math.round(boot.reduce((sum, t) => sum + t.duration, 0)),
            longTaskMaxMs: boot.length ? Math.round(Math.max(...boot.map(t => t.duration))) : 0,
            timerLateP95Ms: pick(late, 0.95),
            timerSamples: late.length,
            workers: 0
          };
        }""")
        sample["workers"] = [worker.url.rsplit("/", 1)[-1] for worker in page.workers]
        sample["bootMs"] = boot_ms
        sample["run"] = run
        reports.append(sample)
        page.click("#stop")
        expect(page.locator("#local-iso")).to_be_enabled()
    print(json.dumps({"throttle": throttle, "runs": reports}, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("--chromium", help="Path to a system Chromium executable")
    parser.add_argument("--compiler", action="store_true", help="Also load the pinned Pyodide CDN runtime")
    parser.add_argument("--measure", type=int, metavar="RUNS",
                        help="Also report main-thread blocking while the guest boots (no pass/fail)")
    parser.add_argument("--throttle", type=int, default=4,
                        help="Chromium CPU throttling for --measure (default 4)")
    parser.add_argument("--measure-only", action="store_true",
                        help="Run only --measure, for A/B runs against another build")
    args = parser.parse_args()
    if args.measure_only and not args.measure:
        parser.error("--measure-only needs --measure RUNS")
    if args.measure is not None and args.measure < 1:
        parser.error("--measure needs a positive RUNS count")
    if args.throttle < 1:
        parser.error("--throttle needs a positive rate")
    if not (args.artifact / "html-kernel-live.iso").is_file():
        parser.error("Assemble the Pages bundle including the demo ISOs first")
    handler = partial(StaticFiles, directory=str(args.artifact))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as http, sync_playwright() as pw:
        Thread(target=http.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            page = browser.new_page(
                base_url=f"http://127.0.0.1:{http.server_port}/",
                reduced_motion="reduce", permissions=["clipboard-read", "clipboard-write"],
            )
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            if not args.measure_only:
                navigation(page)
                page.emulate_media(color_scheme="dark")
                recovery(page)
                page.emulate_media(color_scheme="light")
                page.set_viewport_size({"width": 1280, "height": 800})
                boot_lab(page)
                cpu_worker(page, errors)
                live(page, args.compiler)
            if args.measure:
                measure(page, args.measure, args.throttle)
            if errors:
                raise AssertionError(errors)
        finally:
            browser.close()
            http.shutdown()


if __name__ == "__main__":
    main()
