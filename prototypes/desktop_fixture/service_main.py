"""Interpreter entry for the windowless fixture.

The frozen app does not use this file. Its generated executable handles
``--service`` and calls ``serve_headless``. Tests launch this module so
the same server can be checked without PyInstaller.
"""

from __future__ import annotations


def main() -> None:
    import time

    started = time.perf_counter()
    from app import app
    from chirp_desktop.headless import serve_headless

    serve_headless(app, started=started)


if __name__ == "__main__":
    main()
