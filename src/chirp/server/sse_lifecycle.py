"""SSE lifecycle bridge for htmx 2 and htmx 4 connection elements.

The bridge translates extension lifecycle events into a ``data-sse-state``
attribute on the element declaring ``sse-connect`` or ``hx-sse:connect``:

- ``"connected"`` — the connection is open
- ``"disconnected"`` — the connection errored or closed

This enables pure-CSS connection indicators::

    [data-sse-state="disconnected"] .sse-indicator { display: block; }
    [data-sse-state="connected"] .sse-indicator { display: none; }

It also dispatches ``chirp:sse:connected`` and ``chirp:sse:disconnected``
custom events on the element for JS hooks.

Injected into full-page HTML responses via ``HTMLInject`` middleware.
Controlled by ``AppConfig(sse_lifecycle=True)`` (default: ``True``).
"""

SSE_LIFECYCLE_JS = """\
(function(){
  if(window.__chirpSSELifecycle)return;
  window.__chirpSSELifecycle=true;
  function setState(el,state){
    el.setAttribute("data-sse-state",state);
    el.dispatchEvent(new CustomEvent("chirp:sse:"+state,{bubbles:true}));
  }
  function bind(names,selector,state){
    names.forEach(function(name){
      document.body.addEventListener(name,function(evt){
        var el=evt.target.closest(selector);
        if(el)setState(el,state);
      });
    });
  }
  bind(["htmx:sseOpen"],"[sse-connect]","connected");
  bind(["htmx:sseError","htmx:sseClose"],"[sse-connect]","disconnected");
  var v4Source="["+CSS.escape("hx-sse:connect")+"]";
  bind(["htmx:after:sse:connection","htmx:sse:after:connection"],v4Source,"connected");
  bind(["htmx:sse:error","htmx:sse:close"],v4Source,"disconnected");
})();
"""


def sse_lifecycle_snippet(nonce: str = "") -> str:
    """Build the SSE-lifecycle inline ``<script>``.

    When *nonce* is non-empty the ``<script>`` carries a ``nonce="..."``
    attribute so it survives a nonce-based CSP that no longer ships
    ``'unsafe-inline'``.
    """
    nonce_attr = f' nonce="{nonce}"' if nonce else ""
    return f'<script data-chirp="sse-lifecycle"{nonce_attr}>{SSE_LIFECYCLE_JS}</script>'


#: Back-compat module constant (un-nonced). Prefer :func:`sse_lifecycle_snippet`.
SSE_LIFECYCLE_SNIPPET = sse_lifecycle_snippet()
