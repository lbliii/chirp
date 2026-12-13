# How Chirp works

A handler returns a Page with a template and block name. The renderer chooses the full document or the requested fragment. The browser owns the DOM swap. Keep templates and CSS in the app. The compiler's internal graph can change independently of public return types.

## Follow a change

Change the target selector in the search example. Check the diagnostic and compare direct navigation, a narrow request and restored navigation after the repair.

Start with the [focused tests](../tests/test_cli_check.py) and the [design or integration notes](../docs/hypermedia-application-compiler.md).
Exercise the [first example](../README.md) from an installed package as well.

## Publish the guide

Edit public Markdown in [site/content](../site/content). Engineering notes stay outside
the public mount. The [Pages workflow](../.github/workflows/pages.yml) builds the
site in a separate Furatena environment on free-threaded Python 3.14.
To preview from the repository root, create a separate checkout once. The
revision below matches the Pages workflow. Use the same revision for both.

```sh
git clone --no-checkout https://github.com/lbliii/furatena.git .publisher
git -C .publisher checkout --detach faac009c8b26e36430a5088f0b94fa3d2df12e26
uv sync --project .publisher --python 3.14t --locked --no-dev
export PYTHON_GIL=0
.publisher/.venv/bin/fura --app-root site serve --author
```

Stop the preview and run the following from the same shell for a static build.
A fresh directory keeps prior exports out of the artifact.

```sh
export FURA_OUTPUT_ROOT="$(mktemp -d)"
fura=.publisher/.venv/bin/fura
"$fura" --app-root site check --content-only --warnings-as-errors
"$fura" --app-root site export --fresh --base-path /chirp --base-url https://lbliii.github.io/chirp
.publisher/.venv/bin/python site/verify_pages.py
```

Before switching, compare the guide, Markdown copy and search entry. Check a
deep link from the prior release. If a route or visibility check fails, restore
the last verified Pages artifact and revert the publishing change.
