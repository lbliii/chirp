"""Breaking contract for application-owned UI."""

import importlib.util
import tomllib
from pathlib import Path

import pytest

import chirp
from chirp.cli import main
from chirp.templating.filters import bem


def test_retired_install_and_import_surface():
    metadata = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert "ui" not in metadata["project"]["optional-dependencies"]
    assert "use_chirp_ui" not in chirp.__all__
    assert not hasattr(chirp, "use_chirp_ui")
    assert importlib.util.find_spec("chirp.ext.chirp_ui") is None
    assert bem("notice", "warning", cls="compact") == "notice notice--warning compact"


@pytest.mark.parametrize("options", [[], ["--shell"]])
def test_retired_scaffold_flag_fails_before_writing(tmp_path, monkeypatch, options):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        main(["new", "demo", *options, "--with-chirpui"])
    assert exc.value.code != 0
    assert not (tmp_path / "demo").exists()
