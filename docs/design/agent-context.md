# Agent context for an app

Status: design for [chirp#1111](https://github.com/lbliii/chirp/issues/1111).
Not implemented. It depends on Kida's dialect manifest
([kida#395](https://github.com/lbliii/kida/issues/395)) and on the catalog
row that [kida#394](https://github.com/lbliii/kida/issues/394) already
shipped in kida#396.

Parent contract: [chirp#878](https://github.com/lbliii/chirp/issues/878)
and its implementation [chirp#880](https://github.com/lbliii/chirp/issues/880).
This document adds three blocks to that profile. It does not define a
second inspection command family.

## Catalog shape to copy

`kida components --json` rows now include `import` and `call`. The field
names are fixed by `ComponentRow` in `src/kida/_cli/components.py` and by
`docs/design/component-catalog-snippets.md` in the Kida repo.

| Field | Meaning |
| --- | --- |
| `import` | `{% from "<template>" import <name> %}` |
| `call` | `{{ name(...) }}`, or a `{% call %}...{% end %}` skeleton when there is a slot |

`<template>` is the loader name. For one directory it is relative to that
root. For `--root NAMESPACE=PATH` it includes the namespace. Chirp must
not invent a third snippet field. When Chirp lists a component it copies
`import` and `call` through, and adds the root that produced the row.

`owner` and `source_path` already exist on the inspection record
(`_record_to_row`). `source_path` is absolute today. The agent document
must not emit it. Emit `root` as a path relative to the app, and keep
`template` as the loader name.

## Version block that can ship before the digest

Kida now has `kida --version --json` (`kida.version/1`): `kida`, `python`,
`free_threaded`, `dialect_id`. `dialect_id` is `kida-1` until a syntax
change. The content digest is not in that document yet. Kida's design
`docs/design/dialect-manifest.md` adds `dialect_digest` in the same change
as `kida syntax --json`.

Until that ships, Chirp's versions block includes `dialect_id` and sets
`dialect_digest` to `null`. Do not hash anything locally and call it the
digest. Sunwell's plan to cache by digest should treat `null` as "do not
cache".

`chirp --version` in `src/chirp/cli/_version.py` is one human line:
`chirp X (kida Y, bengal-pounce Z, Python 3.14.x)`. It uses
`importlib.metadata` and falls back to `__version__`. Frozen bundles often
have no metadata ([kida#392](https://github.com/lbliii/kida/issues/392),
and Pounce's `__version__` falls back to `0.0.0-dev`). The JSON version
must use the same fallback as the human line, and once Kida embeds a
version constant, prefer that over metadata. Do not report a successful
`0.0.0-dev` without saying metadata was missing.

## Document

One inspection result, schema `chirp.agent-context/1`, produced by the
#878 profile (a section, not a new command, if #880 has already claimed
`chirp inspect`). If that command is not the one that lands, the fallback
name is `chirp inspect app --agent-context --json`. The schema name is the
contract, not the argv.

```json
{
  "schema": "chirp.agent-context/1",
  "versions": {
    "chirp": "0.11.1",
    "kida": "0.13.0",
    "pounce": "0.9.3",
    "python": "3.14.2",
    "free_threaded": true,
    "dialect_id": "kida-1",
    "dialect_digest": null
  },
  "template_roots": [
    {"id": "app", "path": "templates"},
    {"id": "chirp-ui", "path": "<relative path chirp gives the loader>"}
  ],
  "components": []
}
```

Each component is the Kida row plus `"root": "app"` or `"root": "chirp-ui"`.
Order is `(root, template, name, lineno)`. Route and check summaries stay
in the #878 blocks and are not copied.

`chirp --version --json` prints only `versions`, with the same schema key
`chirp.version/1` so a client that does not want the catalog does not
parse a different shape for the same numbers. The human line stays
byte-compatible aside from an added dialect clause once `dialect_id` is
non-null. Adding the dialect clause is a deliberate human-output change
and should be called out in the changelog. The existing line's numbers
must match the JSON.

## Redaction

Same rules as #878:

- no environment values, no tokens, no absolute home paths
- `template_roots[].path` and `template` are relative
- drop `source_path`
- bound the component list (the #878 size budget, or 500 rows, whichever
  is already defined) and set `"truncated": true` rather than failing

## Scaffold

`src/chirp/cli/templates/scaffold.py` writes `AGENTS.md`. Add one line:
run `chirp inspect … --agent-context --json` (the real argv once #878
names it) before editing templates, and treat `import` / `call` as the
syntax to paste. Do not tell the agent to guess Jinja.

## Tests

- A scaffolded app and Sunwell's demo fixture: schema-valid JSON, stable
  key order.
- A component from the app templates and a component from Chirp UI both
  appear, with different `root` values, and their `import` / `call`
  strings match Kida's row for that loader name.
- Output contains no `os.environ` value and no absolute home path.
- `chirp --version --json` `versions` equals the numbers in the human line.
- `dialect_digest` is `null` until Kida's syntax command exists, and a
  test pins that so we do not invent one.

Frozen-bundle behavior waits on
[chirp#1108](https://github.com/lbliii/chirp/issues/1108). The command
must not require a source checkout; that is a requirement of the
implementation, tested when the smoke harness exists.
