"""HTML -> PDF using headless Chromium (Playwright when installed, else a Chromium binary)."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings


class PDFRenderError(RuntimeError):
    pass


def _chromium_binary():
    candidates = [settings.CHROMIUM_PATH, os.environ.get("CHROMIUM_PATH", ""), shutil.which("chromium"),
                  shutil.which("chromium-browser"), shutil.which("google-chrome"), shutil.which("chrome-headless-shell")]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return None


def _render_playwright(html):
    from playwright.sync_api import sync_playwright  # optional dependency

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            return page.pdf(prefer_css_page_size=True, print_background=True)
        finally:
            browser.close()


def _render_cli(html, binary):
    with tempfile.TemporaryDirectory(prefix="itg-pdf-") as tmp:
        src, out = Path(tmp) / "doc.html", Path(tmp) / "out.pdf"
        src.write_text(html, encoding="utf-8")
        cmd = [binary, "--no-sandbox", "--disable-gpu", f"--user-data-dir={tmp}/profile", "--no-pdf-header-footer",
               "--run-all-compositor-stages-before-draw", "--virtual-time-budget=4000", f"--print-to-pdf={out}", src.as_uri()]
        env = dict(os.environ, HOME=tmp)
        try:
            subprocess.run(cmd, check=False, capture_output=True, timeout=90, env=env)
        except subprocess.TimeoutExpired:
            raise PDFRenderError("PDF rendering timed out.")
        if not out.exists() or out.stat().st_size < 200:
            raise PDFRenderError("Chromium did not produce a PDF.")
        return out.read_bytes()


def render_pdf(html: str) -> bytes:
    try:
        import playwright  # noqa: F401
        have_playwright = True
    except ImportError:
        have_playwright = False
    if have_playwright:
        try:
            return _render_playwright(html)
        except Exception as exc:  # browsers may be missing even if the package is installed
            fallback = _chromium_binary()
            if not fallback:
                raise PDFRenderError(f"Playwright failed ({exc}). Run `playwright install chromium` or set CHROMIUM_PATH.")
    binary = _chromium_binary()
    if not binary:
        raise PDFRenderError("No PDF renderer found. Install Playwright (`playwright install chromium`) or set CHROMIUM_PATH.")
    return _render_cli(html, binary)
