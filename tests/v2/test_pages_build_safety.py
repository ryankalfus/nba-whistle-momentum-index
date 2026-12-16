"""The GitHub Pages build renders every released page intact.

GitHub Pages serves the public site from main's root with a legacy Jekyll build (the ``github-pages`` gem:
Jekyll 3, kramdown, ``jekyll-optional-front-matter`` and ``jekyll-readme-index``). Every Markdown file becomes a page,
and Jekyll runs Liquid over it, even inside code spans and fences: ``{{ name }}`` renders as an empty string, and a
malformed ``{% ... %}`` tag fails the whole site build. A file of any other type that starts with a ``---`` line is
treated as having front matter and is rendered with Liquid too; every other file is copied as-is.

The foul-predictor results and paper are released on the site (docs/DECISIONS.md, 2026-12-14 UTC, "Release on the
project site"; the explorer follows with PR #34), so no ``_config.yml`` excludes anything. This test asserts that no Jekyll config file exists:
adding one changes what the site builds and must update this test in the same change.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MARKDOWN = {".md", ".markdown", ".mkdown", ".mkdn", ".mkd"}  # Jekyll's default markdown_ext
JEKYLL_DEFAULT_EXCLUDES = ("Gemfile", "Gemfile.lock", "node_modules/", "vendor/bundle/", "vendor/cache/",
                           "vendor/gems/", "vendor/ruby/")
YAML_HEADER = re.compile(rb"---\s*\r?\n")  # Jekyll's front-matter test on a file's first line
LIQUID = ("{{", "{%")
RELEASED = ("docs/paper/FOUL_PAPER.md", "research/foul_predictors_2026_12_11/stage5/RESULTS.md",
            "research/foul_predictors_2026_12_11/stage6/README.md")


def _built() -> list[str]:
    """Tracked files the Pages build reads: Jekyll skips paths with a part starting with ``_ . # ~`` or ending in
    ``~``, symlinks (safe mode) and its default excludes."""
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True).stdout
    files = []
    for rel in filter(None, out.decode("utf-8").split("\0")):
        if any(part.startswith(("_", ".", "#", "~")) or part.endswith("~") for part in Path(rel).parts):
            continue
        if rel in JEKYLL_DEFAULT_EXCLUDES or rel.startswith(JEKYLL_DEFAULT_EXCLUDES):
            continue
        path = ROOT / rel
        if path.is_file() and not path.is_symlink():
            files.append(rel)
    assert files, "git ls-files listed no file"
    return files


def _first_line(rel: str) -> bytes:
    with open(ROOT / rel, "rb") as handle:
        return handle.readline()


def _liquid_rendered() -> list[str]:
    return [rel for rel in _built() if Path(rel).suffix.lower() in MARKDOWN or YAML_HEADER.match(_first_line(rel))]


def test_no_nojekyll_and_no_jekyll_config():
    # .nojekyll turns Jekyll off, and the Markdown pages would then be served as raw text.
    assert not (ROOT / ".nojekyll").exists()
    for name in ("_config.yml", "_config.yaml", "_config.toml"):
        assert not (ROOT / name).exists(), f"{name} changes the Pages build: update this test with it"


def test_liquid_rendered_files_hold_no_liquid_delimiters():
    rendered = _liquid_rendered()
    assert set(RELEASED) <= set(rendered)
    found = []
    for rel in rendered:
        for number, line in enumerate((ROOT / rel).read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if any(mark in line for mark in LIQUID):
                found.append(f"{rel}:{number}")
    assert found == [], "Liquid delimiters in pages Jekyll renders: " + ", ".join(found)


def test_markdown_front_matter_is_closed_and_flat():
    for rel in _built():
        if Path(rel).suffix.lower() not in MARKDOWN or not YAML_HEADER.match(_first_line(rel)):
            continue
        lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()[1:]
        close = next((i for i, line in enumerate(lines) if re.fullmatch(r"(---|\.\.\.)\s*", line)), None)
        assert close is not None, f"{rel}: a first line '---' opens front matter that never closes"
        for line in lines[:close]:
            assert not line.strip() or line.lstrip().startswith("#") or re.match(r"[A-Za-z_][\w-]*:(\s|$)", line), (
                f"{rel}: front matter line {line!r} is not a flat 'key: value'")
    for rel in RELEASED:
        assert not YAML_HEADER.match(_first_line(rel)), rel


def test_static_templates_have_no_front_matter():
    # The results-page template holds double-brace placeholders; without front matter Jekyll copies it unchanged.
    template = "research/foul_predictors_2026_12_11/stage6/artifact/template.html"
    assert template in _built() and "{{" in (ROOT / template).read_text(encoding="utf-8")
    assert not YAML_HEADER.match(_first_line(template))
