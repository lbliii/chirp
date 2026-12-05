"""Islands + htmx Fragment Swap — island inside dynamically swapped content.

Load a fragment containing a counter island. Each htmx 4 swap unmounts the
previous island before mounting the replacement with its initial count.
"""

from pathlib import Path

from chirp import App, AppConfig, Fragment, Request, Template

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"

config = AppConfig(
    template_dir=TEMPLATES_DIR,
    static_dir=STATIC_DIR,
    htmx=True,
    islands=True,
    debug=True,
)
app = App(config=config)


@app.route("/")
def index(request: Request):
    """Full page with load button."""
    return Template("index.html", has_widget=False)


@app.route("/widget", name="widget")
def widget_fragment(request: Request):
    """Fragment containing an island — swapped in by htmx."""
    return Fragment("_widget.html", "widget_block", initial_count=0)


if __name__ == "__main__":
    app.run()
