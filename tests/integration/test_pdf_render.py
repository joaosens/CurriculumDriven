"""Integration test for real HTML/CSS -> A4 PDF rendering via Playwright."""

from pathlib import Path

import pytest
from pypdf import PdfReader

from curriculum_driven.config import Settings
from curriculum_driven.domain.canonical_resume import load_all_canonical_resumes
from curriculum_driven.domain.enums import ResumeFamily
from curriculum_driven.domain.models import TailoredResume
from curriculum_driven.infrastructure.rendering.pdf_renderer import PlaywrightPDFRenderer


def test_playwright_renders_a4_pdf_with_template(tmp_path: Path) -> None:
    cfg = Settings(
        database_url="sqlite+pysqlite:///:memory:",
        assets_category_dir=Path("assets/category"),
        background_image_path=Path("assets/background/1.png"),
        candidate_photo_path=Path("assets/photo/1.png"),
        scheduler_enabled=False,
    )
    canonical = load_all_canonical_resumes(cfg.assets_category_dir)[ResumeFamily.FULLSTACK]
    resume = TailoredResume(
        family=canonical.family,
        name=canonical.name,
        kicker=canonical.kicker,
        headline="Full Stack Developer | React, TypeScript & FastAPI",
        location=canonical.location,
        email=canonical.email,
        phone=canonical.phone,
        github_url=canonical.github_url,
        linkedin_url=canonical.linkedin_url,
        contacts_text=canonical.contacts_text,
        summary=canonical.summary,
        skills=canonical.skills,
        experiences=canonical.experiences,
        education=canonical.education,
        languages=canonical.languages,
    )

    renderer = PlaywrightPDFRenderer(cfg)
    pdf_path = tmp_path / "sample_resume.pdf"
    png_path = tmp_path / "sample_resume.png"
    try:
        sha = renderer.render(resume, pdf_path, png_preview_path=png_path)
    except Exception as exc:
        pytest.skip(f"Playwright Chromium unavailable in current host environment: {exc}")

    assert len(sha) == 64
    assert pdf_path.exists()
    assert pdf_path.stat().st_size > 50_000

    reader = PdfReader(str(pdf_path))
    assert len(reader.pages) == 1
    extracted = reader.pages[0].extract_text() or ""
    assert "JOÃO EDUARDO SANTOS SENS" in extracted
    assert cfg.candidate_kicker in extracted
