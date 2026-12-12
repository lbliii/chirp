"""An app installed without the sessions extra (no itsdangerous) must freeze and serve."""

import subprocess
import sys
import textwrap


def _run(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)], capture_output=True, text=True, timeout=120
    )


def test_app_serves_without_itsdangerous() -> None:
    result = _run(
        """
        import asyncio, sys
        sys.modules["itsdangerous"] = None  # as if the sessions extra were not installed
        from chirp import App
        from chirp.testing import TestClient

        app = App()

        @app.route("/")
        def index():
            return "ok"

        async def main():
            async with TestClient(app) as client:
                response = await client.get("/")
                assert response.status == 200, response.status
                assert response.text == "ok", response.text

        asyncio.run(main())
        """
    )
    assert result.returncode == 0, result.stderr[-2000:]


def test_csrf_without_sessions_still_fails_loud() -> None:
    result = _run(
        """
        import sys
        sys.modules["itsdangerous"] = None
        from chirp import App
        from chirp.errors import ConfigurationError
        from chirp.middleware.csrf import CSRFConfig, CSRFMiddleware

        app = App()
        app.add_middleware(CSRFMiddleware(CSRFConfig()))

        @app.route("/")
        def index():
            return "ok"

        try:
            app.freeze()
        except ConfigurationError as e:
            assert "SessionMiddleware" in str(e), str(e)
        else:
            raise SystemExit("expected ConfigurationError")
        """
    )
    assert result.returncode == 0, result.stderr[-2000:]
