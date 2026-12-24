// The canvas script: selection, drag, breakpoints and panels. The server owns every edit.
const $ = (id) => document.getElementById(id);
const S = { route: "/", ids: [], files: [], sel: null, width: 1280, version: 0, hashes: {}, drag: null };
const frame = $("canvas");

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}
function status(kind, title) { const s = $("status"); s.className = "dot " + (kind || ""); s.title = title || "Saved"; }
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

async function loadState() {
  const st = await api("/api/state?route=" + encodeURIComponent(S.route));
  S.route = st.route; S.ids = st.ids; S.files = st.files; S.hashes = st.hashes;
  const sel = $("route");
  sel.innerHTML = st.routes.filter((r) => r.url).map((r) => '<option value="' + esc(r.url) + '"' + (r.url === S.route ? " selected" : "") + ">" + esc(r.url) + "</option>").join("");
  $("undo").disabled = !st.undo; $("redo").disabled = !st.redo;
  const probs = st.problems || [];
  $("problems").innerHTML = (st.error ? '<li class="error">' + esc(st.error) + "</li>" : "") +
    probs.map((p) => '<li class="' + p.severity + '" data-file="' + esc(p.file) + '" data-line="' + (p.line || "") + '"><code>' + esc(p.code) + " " + esc(p.file) + (p.line ? ":" + p.line : "") + "</code><br>" + esc(p.message) + "</li>").join("");
  status(st.error || probs.some((p) => p.severity === "error") ? "bad" : "", st.error || (probs.length ? probs.length + " problems" : "Saved"));
  return st;
}

function reloadFrame() {
  return new Promise((resolve) => {
    frame.onload = () => { wireFrame(); resolve(); };
    frame.src = "/frame?route=" + encodeURIComponent(S.route) + "&v=" + (++S.version);
  });
}

function fit() {
  const stage = $("stage"), wrap = $("wrap");
  const avail = stage.clientWidth - 36, h = stage.clientHeight - 36;
  const scale = Math.min(1, avail / S.width);
  wrap.style.width = S.width + "px"; wrap.style.height = h / scale + "px";
  wrap.style.transform = "translateX(-50%) scale(" + scale + ")";
  S.scale = scale;
}

function decode(el) {
  const v = el.getAttribute("data-plume-at"); const i = v.indexOf(":");
  return { file: S.ids[+v.slice(0, i)], at: +v.slice(i + 1) };
}
function frameEls(file, at) {
  const doc = frame.contentDocument; if (!doc) return [];
  return [...doc.querySelectorAll('[data-plume-at="' + S.ids.indexOf(file) + ":" + at + '"]')];
}

function wireFrame() {
  const doc = frame.contentDocument; if (!doc) return;
  const st = doc.createElement("style");
  st.textContent = "[data-plume-at]{cursor:default}[data-plume-at]:hover{outline:1px dashed rgba(120,110,255,.7);outline-offset:1px}.pe-sel{outline:2px solid #7b6cff!important;outline-offset:2px;box-shadow:0 0 0 6px rgba(123,108,255,.15)!important}.pe-twin{outline:1px solid rgba(123,108,255,.5)!important}";
  doc.head.appendChild(st);
  doc.addEventListener("click", (e) => {
    e.preventDefault(); e.stopPropagation();
    const el = e.target.closest && e.target.closest("[data-plume-at]");
    if (el) select(decode(el));
  }, true);
  doc.addEventListener("submit", (e) => e.preventDefault(), true);
  doc.addEventListener("pointerdown", (e) => {
    const el = e.target.closest && e.target.closest(".pe-sel");
    if (!el || !S.sel) return;
    S.pending = { x: e.clientX, y: e.clientY };
  }, true);
  doc.addEventListener("pointermove", (e) => {
    if (!S.pending) return;
    if (Math.hypot(e.clientX - S.pending.x, e.clientY - S.pending.y) > 6) { S.pending = null; startDrag({ kind: "move", ...S.sel }); }
  }, true);
  doc.addEventListener("pointerup", () => { S.pending = null; }, true);
  doc.addEventListener("keydown", keys);
  if (S.sel) paintSelection();
}

function paintSelection() {
  const doc = frame.contentDocument; if (!doc) return;
  doc.querySelectorAll(".pe-sel,.pe-twin").forEach((n) => n.classList.remove("pe-sel", "pe-twin"));
  if (!S.sel) return;
  frameEls(S.sel.file, S.sel.at).forEach((n, i) => n.classList.add(i ? "pe-twin" : "pe-sel"));
}

async function select(sel) {
  S.sel = sel; paintSelection();
  let info;
  try { info = await api("/api/node?file=" + encodeURIComponent(sel.file) + "&at=" + sel.at); } catch (e) { S.sel = null; renderProps(null); return; }
  S.info = info; renderProps(info); await renderLayers(); await renderSource(info);
}

function icon(id, title, attrs) { return '<button class="ico" title="' + title + '" aria-label="' + title + '" ' + (attrs || "") + '><svg><use href="#i-' + id + '"/></svg></button>'; }

function renderProps(info) {
  const p = $("props");
  if (!info) { p.innerHTML = '<div class="field"><label>title</label><input id="page-title"></div>'; wireTitle(); return; }
  const locked = info.locked;
  let h = '<div class="crumbs">' + esc(info.path.join(" › ")) + " · " + esc(info.file) + ":" + info.line + "</div>";
  h += '<div class="tools">' + icon("parent", "Select parent", 'data-act="parent"') + icon("up", "Move up", 'data-act="up"') + icon("down", "Move down", 'data-act="down"') +
    icon("copy", "Duplicate", 'data-act="duplicate"') + icon("trash", "Delete", 'data-act="delete"') +
    (info.in_loop ? '<span class="flag" title="Repeats in a loop: edits change every copy"><svg><use href="#i-loop"/></svg></span>' : "") +
    (locked ? '<span class="flag" title="Built with Kida: edit in the source"><svg><use href="#i-code"/></svg></span>' : "") + "</div>";
  if (info.text !== null) h += '<div class="field"><label>text</label><textarea data-text>' + esc(info.text) + "</textarea></div>";
  for (const a of info.attrs) {
    if (a.name === "data-plume-at") continue;
    h += '<div class="field"><label>' + esc(a.name) + '</label><input data-attr="' + esc(a.name) + '" value="' + esc(a.value ?? "") + '"' + (a.dynamic || locked ? " disabled" : "") + "></div>";
  }
  h += '<div class="newattr"><input id="na-name" placeholder="name" aria-label="New attribute name"><input id="na-value" placeholder="value" aria-label="New attribute value">' + icon("plus", "Add attribute", 'data-act="addattr"') + "</div>";
  p.innerHTML = h;
  p.querySelectorAll("[data-attr]").forEach((inp) => inp.addEventListener("change", () => edit({ op: "attr", name: inp.dataset.attr, value: inp.value === "" && inp.dataset.attr !== "alt" ? null : inp.value })));
  const ta = p.querySelector("[data-text]"); if (ta) ta.addEventListener("change", () => edit({ op: "text", value: ta.value }));
  p.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", () => act(b.dataset.act)));
}

async function wireTitle() {
  const file = S.files[S.files.length - 1]; const inp = $("page-title"); if (!file || !inp) return;
  const { text } = await api("/api/source?file=" + encodeURIComponent(file));
  const m = text.match(/^title\s*=\s*"([^"]*)"/m); inp.value = m ? m[1] : "";
  inp.addEventListener("change", () => edit({ op: "setting", file, key: "title", value: inp.value }, true));
}

async function renderSource(info) {
  const file = info ? info.file : S.files[S.files.length - 1];
  const { text } = await api("/api/source?file=" + encodeURIComponent(file));
  const pre = $("source");
  if (!info) { pre.textContent = text; return; }
  pre.innerHTML = esc(text.slice(0, info.start)) + "<mark>" + esc(text.slice(info.start, info.end)) + "</mark>" + esc(text.slice(info.end));
  const m = pre.querySelector("mark"); if (m) pre.scrollTop = m.offsetTop - 30;
}

async function renderLayers() {
  const file = S.sel ? S.sel.file : S.files[S.files.length - 1];
  const tree = await api("/api/layers?file=" + encodeURIComponent(file));
  const out = [];
  const walk = (nodes, d) => nodes.forEach((n) => {
    out.push('<div class="layer' + (n.at === null ? " kida" : "") + (S.sel && n.at === S.sel.at && file === S.sel.file ? " sel" : "") + '" style="padding-left:' + (6 + d * 12) + 'px"' + (n.at !== null ? ' data-at="' + n.at + '"' : "") + ">" + esc(n.label) + "</div>");
    walk(n.children, d + 1);
  });
  walk(tree, 0);
  const box = $("layers"); box.innerHTML = out.join(""); box.dataset.file = file;
  box.querySelectorAll("[data-at]").forEach((n) => n.addEventListener("click", () => select({ file, at: +n.dataset.at })));
}

async function edit(op, keepSel) {
  S.busy = true;
  try { await doEdit(op, keepSel); } finally { S.busy = false; }
}
async function doEdit(op, keepSel) {
  status("busy", "Saving");
  const target = S.sel || {};
  try {
    const res = await api("/api/edit", { file: target.file, at: target.at, ...op });
    await refresh(res.changed && !keepSel ? { file: res.file, focus: res.focus, op: op.op } : null);
  } catch (e) { status("bad", e.message); await refresh(null); }
}

async function refresh(after) {
  await loadState(); await reloadFrame();
  if (after && S.sel) {
    if (after.op === "delete") S.sel = null;
    else if (["insert", "move", "duplicate"].includes(after.op)) {
      const tree = await api("/api/layers?file=" + encodeURIComponent(after.file));
      const flat = []; const walk = (ns) => ns.forEach((n) => { if (n.at !== null) flat.push(n.at); walk(n.children); }); walk(tree);
      const at = flat.filter((x) => x >= after.focus).sort((a, b) => a - b)[0];
      S.sel = at === undefined ? null : { file: after.file, at };
    }
  }
  if (S.sel) await select(S.sel); else { renderProps(null); await renderLayers(); await renderSource(null); }
}

function siblings() {
  const box = $("layers"); const rows = [...box.querySelectorAll(".layer")];
  return rows;
}
async function act(kind) {
  if (!S.sel) return;
  if (kind === "delete") return edit({ op: "delete" });
  if (kind === "duplicate") return edit({ op: "duplicate" });
  if (kind === "addattr") { const n = $("na-name").value.trim(); if (n) return edit({ op: "attr", name: n, value: $("na-value").value }); return; }
  const tree = await api("/api/layers?file=" + encodeURIComponent(S.sel.file));
  let found = null;
  const walk = (ns, parent) => ns.forEach((n, i) => { if (n.at === S.sel.at) found = { list: ns, i, parent }; walk(n.children, n); }); walk(tree, null);
  if (!found) return;
  if (kind === "parent") { if (found.parent && found.parent.at !== null) select({ file: S.sel.file, at: found.parent.at }); return; }
  const els = found.list.filter((n) => n.at !== null); const j = els.findIndex((n) => n.at === S.sel.at);
  if (kind === "up" && j > 0) return edit({ op: "move", target: els[j - 1].at, where: "before" });
  if (kind === "down" && j < els.length - 1) return edit({ op: "move", target: els[j + 1].at, where: "after" });
}

// -- drag: library inserts and canvas moves share one drop finder ------------------
function startDrag(drag) {
  S.drag = drag; $("shield").classList.add("on");
  const g = $("ghost"); g.style.display = "block";
}
function dropAt(clientX, clientY) {
  const rect = frame.getBoundingClientRect(); const sc = S.scale || 1;
  const x = (clientX - rect.left) / sc, y = (clientY - rect.top) / sc;
  const doc = frame.contentDocument; if (!doc) return null;
  const hit = doc.elementFromPoint(x, y); const el = hit && hit.closest("[data-plume-at]");
  if (!el) return null;
  const r = el.getBoundingClientRect(); const rel = (y - r.top) / Math.max(1, r.height);
  const voidTag = /^(img|input|br|hr|meta|link)$/i.test(el.tagName);
  const where = rel < 0.28 ? "before" : rel > 0.72 || voidTag ? "after" : "inside";
  return { el, where, r, ...decode(el) };
}
function showDrop(d) {
  const line = $("dropline");
  if (!d) { line.style.display = "none"; return; }
  const fr = frame.getBoundingClientRect(), st = $("stage").getBoundingClientRect(), sc = S.scale || 1;
  const left = fr.left - st.left + d.r.left * sc, top = fr.top - st.top + d.r.top * sc, w = d.r.width * sc, h = d.r.height * sc;
  line.className = "dropline" + (d.where === "inside" ? " box" : "");
  line.style.display = "block"; line.style.left = left + "px"; line.style.width = w + "px";
  if (d.where === "inside") { line.style.top = top + "px"; line.style.height = h + "px"; }
  else { line.style.height = ""; line.style.top = (d.where === "before" ? top - 2 : top + h - 1) + "px"; }
}
document.addEventListener("pointermove", (e) => {
  if (!S.drag) return;
  const g = $("ghost"); g.style.left = e.clientX + 8 + "px"; g.style.top = e.clientY + 8 + "px";
  S.drop = dropAt(e.clientX, e.clientY); showDrop(S.drop);
});
document.addEventListener("pointerup", async () => {
  if (!S.drag) return;
  const drag = S.drag, drop = S.drop; S.drag = null; S.drop = null;
  $("shield").classList.remove("on"); $("ghost").style.display = "none"; showDrop(null);
  if (!drop) return;
  if (drag.kind === "insert") { S.sel = { file: drop.file, at: drop.at }; return edit({ op: "insert", component: drag.name, where: drop.where }); }
  if (drag.kind === "move" && drop.file === drag.file && drop.at !== drag.at) return edit({ op: "move", target: drop.at, where: drop.where });
});

async function loadLibrary() {
  const comps = await api("/api/components");
  const lib = $("library");
  lib.innerHTML = comps.map((c) => '<div class="tile" data-name="' + esc(c.name) + '" title="' + esc(c.title) + '" aria-label="' + esc(c.title) + '" role="button"><iframe tabindex="-1" sandbox="allow-same-origin" src="/component?name=' + encodeURIComponent(c.name) + "&route=" + encodeURIComponent(S.route) + '"></iframe></div>').join("");
  lib.querySelectorAll(".tile").forEach((t) => t.addEventListener("pointerdown", (e) => { e.preventDefault(); startDrag({ kind: "insert", name: t.dataset.name }); }));
}

function keys(e) {
  const mod = e.metaKey || e.ctrlKey;
  if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement && document.activeElement.tagName)) return;
  if (mod && e.key.toLowerCase() === "z") { e.preventDefault(); return e.shiftKey ? redo() : undo(); }
  if (mod && e.key.toLowerCase() === "d") { e.preventDefault(); return act("duplicate"); }
  if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); return act("delete"); }
  if (e.key === "Escape") { S.sel = null; refresh(null); }
}
async function undo() { S.busy = true; try { await api("/api/undo", {}); await refresh(null); } finally { S.busy = false; } }
async function redo() { S.busy = true; try { await api("/api/redo", {}); await refresh(null); } finally { S.busy = false; } }

// outside edits: an agent or text editor wrote a file
setInterval(async () => {
  if (S.drag) return;
  try {
    const st = await fetch("/api/state?route=" + encodeURIComponent(S.route)).then((r) => r.json());
    if (JSON.stringify(st.hashes) !== JSON.stringify(S.hashes)) await refresh(null);
  } catch (_) {}
}, 2500);

$("undo").addEventListener("click", undo); $("redo").addEventListener("click", redo);
document.addEventListener("keydown", keys);
$("route").addEventListener("change", async (e) => { S.route = e.target.value; S.sel = null; await refresh(null); await loadLibrary(); });
document.querySelectorAll("[data-bp]").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll("[data-bp]").forEach((x) => x.classList.toggle("on", x === b)); S.width = +b.dataset.bp; fit(); paintSelection();
}));
window.addEventListener("resize", fit);
window.plumeEditor = S;
fit(); await refresh(null); await loadLibrary();
