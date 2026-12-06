"""A single-document Chirp CSV inspector for the desktop host."""

import asyncio
import csv
import io
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Lock
from uuid import uuid4

from chirp import App, AppConfig, Page, Request, Response
from chirp.middleware.security_headers import SecurityHeadersConfig, SecurityHeadersMiddleware
from chirp.middleware.static import StaticFiles

ROOT = Path(__file__).resolve().parent
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5_000
MAX_FIELDS = 48
MAX_CELL = 4_096
PAGE_SIZE = 25


@dataclass(frozen=True, slots=True)
class Row:
    number: int
    cells: tuple[str, ...]
    issue: str


@dataclass(frozen=True, slots=True)
class Sheet:
    name: str
    version: str
    header: tuple[str, ...]
    rows: tuple[Row, ...]

    def encode(self) -> bytes:
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(self.header)
        writer.writerows(row.cells for row in self.rows)
        return output.getvalue().encode("utf-8")


def _row(number: int, cells: tuple[str, ...], width: int) -> Row:
    if len(cells) != width:
        issue = f"Expected {width} fields, found {len(cells)}"
    else:
        missing = sum(not cell.strip() for cell in cells)
        issue = f"{missing} blank field" + ("s" if missing != 1 else "") if missing else ""
    return Row(number, cells, issue)


def _parse(name: str, data: bytes) -> Sheet:
    if len(data) > MAX_BYTES:
        raise ValueError("Choose a CSV smaller than 2 MiB.")
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Save this file as UTF-8 CSV and try again.") from exc
    if "\x00" in content:
        raise ValueError("The file contains null bytes. Save it as UTF-8 CSV.")
    reader = csv.reader(io.StringIO(content, newline=""), strict=True)
    header = ()
    rows = []
    try:
        for number, fields in enumerate(reader, start=1):
            if number > MAX_ROWS + 1:
                raise ValueError("Choose a file with at most 5,000 data rows.")
            if len(fields) > MAX_FIELDS or any(len(field) > MAX_CELL for field in fields):
                raise ValueError(
                    f"Record {number} exceeds 48 fields or 4,096 characters per field."
                )
            if number == 1:
                header = tuple(fields)
                if not header or any(not label.strip() for label in header):
                    raise ValueError("Give every column a name in the first record.")
            else:
                rows.append(_row(number, tuple(fields), len(header)))
    except csv.Error as exc:
        raise ValueError(f"CSV syntax error near line {reader.line_num}. Check quoting.") from exc
    if not header:
        raise ValueError("Choose a CSV with a header row.")
    sheet = Sheet(name, uuid4().hex, header, tuple(rows))
    if len(sheet.encode()) > MAX_BYTES:
        raise ValueError("The exported CSV would exceed 2 MiB. Split the file and try again.")
    return sheet


def _textarea_value(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _integer(value: str, default: int) -> int:
    return int(value) if value.isascii() and value.isdecimal() and len(value) < 8 else default


def _htmx_directory() -> Path:
    """Find the pinned htmx 4.0.2 files for this window.

    A packaged app carries them next to this file (``package:vendor/htmx-4.0.2``).
    A checkout uses the desktop package, then the example pin, in that order.
    """
    candidates = [ROOT / "vendor" / "htmx-4.0.2"]
    try:
        from chirp_desktop.assets import vendor_directory
    except ImportError:
        pass
    else:
        candidates.append(vendor_directory())
    candidates.append(
        ROOT.parents[1] / "examples" / "standalone" / "devtools_htmx4" / "browser_assets" / "4.0.2"
    )
    for directory in candidates:
        if (directory / "dist" / "htmx.min.js").is_file():
            return directory
    raise FileNotFoundError(
        "CSV Inspector could not find the pinned htmx 4.0.2 scripts. "
        "Build with chirp-desktop so package:vendor/htmx-4.0.2 is bundled."
    )


def create_app(save_csv: Callable[[bytes], bool] | None = None) -> App:
    """Create one window's inspector. The host controls access to its local server."""
    app = App(
        config=AppConfig(
            template_dir=ROOT / "templates",
            static_dir=ROOT / "static",
            safe_target=False,
            sse_lifecycle=False,
            max_request_body_size=MAX_BYTES + 64 * 1024,
        )
    )
    vendor = _htmx_directory()
    app.add_middleware(
        SecurityHeadersMiddleware(
            SecurityHeadersConfig(
                content_security_policy=(
                    "default-src 'self'; script-src 'self'; style-src 'self'; "
                    "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
                ),
                referrer_policy="same-origin",
            )
        )
    )
    app.add_middleware(StaticFiles(directory=vendor, prefix="/vendor/htmx-4.0.2"))
    sheet: Sheet | None = None
    lock = Lock()

    def view(request: Request, *, error: str = "", notice: str = "") -> Page:
        with lock:
            current = sheet
        records = current.rows if current else ()
        issues = tuple(row for row in records if row.issue)
        only_issues = request.query.get("filter") == "issues"
        filtered = issues if only_issues else records
        pages = max(1, (len(filtered) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = max(1, min(pages, _integer(request.query.get("page", ""), 1)))
        start = (page - 1) * PAGE_SIZE
        selected = _integer(request.query.get("edit", ""), 0)
        fields = []
        if current and 2 <= selected <= len(records) + 1:
            cells = records[selected - 2].cells
            for i in range(max(len(current.header), len(cells))):
                label = current.header[i] if i < len(current.header) else f"Extra field {i + 1}"
                fields.append((label, cells[i] if i < len(cells) else ""))
        return Page(
            "index.html",
            "workspace",
            sheet=current,
            issue_count=len(issues),
            only_issues=only_issues,
            filter_name="issues" if only_issues else "all",
            rows=filtered[start : start + PAGE_SIZE],
            page_number=page,
            pages=pages,
            selected=selected,
            fields=fields,
            error=error,
            notice=notice,
            native_save=save_csv is not None,
        )

    @app.route("/")
    def index(request: Request):
        return view(request)

    def open_file(request: Request, filename: str, content: bytes):
        nonlocal sheet
        try:
            loaded = _parse(filename, content)
        except ValueError as exc:
            return view(request, error=str(exc)), 422
        with lock:
            sheet = loaded
        return view(request)

    @app.route("/import", methods=["POST"])
    async def import_csv(request: Request):
        form = await request.form()
        upload = form.files.get("csv")
        if upload is None or not upload.filename:
            return view(request, error="Choose a CSV file to inspect."), 422
        filename = upload.filename.replace("\\", "/").rsplit("/", 1)[-1]
        return open_file(request, filename, await upload.read())

    @app.route("/sample", methods=["POST"])
    def open_sample(request: Request):
        return open_file(request, "sample.csv", (ROOT / "sample.csv").read_bytes())

    @app.route("/rows/{number}", methods=["POST"])
    async def edit_row(request: Request, number: int):
        nonlocal sheet
        form = await request.form()
        with lock:
            current = sheet
        if not current or current.version != form.get("version"):
            return view(request, error="The document changed. Reopen the row and try again."), 409
        if not 2 <= number <= len(current.rows) + 1:
            return view(request, error="That row is outside the document."), 404
        cells = list(form.get_list("cell"))
        width = len(current.header)
        if len(cells) != max(width, len(current.rows[number - 2].cells)):
            return view(
                request, error="The edit did not include every field. Reopen this row."
            ), 422
        # Browser textareas normalize line endings. Keep an untouched cell's
        # original spelling when the user edits another field in the same row.
        for i, original in enumerate(current.rows[number - 2].cells):
            if _textarea_value(cells[i]) == _textarea_value(original):
                cells[i] = original
        if any(len(cell) > MAX_CELL or "\x00" in cell for cell in cells):
            return view(
                request, error="Each field allows up to 4,096 characters and no nulls."
            ), 422
        while len(cells) > width and not cells[-1]:
            cells.pop()
        index = number - 2
        edited = replace(
            current,
            version=uuid4().hex,
            rows=(
                *current.rows[:index],
                _row(number, tuple(cells), width),
                *current.rows[index + 1 :],
            ),
        )
        if len(edited.encode()) > MAX_BYTES:
            return view(request, error="This edit would grow the exported CSV beyond 2 MiB."), 422
        with lock:
            stale = sheet is not current
            if not stale:
                sheet = edited
        if stale:
            return view(request, error="The document changed. Reopen the row and try again."), 409
        return view(request, notice=f"Saved row {number}.")

    @app.route("/export", methods=["POST"])
    async def export_csv(request: Request):
        form = await request.form()
        with lock:
            current = sheet
        if not current or current.version != form.get("version"):
            return view(request, error="The document changed. Review it before exporting."), 409
        if any(row.issue for row in current.rows):
            return view(request, error="Resolve the flagged rows before exporting."), 422
        data = current.encode()
        if save_csv is None:
            return Response(data, content_type="text/csv; charset=utf-8").with_header(
                "Content-Disposition", 'attachment; filename="inspected.csv"'
            )
        try:
            saved = await asyncio.to_thread(save_csv, data)
        except OSError as exc:
            return view(request, error=f"Could not write the CSV. {exc}"), 422
        return view(request, notice="Export saved." if saved else "Export canceled.")

    return app
