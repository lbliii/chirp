"""Check the final Pages files, after staging and before uploading anything."""

import json
import sys
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from PIL import Image


class Head(HTMLParser):
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        self.tags: dict[str, str] = {}
        self.feed(path.read_text(encoding="utf-8").partition("</head>")[0])

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        if tag == "link" and fields.get("rel") == "canonical":
            key, value = "canonical", fields.get("href")
        elif tag == "meta":
            key = fields.get("property") or fields.get("name") or ""
            if not key.startswith(("og:", "twitter:")):
                return
            value = fields.get("content")
        else:
            return
        if key in self.tags or not value or not value.strip():
            raise ValueError(f"{self.path}: duplicate or empty {key}")
        self.tags[key] = value


def locations(path: Path) -> set[str]:
    """Read only location elements from the publisher's plain XML."""
    xml = path.read_text(encoding="utf-8")
    if "<!DOCTYPE" in xml:
        raise ValueError(f"Unexpected document type in {path}")
    parser = ElementTree.XMLPullParser(events=("end",))
    parser.feed(xml)
    parser.close()
    return {
        element.text or ""
        for _, element in parser.read_events()
        if element.tag == "{http://www.sitemaps.org/schemas/sitemap/0.9}loc"
    }


def verify_previews(root: Path, prefix: str) -> None:
    origin = "https://lbliii.github.io"
    base = origin + prefix
    pages = json.loads((root / "catalog.json").read_text())["pages"]
    expected = {origin + page["url"] for page in pages}
    urls = set()
    for loc in locations(root / "sitemap.xml"):
        if not loc.startswith(base + "sitemaps/"):
            raise ValueError(f"Invalid project sitemap: {loc}")
        urls.update(locations(root / loc.removeprefix(base)))
    if base not in expected or not expected <= urls:
        raise ValueError(f"Check homepage and sitemap coverage: {sorted(expected - urls)}")

    seen = set()
    for url in sorted(expected):
        if not url.startswith(base):
            raise ValueError(f"Page outside the project: {url}")
        path = root / url.removeprefix(base) / "index.html"
        tags = Head(path).tags
        required = {
            "canonical": url,
            "og:url": url,
            "og:type": "website" if url == base else "article",
            "og:site_name": None,
            "og:image:type": "image/png",
            "og:image:width": "1200",
            "og:image:height": "630",
            "twitter:card": "summary_large_image",
        }
        for field in ("title", "description", "image:alt"):
            required["og:" + field] = None
            required["twitter:" + field] = tags.get("og:" + field)
        for key, value in required.items():
            if key not in tags or (value is not None and tags[key] != value):
                raise ValueError(f"{url}: missing or incorrect {key}, expected {value or 'text'}")
        for key, fmt, height in (
            ("og:image", "PNG", 630),
            ("twitter:image", "JPEG", 600),
        ):
            src = tags.get(key, "")
            if not src.startswith(base + "og/") or src in seen:
                raise ValueError(f"{url}: expected a distinct project image for {key}, got {src}")
            seen.add(src)
            image = root / src.removeprefix(base)
            if not image.is_file() or image.stat().st_size > 5_000_000:
                raise ValueError(f"{url}: missing or oversized {key} at {src}")
            with Image.open(image) as card:
                if card.format != fmt or card.size != (1200, height):
                    raise ValueError(f"{url}: expected a 1200 x {height} {fmt} at {src}")
                card.load()


if __name__ == "__main__":
    verify_previews(Path(sys.argv[1]), sys.argv[2])
