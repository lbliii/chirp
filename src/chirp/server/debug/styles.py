"""CSS and JS for debug error page."""

_CSS = """\
/* Opal glass language (chirp-ui themes/opal.tokens.json): midnight field,
   one key light from the upper left, rimmed chrome, opaque reading surfaces. */
:root {
    color-scheme: dark;
    --d-bg: #16141f; --d-panel: #232134; --d-panel-deep: #1c1a28; --d-border: #3d3956;
    --d-text: #ddd7ec; --d-dim: #9890b3; --d-cool: #84bed6; --d-violet: #b1a1d0; --d-link: #a9dcea;
    --d-gold: #d9a441; --d-error: #f29bb0; --d-ok: #9fd4a8; --d-error-wash: rgba(242, 155, 176, 0.14);
    --d-sheen: rgba(245, 225, 250, 0.12);
    --d-rim: linear-gradient(125deg, #84bed6, #f5e1fa 35%, #b1a1d0 62%, #aa899e);
    --d-top-light: inset 0 1px 0 rgba(156, 145, 211, 0.35);
    --d-lift: 0 18px 40px rgba(0, 0, 0, 0.4), 0 2px 6px rgba(0, 0, 0, 0.25);
}
* { margin: 0; padding: 0; box-sizing: border-box; }
body {
    font-family: ui-monospace, 'Cascadia Code', 'Source Code Pro', Menlo, Consolas,
                 'DejaVu Sans Mono', monospace;
    background: radial-gradient(120% 70% at 0% 0%, var(--d-sheen), transparent 55%) fixed, var(--d-bg);
    color: var(--d-text); line-height: 1.6;
    padding: 2rem; font-size: 14px;
}
.error-page { max-width: 960px; margin: 0 auto; }
h1 { color: var(--d-error); font-size: 1.4rem; margin-bottom: 0.5rem; }
h2 { color: var(--d-cool); font-size: 1.1rem; margin: 1.5rem 0 0.5rem; border-bottom: 1px solid var(--d-border); padding-bottom: 0.3rem; }
h3 { color: var(--d-violet); font-size: 0.95rem; margin: 0.8rem 0 0.3rem; }
.exc-message { color: var(--d-gold); font-size: 1rem; margin-bottom: 1rem; white-space: pre-wrap; word-break: break-word; }
.exc-chain { color: var(--d-dim); font-size: 0.85rem; margin-bottom: 0.5rem; font-style: italic; }

/* Frames */
.frame { margin: 0.5rem 0; border: 1px solid var(--d-border); border-radius: 6px; overflow: hidden; }
.frame.app-frame { border-color: var(--d-cool); }
.frame-header { padding: 0.4rem 0.8rem; background: var(--d-panel); font-size: 0.85rem; display: flex; justify-content: space-between; align-items: center; }
.frame-header a { color: var(--d-link); text-decoration: none; }
.frame-header a:hover { text-decoration: underline; }
.frame-header .func { color: var(--d-violet); }
.frame-header .app-badge { color: var(--d-ok); font-size: 0.75rem; margin-left: 0.5rem; }
.source { padding: 0; margin: 0; overflow-x: auto; }
.source-line { display: flex; padding: 0 0.8rem; font-size: 0.82rem; }
.source-line .lineno { color: var(--d-dim); min-width: 3.5rem; text-align: right; padding-right: 1rem; user-select: none; flex-shrink: 0; }
.source-line .code { white-space: pre; }
.source-line.error-line { background: var(--d-error-wash); }
.source-line.error-line .lineno { color: var(--d-error); }

/* Locals */
.locals-toggle { cursor: pointer; color: var(--d-dim); font-size: 0.8rem; padding: 0.3rem 0.8rem; user-select: none; }
.locals-toggle:hover { color: var(--d-cool); }
.locals { display: none; padding: 0.4rem 0.8rem; background: var(--d-bg); border-top: 1px solid var(--d-border); font-size: 0.8rem; }
.locals.open { display: block; }
.local-var { display: flex; gap: 0.5rem; padding: 0.15rem 0; }
.local-var .name { color: var(--d-link); min-width: 120px; flex-shrink: 0; }
.local-var .value { color: var(--d-text); white-space: pre-wrap; word-break: break-all; }
.frame-collapsed { margin: 0.5rem 0; border: 1px solid var(--d-border); border-radius: 6px; overflow: hidden; }
.frame-collapsed .collapse-toggle { padding: 0.4rem 0.8rem; background: var(--d-panel); font-size: 0.85rem; cursor: pointer; color: var(--d-dim); }
.frame-collapsed .collapse-toggle:hover { color: var(--d-cool); }
.frame-collapsed .collapse-content { display: none; }
.frame-collapsed.open .collapse-content { display: block; }
.frame-collapsed.open .collapse-toggle .arrow { transform: rotate(0deg); }
.frame-collapsed .collapse-toggle .arrow { display: inline-block; margin-right: 0.5rem; transform: rotate(-90deg); }

/* Request context */
.request-panel { background: var(--d-panel); border-radius: 6px; padding: 0.8rem; margin: 0.5rem 0; }
.request-line { display: flex; gap: 0.5rem; padding: 0.15rem 0; font-size: 0.85rem; }
.request-line .label { color: var(--d-cool); min-width: 140px; flex-shrink: 0; }
.request-line .val { color: var(--d-text); word-break: break-all; }

/* Template error panel */
.template-panel { background: var(--d-panel-deep); border: 1px solid var(--d-gold); border-radius: 6px; padding: 0.8rem; margin: 0.5rem 0; }
.template-panel h3 { color: var(--d-gold); }
.template-source { margin: 0.5rem 0; }
.template-source .source-line { font-size: 0.85rem; }
.template-suggestion { color: var(--d-ok); font-style: italic; margin-top: 0.4rem; }
.template-values { margin-top: 0.4rem; }

/* Fragment (compact) mode */
.chirp-error-fragment { font-family: ui-monospace, monospace; font-size: 13px; color: var(--d-text); background: var(--d-bg); padding: 1rem; border: 2px solid var(--d-error); border-radius: 6px; max-height: 70vh; overflow-y: auto; }
.chirp-error-fragment h1 { font-size: 1.1rem; }
.chirp-error-fragment .frame { margin: 0.3rem 0; }

/* Lit chrome: the frame headers and request panel carry the rim and top light;
   source and locals stay opaque for reading. */
.frame, .frame-collapsed, .request-panel, .template-panel { box-shadow: var(--d-lift); }
.frame.app-frame { border: 1px solid transparent; background: linear-gradient(var(--d-panel-deep), var(--d-panel-deep)) padding-box, var(--d-rim) border-box; }
.frame-header, .frame-collapsed .collapse-toggle, .request-panel { box-shadow: var(--d-top-light); background-image: radial-gradient(140% 120% at 0% 0%, var(--d-sheen), transparent 60%); }
h1 { font-family: ui-serif, 'New York', Georgia, serif; font-weight: 500; letter-spacing: -0.01em; font-size: 1.6rem; }
@media (prefers-contrast: more), (forced-colors: active) {
    .frame.app-frame { background: var(--d-panel-deep); border-color: var(--d-cool); }
    .frame-header, .frame-collapsed .collapse-toggle, .request-panel { background-image: none; box-shadow: none; }
}
"""

_TOGGLE_JS = """\
document.querySelectorAll('.locals-toggle').forEach(el => {
    el.addEventListener('click', () => {
        const panel = el.nextElementSibling;
        panel.classList.toggle('open');
        el.textContent = panel.classList.contains('open') ? '▾ locals' : '▸ locals';
    });
});
document.querySelectorAll('.frame-collapsed .collapse-toggle').forEach(el => {
    el.addEventListener('click', () => {
        el.closest('.frame-collapsed').classList.toggle('open');
    });
});
"""
