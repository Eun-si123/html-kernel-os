#!/usr/bin/env python3
"""Opt-in Playwright checks against the locally assembled Pages artifact."""
from __future__ import annotations

import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import Page, expect, sync_playwright


class StaticFiles(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def navigation(page: Page) -> None:
    for route in ("./", "play.html", "live/"):
        page.goto(route)
        page.evaluate("document.fonts.ready")
        for width in (320, 390, 768, 1024, 1280, 1920):
            page.set_viewport_size({"width": width, "height": 850})
            if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
                raise AssertionError(f"Horizontal overflow on {route} at {width}px")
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


def boot_lab(page: Page) -> None:
    page.goto("play.html")
    choices = page.locator("#kernel-demo option").evaluate_all("options => options.map(o => o.value)")
    if len(choices) != 8:
        raise AssertionError("Expected eight boot images")
    for demo in choices:
        page.goto("play.html")
        page.select_option("#kernel-demo", demo)
        expect(page.locator(f'[data-demo="{demo}"]')).to_have_attribute("aria-pressed", "true")
        page.select_option("#vm-pace", "normal")
        page.click("#boot-start")
        tag = page.locator("#live-tag")
        expect(tag).to_have_text("VERIFIED / COM1", timeout=45000)
        if demo == "basic":
            recorded = page.text_content("#boot-output")
            page.click("#boot-replay")
            expect(tag).to_have_text("REPLAY / COM1")
            expect(tag).to_have_text("VERIFIED / COM1", timeout=15000)
            expect(page.locator("#boot-output")).to_have_text(recorded)
        page.click("#boot-stop")
        print(f"Boot Lab {demo} COM1 verified")


def live(page: Page, compiler: bool) -> None:
    page.goto("live/#machine")
    page.click("#start")
    expect(page.locator("#command")).to_be_enabled(timeout=45000)
    page.click('[data-command="run /apps/hello.hke"]')
    expect(page.locator("#terminal")).to_contain_text("M5_C_USER_FRAMES_RECLAIMED", timeout=15000)
    page.click("#stop")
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
    page.click("#browser-run-guest")
    expect(page.locator("#browser-run-status")).to_contain_text("31415", timeout=45000)
    expect(page.locator("#browser-run-evidence")).to_contain_text("M5_C_USER_FRAMES_RECLAIMED")
    page.click("#browser-run-stop")
    page.fill("#html-editor", source.replace("print", "prnt"))
    page.click("#browser-compile")
    page.locator(".diagnostic-jump").first.click(timeout=95000)
    expect(page.locator("#html-editor")).to_be_focused()
    expect(page.locator("#browser-run-guest")).to_be_disabled()
    print("Formatting, undo, compilation, changed guest output and diagnostics passed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("--chromium", help="Path to a system Chromium executable")
    parser.add_argument("--compiler", action="store_true", help="Also load the pinned Pyodide CDN runtime")
    args = parser.parse_args()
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
            navigation(page)
            page.set_viewport_size({"width": 1280, "height": 800})
            boot_lab(page)
            live(page, args.compiler)
            if errors:
                raise AssertionError(errors)
        finally:
            browser.close()
            http.shutdown()


if __name__ == "__main__":
    main()
