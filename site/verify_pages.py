"""Verify Furatena's Pages artifact and keep old bookmarks usable."""

import json
import os
import shutil
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

site = Path(__file__).resolve().parent
output = Path(os.environ.get("FURA_OUTPUT_ROOT", site)).resolve()
public = output / "pages"
prefix = "/chirp/"
origin = "https://lbliii.github.io" + prefix


def stage() -> None:
    """Package only browser assets and portable metadata for GitHub Pages."""
    # Keep the original export (including its build manifest) intact for inspection.
    shutil.copytree(
        output / "public",
        public,
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.py", "*.pyc", "AGENTS.md", "export.manifest.json"
        ),
    )
    image = site / "assets/images/chirp-hypermedia-weaver-hero.webp"
    (public / "assets/images").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(image, public / "assets/images" / image.name)
    root = site.parent.as_posix() + "/"
    for metadata in public.rglob("*.json"):
        text = metadata.read_text()
        if root in text:
            portable = text.replace(root, "")
            json.loads(portable)
            metadata.write_text(portable)

    # Existing cross-site hover cards request /chirp/index.json. Project only
    # the public homepage fields and preserve any future native preview.
    preview = public / "index.json"
    if not preview.exists():
        pages = json.loads((public / "meta.json").read_text())["pages"]
        home = next((page for page in pages if page["url"] == prefix), None)
        if not home or not home.get("title") or not home.get("description"):
            raise ValueError("Missing public Chirp homepage metadata for link previews")
        preview.write_text(json.dumps({"title": home["title"], "excerpt": home["description"]}))


def verify() -> None:
    catalog = json.loads((public / "catalog.json").read_text())
    if not catalog["pages"] or not (public / "search.json").stat().st_size:
        raise ValueError("Empty documentation export")
    for page in catalog["pages"]:
        url = page["url"]
        if not url.startswith(prefix):
            raise ValueError(f"Unexpected project URL {url}")
        folder = public / url.removeprefix(prefix)
        if not (folder / "index.html").is_file():
            raise ValueError(f"Missing HTML for {url}")
    for route in ("", "docs/", "docs/get-started/"):
        index = public / route / "index.html"
        canonical = f'rel="canonical" href="{origin}{route}"'
        if canonical not in index.read_text() or not (index.parent / "index.md").is_file():
            raise ValueError(f"Check canonical URL and Markdown for {index}")
    for name in ("llms.txt", "sitemap.xml"):
        if not (public / name).stat().st_size:
            raise ValueError(f"Empty {name}")


def forward(source: str, target: str) -> None:
    # Never overwrite a canonical document or silently redirect to a missing page.
    output = public / source / "index.html"
    destination = public / urlsplit(target).path / "index.html"
    if not output.resolve().is_relative_to(public) or not destination.resolve().is_relative_to(
        public
    ):
        raise ValueError("Expected paths inside the export")
    if not destination.is_file() or output.exists():
        raise ValueError(f"Invalid forwarding rule {source} -> {target}")
    output.parent.mkdir(parents=True, exist_ok=True)
    url = escape(prefix + target)
    output.write_text(
        '<!doctype html><meta charset="utf-8"><title>Documentation moved</title>'
        '<meta name="robots" content="noindex">'
        f'<link rel="canonical" href="{escape(origin + target)}">'
        f'<meta http-equiv="refresh" content="0;url={url}">'
        f'<a href="{url}">Continue to the documentation</a>\n'
    )


if __name__ == "__main__":
    stage()
    verify()
    for rule in (site / "legacy-urls.tsv").read_text().splitlines():
        forward(*rule.split("\t"))
