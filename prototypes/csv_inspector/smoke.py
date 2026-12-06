"""Exercise the installed inspector from inside its real webview."""

import json
import sys
import sysconfig
import time


def verify(window) -> dict:
    """Use the DOM file input, filter, and editor. The regular Save button stays available."""

    def wait_for(expression):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if window.run_js(expression):
                return
            time.sleep(0.05)
        details = window.run_js(
            "JSON.stringify({text:document.body.innerText.slice(0,240), requests: performance.getEntriesByType('resource').map(r=>[new URL(r.name).pathname,r.responseStatus])})"
        )
        raise RuntimeError(f"Window never reached {expression}: {details}")

    if not window.events.loaded.wait(15):
        raise RuntimeError("The inspector window did not load.")
    wait_for("typeof htmx !== 'undefined' && !!document.querySelector('input[type=file]')")
    window.run_js(
        """
        const transfer = new DataTransfer();
        transfer.items.add(new File(['Item,Count\\r\\n"Tea, loose",2\\r\\nCoffee,\\r\\n'], 'pantry.csv', {type: 'text/csv'}));
        const input = document.querySelector('input[type=file]');
        input.files = transfer.files;
        input.dispatchEvent(new Event('change', {bubbles: true}));
        """
    )
    wait_for("document.querySelector('h1')?.textContent === 'pantry.csv'")
    window.run_js("""document.querySelector("a[href='/?filter=issues']").click()""")
    wait_for("document.querySelectorAll('tbody tr').length === 1")
    window.run_js("""document.querySelector("[aria-label='Edit row 3']").click()""")
    wait_for("document.querySelectorAll('textarea').length === 2")
    window.run_js(
        "document.querySelectorAll('textarea')[1].value = '4'; "
        "document.querySelector('.editor button').click()"
    )
    wait_for(
        "document.body.textContent.includes('Saved row 3.') && !!document.querySelector('.empty-state')"
    )
    wait_for("document.querySelector('form[action=\"/export\"] button')?.disabled === false")
    resources = window.run_js(
        "performance.getEntriesByType('resource').map(e => new URL(e.name).origin)"
    )
    if any(origin != window.run_js("location.origin") for origin in resources):
        raise RuntimeError("Inspector loaded a non-local resource.")
    return {
        "python": sys.version.splitlines()[0],
        "free_threaded_build": bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
        "gil_enabled_after_edit": sys._is_gil_enabled(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "user_agent": window.run_js("navigator.userAgent"),
        "result": "Imported pantry.csv, filtered, corrected row 3, and enabled export.",
    }


def run_smoke(window, result) -> None:
    try:
        result.update(verify(window))
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        window.destroy()


def report(result) -> None:
    sys.stdout.write(json.dumps(result) + "\n")
    if not result or "error" in result:
        raise SystemExit(1)
