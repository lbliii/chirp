"""Verify Furatena's Pages artifact and keep old bookmarks usable."""

import json
import os
import re
import shutil
from html import escape
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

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
    # Ship exactly the files a reader can copy from the tutorial.
    tutorial = (site / "content/docs/get-started/search.md").read_text()
    with ZipFile(public / "fruit-search.zip", "w") as archive:
        for language, name in (("python", "app.py"), ("html", "templates/search.html")):
            (source,) = re.findall(rf"^```{language}\n(.+?)^```$", tutorial, re.M | re.S)
            archive.writestr(name, source)

    # Retain existing inbound links to the former cover.
    image = site / "assets/images/chirp-hypermedia-weaver-hero.webp"
    (public / "assets/images").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(image, public / "assets/images" / image.name)
    # Furatena copies font binaries. Include the redistribution notices beside them.
    fonts = site / "presentation/gossip/fonts"
    staged_fonts = public / "docs-presentation/gossip/fonts"
    staged_fonts.mkdir(parents=True, exist_ok=True)
    for family in ("anton", "bodoni-moda"):
        notice = fonts / f"{family}-LICENSE.txt"
        shutil.copyfile(notice, staged_fonts / notice.name)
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
    # Project-level templates take precedence over the pack. Catch accidental
    # shadowing and assets that would only work at the domain root.
    home = (public / "index.html").read_text()
    guide = (public / "docs/get-started/index.html").read_text()
    assets = "docs-presentation/gossip/"
    for file in (
        "styles/product.css",
        "scripts/navigation.js",
        "scripts/scoop.js",
        "branding/columnist.webp",
    ):
        if prefix + assets + file not in home or not (public / assets / file).is_file():
            raise ValueError(f"Check the gossip homepage asset {file} under {prefix}")
    if prefix + assets + "styles/product.css" not in guide or "data-reader-bar" not in guide:
        raise ValueError("Restore the gossip header and stylesheet on the Docs reader")
    if assets + "scripts/scoop.js" in guide:
        raise ValueError("Load the gossip demo only on the homepage")

    for hook in ("data-reader-guide", "data-reader-tools", "data-reader-article"):
        if hook not in guide:
            raise ValueError(f"Restore {hook} from the Docs layout on Get Started")
    if 'data-fura-theme-use="vanilla"' not in guide or "skin/stories.css" in guide:
        raise ValueError("Use the Vanilla palette and the site presentation pack")

    # Site sections belong in the dropdowns, separate from the reading path.
    sidebar = guide.split('id="docs-sidebar"', 1)[-1].split("</aside>", 1)[0]
    if f'href="{prefix}docs/get-started/' not in sidebar or 'id="docs-sidebar"' not in guide:
        raise ValueError("Restore the Get Started sidebar")
    for section in ("product", "use-cases"):
        if f'href="{prefix}{section}/' in sidebar:
            raise ValueError(f"Remove {section} from the docs sidebar in site/docs.yaml")

    # Visitors must be able to reach the same stories from the cover and reader.
    entries = json.loads((public / "search.json").read_text())["entries"]
    indexed = {entry["url"] for entry in entries}
    for route in (
        "product/",
        "product/forms/",
        "product/live-updates/",
        "product/pages/",
        "use-cases/",
        "use-cases/board/",
        "use-cases/catalog/",
        "use-cases/dashboard/",
    ):
        href = f'href="{prefix}{route}"'
        if href not in home or href not in guide:
            raise ValueError(f"Restore {route} in the site navigation")
        page = public / route
        html = (page / "index.html").read_text()
        if 'class="story-head"' not in html or assets + "scripts/navigation.js" not in html:
            raise ValueError(f"Check the product template and menu for {route}")
        if origin + route not in indexed or not (page / "index.md").is_file():
            raise ValueError(f"Restore search and Markdown for {route}")

    for route in ("docs/get-started/search/", "docs/build-apps/streaming-updates/burrow/"):
        if origin + route not in indexed:
            raise ValueError(f"Missing guide from site search: {route}")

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
