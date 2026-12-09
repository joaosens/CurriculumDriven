"""Canonical resume parser and factual allowlist builder from assets/category/*.md."""

from __future__ import annotations

import re
from pathlib import Path

from curriculum_driven.domain.enums import ResumeFamily
from curriculum_driven.domain.models import CanonicalResumeData, ExperienceEntry, SkillGroup

FAMILY_FILE_MAP: dict[ResumeFamily, str] = {
    ResumeFamily.FULLSTACK: "FULLSTACK.md",
    ResumeFamily.PYTHON_BACKEND: "PYTHON_BACKEND.md",
    ResumeFamily.AI_ENGINEERING: "AI_ENGINEER.md",
    ResumeFamily.AUTOMATION: "AUTOMATION.md",
}

_SECTION_RE = re.compile(r"^###\s+(.+?)\s*$", re.MULTILINE)
_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")


def _strip_md(text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*|\*(.+?)\*", r"\1\2", text).strip()


def parse_canonical_markdown(family: ResumeFamily, file_path: Path) -> CanonicalResumeData:
    """Parse one canonical resume markdown file into structured data."""
    raw = file_path.read_text(encoding="utf-8")
    lines = [line.rstrip() for line in raw.splitlines()]

    name = ""
    kicker = ""
    location = ""
    email = ""
    phone = ""
    github_url = ""
    linkedin_url = ""

    header_end = len(lines)
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("---"):
            header_end = idx
            break
        if stripped.startswith("# "):
            name = stripped[2:].strip()
        elif stripped.startswith("**") and stripped.endswith("**") and not kicker:
            kicker = stripped.strip("*").strip()
        elif "@" in stripped and "·" in stripped:
            parts = [p.strip() for p in stripped.split("·")]
            if parts:
                email = parts[0]
            if len(parts) > 1:
                phone = parts[1]
        elif "github" in stripped.lower() or "linkedin" in stripped.lower():
            for label, url in _LINK_RE.findall(stripped):
                if "github" in label.lower() or "github" in url.lower():
                    github_url = url
                elif "linkedin" in label.lower() or "linkedin" in url.lower():
                    linkedin_url = url
        elif stripped and not location and kicker and not stripped.startswith("["):
            location = stripped

    body = "\n".join(lines[header_end + 1 :])
    matches = list(_SECTION_RE.finditer(body))
    sections: dict[str, str] = {}
    for i, match in enumerate(matches):
        sec_title = match.group(1).strip().upper()
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        sections[sec_title] = body[start:end].strip()

    summary = _strip_md(sections.get("PERFIL PROFISSIONAL", ""))

    # Parse skills blocks: **Category**\n item1, item2 e item3.
    skills: list[SkillGroup] = []
    skills_raw = sections.get("COMPETÊNCIAS TÉCNICAS", "")
    skill_blocks = re.split(r"\n\s*\n", skills_raw)
    for block in skill_blocks:
        block_lines = [b.strip() for b in block.splitlines() if b.strip()]
        if not block_lines:
            continue
        cat = _strip_md(block_lines[0])
        items_str = " ".join(block_lines[1:]).rstrip(".")
        items_str = re.sub(r"\s+e\s+([^,]+)$", r", \1", items_str)
        items = [_strip_md(i) for i in items_str.split(",") if i.strip()]
        if cat and items:
            skills.append(SkillGroup(category=cat, items=items))

    # Parse experiences
    experiences: list[ExperienceEntry] = []
    exp_raw = sections.get("EXPERIÊNCIA", "")
    exp_blocks = re.split(r"\n(?=\*\*)", exp_raw)
    for block in exp_blocks:
        block_lines = [b.strip() for b in block.splitlines() if b.strip()]
        if not block_lines:
            continue
        role = _strip_md(block_lines[0])
        context = _strip_md(block_lines[1]) if len(block_lines) > 1 else ""
        bullets = [
            _strip_md(b[1:].strip()) for b in block_lines[2:] if b.startswith("-") and b[1:].strip()
        ]
        if role and bullets:
            experiences.append(ExperienceEntry(role=role, context=context, bullets=bullets))

    education_lines = [
        _strip_md(line) for line in sections.get("FORMAÇÃO", "").splitlines() if line.strip()
    ]
    education = " — ".join(education_lines)

    languages = [
        _strip_md(line[1:].strip())
        for line in sections.get("IDIOMAS", "").splitlines()
        if line.strip().startswith("-")
    ]

    return CanonicalResumeData(
        family=family,
        source_path=str(file_path),
        name=name,
        kicker=kicker,
        location=location,
        email=email,
        phone=phone,
        github_url=github_url,
        linkedin_url=linkedin_url,
        summary=summary,
        skills=skills,
        experiences=experiences,
        education=education,
        languages=languages,
    )


def load_all_canonical_resumes(category_dir: Path) -> dict[ResumeFamily, CanonicalResumeData]:
    """Load and parse all four approved resume versions from assets/category/."""
    resumes: dict[ResumeFamily, CanonicalResumeData] = {}
    for family, filename in FAMILY_FILE_MAP.items():
        path = category_dir / filename
        if not path.exists():
            raise FileNotFoundError(f"Canonical resume file missing for {family}: {path}")
        resumes[family] = parse_canonical_markdown(family, path)
    return resumes


class CanonicalFactRegistry:
    """Extracts documented technologies, organizations, numbers, and tokens for factual validation."""

    def __init__(self, resumes: dict[ResumeFamily, CanonicalResumeData]) -> None:
        self.resumes = resumes
        self.allowed_skill_items_lower: set[str] = set()
        self.allowed_roles_lower: set[str] = set()
        self.allowed_contexts_lower: set[str] = set()
        self.allowed_numbers: set[str] = set()
        self.corpus_lower: str = ""

        corpus_parts: list[str] = []
        for resume in resumes.values():
            corpus_parts.append(resume.name)
            corpus_parts.append(resume.kicker)
            corpus_parts.append(resume.summary)
            corpus_parts.append(resume.education)
            corpus_parts.extend(resume.languages)
            for grp in resume.skills:
                corpus_parts.append(grp.category)
                for item in grp.items:
                    self.allowed_skill_items_lower.add(item.lower())
                    # Extract parenthesized/sub-tokens too (e.g. "Python (principal linguagem)" -> "python")
                    base = re.sub(r"\s*\([^)]*\)", "", item).strip().lower()
                    if base:
                        self.allowed_skill_items_lower.add(base)
                    corpus_parts.append(item)
            for exp in resume.experiences:
                self.allowed_roles_lower.add(exp.role.lower())
                self.allowed_contexts_lower.add(exp.context.lower())
                corpus_parts.append(exp.role)
                corpus_parts.append(exp.context)
                corpus_parts.extend(exp.bullets)

        self.corpus_lower = "\n".join(corpus_parts).lower()
        self.allowed_numbers = set(re.findall(r"\b\d+(?:[.,]\d+)?%?\b", self.corpus_lower))

    def is_skill_documented(self, skill_item: str) -> bool:
        """Check whether a skill item is explicitly documented in the canonical resumes."""
        normalized = re.sub(r"\s*\([^)]*\)", "", skill_item).strip().lower()
        if not normalized:
            return False
        if normalized in self.allowed_skill_items_lower:
            return True
        # Allow exact substring match of multi-part canonical tokens (e.g., "REST APIs", "CI/CD" NOT allowed if absent)
        if re.search(rf"(?<![a-z0-9]){re.escape(normalized)}(?![a-z0-9])", self.corpus_lower):
            return True
        return False
