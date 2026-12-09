"""HTML/CSS to A4 PDF renderer using Jinja2 and headless Chromium (Playwright)."""

from __future__ import annotations

import base64
import hashlib
import mimetypes
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright

from curriculum_driven.config import Settings
from curriculum_driven.domain.models import TailoredResume
from curriculum_driven.infrastructure.logging import get_logger

logger = get_logger(__name__)

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def _file_to_data_uri(path: Path) -> str | None:
    if not path.exists() or not path.is_file():
        return None
    mime, _ = mimetypes.guess_type(str(path))
    mime = mime or "image/png"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


class PlaywrightPDFRenderer:
    """Renders a TailoredResume onto the approved background template as an A4 PDF."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._env = Environment(
            loader=FileSystemLoader(str(_TEMPLATES_DIR)),
            autoescape=select_autoescape(["html", "xml"]),
        )
        self._template = self._env.get_template("resume.html.j2")

    def render_html(self, resume: TailoredResume) -> str:
        """Render the HTML document with embedded background and candidate photo."""
        bg_uri = _file_to_data_uri(self._settings.background_image_path)
        if not bg_uri:
            raise FileNotFoundError(
                f"Background template image not found: {self._settings.background_image_path}"
            )
        photo_uri = _file_to_data_uri(self._settings.candidate_photo_path)
        if not photo_uri:
            logger.warning(
                "candidate_photo_missing_using_placeholder",
                path=str(self._settings.candidate_photo_path),
            )

        return self._template.render(
            resume=resume,
            bg_data_uri=bg_uri,
            photo_data_uri=photo_uri,
        )

    def render(self, resume: TailoredResume, output_path: Path, png_preview_path: Path | None = None) -> str:
        """Render the HTML to PDF at output_path and return the PDF SHA-256 hex digest."""
        html = self.render_html(resume)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 794, "height": 1123})
                page.set_content(html, wait_until="load", timeout=self._settings.pdf_render_timeout_ms)
                page.emulate_media(media="print")
                page.pdf(
                    path=str(output_path),
                    format=self._settings.pdf_page_format,
                    print_background=True,
                    prefer_css_page_size=True,
                    margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
                )
                if png_preview_path is not None:
                    png_preview_path.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(png_preview_path), full_page=True)
            finally:
                browser.close()

        pdf_bytes = output_path.read_bytes()
        sha256 = hashlib.sha256(pdf_bytes).hexdigest()
        logger.info("pdf_rendered", path=str(output_path), sha256=sha256, bytes=len(pdf_bytes))
        return sha256
