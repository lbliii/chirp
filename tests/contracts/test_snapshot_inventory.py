"""Public contract checks use one template listing per invocation."""

from collections.abc import Iterator
from pathlib import Path

from kida import Environment
from kida.exceptions import TemplateNotFoundError

from chirp import App, AppConfig, CheckResult, ContractCheckSnapshot


class ChangingLoader:
    """Publish the next mapping of logical names to files on each listing."""

    def __init__(self) -> None:
        self.revisions: Iterator[dict[str, Path]] = iter(())
        self.current: dict[str, Path] = {}
        self.listings = 0

    def list_templates(self) -> list[str]:
        self.listings += 1
        self.current = next(self.revisions, self.current)
        return sorted(self.current)

    def get_source(self, name: str) -> tuple[str, str]:
        if name not in self.current:
            raise TemplateNotFoundError(name)
        path = self.current[name]
        return path.read_text(encoding="utf-8"), str(path)


def _check_revisions(*revisions: dict[str, Path]):
    loader = ChangingLoader()
    app = App(AppConfig(skip_contract_checks=True), kida_env=Environment(loader=loader))
    observations = []

    def observe(snapshot: ContractCheckSnapshot, result: CheckResult) -> None:
        dead = [issue.template for issue in result.issues if issue.category == "dead"]
        observations.append((dict(snapshot.template_sources), result.templates_scanned, dead))

    app.register_contract_check(observe)
    app.freeze()
    loader.revisions = iter(revisions)
    loader.listings = 0
    listing_counts = []
    for _ in revisions:
        app.check()
        listing_counts.append(loader.listings)
    return observations, listing_counts


def test_empty_inventory_stays_empty_until_next_check(tmp_path: Path) -> None:
    late = tmp_path / "late.html"
    late.write_text("<p>New</p>", encoding="utf-8")

    observations, listing_counts = _check_revisions({}, {"late.html": late})

    assert observations == [({}, 0, []), ({"late.html": "<p>New</p>"}, 1, ["late.html"])]
    assert listing_counts == [1, 2]


def test_alias_identity_comes_from_the_same_listing_as_source_text(tmp_path: Path) -> None:
    source = "<p>Identical bytes</p>"
    first = tmp_path / "first.html"
    second = tmp_path / "second.html"
    first.write_text(source, encoding="utf-8")
    second.write_text(source, encoding="utf-8")

    observations, listing_counts = _check_revisions(
        {"a.html": first, "b.html": first},
        {"a.html": first, "b.html": second},
    )

    logical_sources = {"a.html": source, "b.html": source}
    assert observations == [
        (logical_sources, 1, ["a.html"]),
        (logical_sources, 2, ["a.html", "b.html"]),
    ]
    assert listing_counts == [1, 2]
