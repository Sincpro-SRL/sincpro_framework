"""Check local inline links in maintained documentation without accessing the network."""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from tests.spelled_files import is_there_as_written

ROOT = Path(__file__).resolve().parents[2]
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]

FENCED_CODE = re.compile(r"^ *(`{3,}|~{3,})[^\n]*\n.*?^ *\1[ \t]*$", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"\[[^\]\n]*\]\((?:<([^>\n]+)>|([^\s)]+))(?:\s+[\"'][^\n]*?[\"'])?\)")
EXPLICIT_ANCHOR = re.compile(r"<a\s+id=[\"']([^\"']+)[\"']")
HEADING = re.compile(r"^#{1,6} +(.+?) *#* *$", re.MULTILINE)


def _markdown(path: Path) -> str:
    return FENCED_CODE.sub("", path.read_text(encoding="utf-8"))


def _anchors(markdown: str) -> set[str]:
    anchors = set(EXPLICIT_ANCHOR.findall(markdown))
    headings = set()
    for heading in HEADING.findall(markdown):
        base = re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-")
        slug = base
        ordinal = 1
        while slug in headings:
            slug = f"{base}-{ordinal}"
            ordinal += 1
        headings.add(slug)
    return anchors | headings


def test_local_documentation_links_resolve():
    problems = []
    targets = {}
    for page in PAGES:
        for bracketed, bare in LINK.findall(_markdown(page)):
            href = bracketed or bare
            url = urlsplit(href)
            if url.scheme or url.netloc:
                continue
            target = (page.parent / unquote(url.path)).resolve() if url.path else page
            if not target.is_relative_to(ROOT) or not is_there_as_written(target, ROOT):
                problems.append(f"{page.relative_to(ROOT)}: missing local target {href}")
            elif url.fragment and target.is_file() and target.suffix == ".md":
                if target not in targets:
                    targets[target] = _anchors(_markdown(target))
                if unquote(url.fragment) not in targets[target]:
                    problems.append(f"{page.relative_to(ROOT)}: missing anchor {href}")

    assert not problems, "\n".join(problems)
