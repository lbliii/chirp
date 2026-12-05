/* Chirp hypermedia handoff — focus after settle (CSP-safe external script). */
(function () {
  "use strict";
  if (window.__chirpHandoffInstalled) return;
  window.__chirpHandoffInstalled = true;

  function resolve(sel) {
    if (!sel || typeof sel !== "string") return null;
    try { return document.querySelector(sel); } catch (_) { return null; }
  }

  function focusTarget(detail) {
    var target = detail && detail.target;
    var fallback = (detail && detail.fallback) || "#main";
    var el = resolve(target) || resolve(fallback);
    if (!el) return;
    if (typeof el.focus === "function") {
      try { el.focus({ preventScroll: true }); }
      catch (_) { el.focus(); }
    }
  }

  function fromEventDetail(detail) {
    if (!detail) return null;
    if (detail["chirp:focus"]) return detail["chirp:focus"];
    if (detail.target || detail.fallback) return detail;
    return null;
  }

  var pending = new WeakMap();
  document.addEventListener("htmx:before:swap", function (evt) {
    var detail = evt.detail;
    // OOB markup survives hx-select. Keep the actual marker with its request
    // so it cannot act early if another request settles first.
    for (var task of detail.tasks) {
      var marker = task.fragment && task.fragment.querySelector("template[data-chirp-focus-target]");
      if (marker) {
        pending.set(detail.ctx, marker);
        // Beta 5 dispatches after:swap on the original source even if the
        // response replaced it. A listener on that node can still receive it.
        detail.ctx.sourceElement.addEventListener("htmx:after:swap", afterSwap, { once: true });
        break;
      }
    }
  });

  function afterSwap(evt) {
    var ctx = evt.detail.ctx;
    var marker = pending.get(ctx);
    pending.delete(ctx);
    if (!marker || !marker.isConnected) return;
    marker.remove();
    focusTarget({
      target: marker.dataset.chirpFocusTarget,
      fallback: marker.dataset.chirpFocusFallback,
    });
  }
  document.addEventListener("htmx:after:swap", afterSwap);

  document.body.addEventListener("htmx:afterSettle", function (evt) {
    var detail = fromEventDetail(evt.detail && evt.detail.triggerSpec);
    if (!detail && evt.detail && evt.detail.elt) {
      var elt = evt.detail.elt;
      var t = elt.getAttribute && elt.getAttribute("data-chirp-focus");
      var f = elt.getAttribute && elt.getAttribute("data-chirp-focus-fallback");
      if (t || f) detail = { target: t || "", fallback: f || "#main" };
    }
    if (detail) focusTarget(detail);
  });

  document.body.addEventListener("chirp:focus", function (evt) {
    focusTarget(evt.detail || {});
  });
})();
