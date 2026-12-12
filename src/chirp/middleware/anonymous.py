"""Isolate a stateless read even when its caller has a live request context."""

import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from chirp.middleware.auth import _ANONYMOUS, AuthMiddleware, _active_config, _user_var
from chirp.middleware.csrf import CSRFMiddleware, _csrf_token_var


@contextmanager
def anonymous_context() -> Iterator[None]:
    """Mask inherited identity through streaming and resource teardown."""
    with ExitStack() as bindings:
        bindings.enter_context(_user_var.set(_ANONYMOUS))
        bindings.enter_context(_active_config.set(None))
        bindings.enter_context(_csrf_token_var.set(None))
        # A read-only installation can run without the signed cookie extra.
        if "chirp.middleware.sessions" in sys.modules:
            from chirp.middleware.sessions import _regeneration_state_var, _session_var

            bindings.enter_context(_session_var.set(None))
            bindings.enter_context(_regeneration_state_var.set(None))
        yield


def identity_middleware_types() -> tuple[type, ...]:
    """Include the session type only when the optional module is already loaded."""
    if "chirp.middleware.sessions" in sys.modules:
        from chirp.middleware.sessions import SessionMiddleware

        return (SessionMiddleware, AuthMiddleware, CSRFMiddleware)
    return (AuthMiddleware, CSRFMiddleware)
