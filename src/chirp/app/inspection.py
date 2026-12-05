"""Read-only route metadata for framework tooling."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from chirp.app import App
    from chirp.routing.route import Route


def route_table(app: App, *, discover: bool = False) -> tuple[Route, ...] | None:
    """Read the published routes, or discover registrations for a cold CLI listing.

    A passive reader such as autodoc waits for complete runtime publication.
    Discovery runs pending registration hooks under the same lock as startup.
    The inspection router stays local and never handles requests.
    """
    runtime = app._runtime_state
    if not runtime.frozen:
        if not discover:
            return None
        with app._freeze_lock:
            if not runtime.frozen:
                app._assert_not_consumed()
                return app._compiler.preview_router(app).route_table
    return runtime.router.route_table if runtime.router is not None else None
