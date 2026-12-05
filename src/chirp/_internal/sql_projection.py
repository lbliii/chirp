"""Shared SQL projection analysis for data shapes, contract checks, and code generation."""

import re

# Extract the SELECT column list from a single-table-ish query. Group 1 is the
# raw projection between SELECT and FROM. We only trust this when the projection
# is a simple comma-separated identifier list (handled in parse_select_columns).
_SELECT_RE = re.compile(r"\bSELECT\b\s+(.*?)\s+\bFROM\b", re.IGNORECASE | re.DOTALL)

# A trailing ``AS alias`` projection element. We map the *output* name (what
# map_row sees) -- the alias when present, else the column.
_ALIAS_RE = re.compile(r"\bAS\s+(\w+)\s*$", re.IGNORECASE)


def strip_sql_comments(sql: str) -> str:
    """Return ``sql`` with SQL comments replaced by a single space, string-aware.

    ``parse_select_columns`` is the single-source-of-truth SELECT parser (also
    consumed by codegen and the data contract, and -- via ``shapes._scope_injectable``
    -- the tenant-scope injectability gate). A comment in the PROJECTION list
    (``SELECT id /* note */, name FROM t`` or ``SELECT id -- c\\nFROM t``) is NOT
    opaque SQL, but a naive regex parse choked on it and returned ``None`` --
    surfacing a misleading "CTE / UNION / SELECT * / derived-table" rejection for
    what is really just a comment. We strip comments first so a commented column
    list still parses.

    Comment forms (mirroring the SQL standard): line comments ``-- ... EOL`` and
    block comments ``/* ... */`` (non-nesting). Each is replaced by a single
    space (never deleted) so adjacent tokens cannot merge (``a/**/b`` must not
    become ``ab``). The scan is **string-literal aware**: a ``--`` / ``/*`` inside
    a ``'...'`` or ``"..."`` literal (honoring doubled-quote ``''`` / ``""``
    escapes) is NOT a comment and is preserved verbatim, so a quoted identifier or
    string body is never corrupted. A line comment's terminating newline is
    preserved (kept outside the replacement) so line structure is unchanged.
    """
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        # String literal: copy its body verbatim, honoring doubled-quote escapes.
        if ch == "'" or ch == '"':
            quote = ch
            out.append(ch)
            j = i + 1
            while j < n:
                out.append(sql[j])
                if sql[j] == quote:
                    if j + 1 < n and sql[j + 1] == quote:
                        out.append(sql[j + 1])  # doubled-quote escape, stay inside
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            i = j
            continue
        # Line comment: ``-- ... EOL`` -> single space (newline preserved).
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            j = i + 2
            while j < n and sql[j] != "\n":
                j += 1
            out.append(" ")
            i = j
            continue
        # Block comment: ``/* ... */`` (non-nesting) -> single space.
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            j = i + 2
            while j < n and not (sql[j] == "*" and j + 1 < n and sql[j + 1] == "/"):
                j += 1
            out.append(" ")
            # Skip the closing ``*/`` when present; an unterminated block comment
            # runs to end-of-string.
            i = j + 2 if j < n else n
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_top_level(projection: str) -> list[str]:
    """Split a projection on top-level commas (ignoring commas inside parens)."""
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in projection:
        if char == "(":
            depth += 1
            current.append(char)
        elif char == ")":
            depth -= 1
            current.append(char)
        elif char == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    if current:
        parts.append("".join(current))
    return parts


def parse_select_columns(sql: str) -> tuple[str, ...] | None:
    """Return the output column names of a simple ``SELECT a, b`` query.

    Returns ``None`` (skip -- not statically analyzable) when the projection is
    ``SELECT *``, contains an expression / function call / subquery / DISTINCT,
    or the SQL has no analyzable ``SELECT ... FROM`` shape. Returns the resolved
    output names (alias-aware) otherwise.
    """
    # Strip SQL comments first (string-literal aware) so a comment in the
    # projection list does not make an otherwise-simple SELECT opaque and surface
    # a misleading "CTE / UNION / SELECT * / derived-table" rejection. All
    # downstream keyword/projection analysis then reasons over comment-free SQL.
    sql = strip_sql_comments(sql)
    # CTEs put the first SELECT/FROM inside the CTE body, and compound queries
    # (UNION/INTERSECT/EXCEPT) have several projections; the single first-match
    # regex below cannot pick the right one, so skip rather than analyze the
    # wrong arm (a silent false-negative becomes an explicit, documented skip).
    if re.match(r"\s*WITH\b", sql, re.IGNORECASE):
        return None
    if re.search(r"\b(?:UNION|INTERSECT|EXCEPT)\b", sql, re.IGNORECASE):
        return None

    match = _SELECT_RE.search(sql)
    if match is None:
        return None
    projection = match.group(1).strip()
    if not projection or projection == "*":
        return None
    # Bail on DISTINCT / aggregate-heavy projections we can't reason about.
    if projection.upper().startswith("DISTINCT"):
        return None

    columns: list[str] = []
    for raw in _split_top_level(projection):
        part = raw.strip()
        if not part:
            return None
        # Star projection anywhere (``*`` or ``users.*``) -> not analyzable.
        if part == "*" or part.endswith(".*"):
            return None
        alias_match = _ALIAS_RE.search(part)
        if alias_match is not None:
            columns.append(alias_match.group(1))
            continue
        # Any expression character means this isn't a bare column reference:
        # ``(``, ``)``, arithmetic, function calls, string literals, etc.
        if not re.fullmatch(r'[\w."`]+', part):
            return None
        # Strip a table qualifier (``users.id`` -> ``id``) and quoting.
        name = part.split(".")[-1].strip('"').strip("`")
        if not name.isidentifier():
            return None
        columns.append(name)
    return tuple(columns) if columns else None
