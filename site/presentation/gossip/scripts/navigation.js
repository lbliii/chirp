// Native disclosures still work on a static page with scripts disabled.
(() => {
  const nav = document.querySelector("nav.sections");
  if (!nav) return;
  function close(except) {
    for (const menu of nav.querySelectorAll("details[open]")) {
      if (menu !== except) menu.open = false;
    }
  }
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const open = nav.querySelector("details[open]");
    if (open) {
      close();
      open.querySelector("summary").focus();
    }
  });
  // WebKit can focus <main> between pressing a link and activating it.
  // Dismiss on keyboard focus changes only during keyboard navigation.
  let keyboard = false;
  document.addEventListener("keydown", () => {
    keyboard = true;
  });
  document.addEventListener("pointerdown", (event) => {
    keyboard = false;
    if (!nav.contains(event.target)) close();
  });
  document.addEventListener("focusin", (event) => {
    if (keyboard && !nav.contains(event.target)) close();
  });
  // Hover is a shortcut on a mouse. Keep click, touch and keyboard independent.
  for (const menu of nav.querySelectorAll("details")) {
    const summary = menu.querySelector("summary");
    let timer,
      preview = false;
    function cancel() {
      clearTimeout(timer);
    }
    summary.addEventListener("pointerenter", (event) => {
      cancel();
      if (
        event.pointerType !== "mouse" ||
        menu.open ||
        nav.contains(document.activeElement)
      )
        return;
      timer = setTimeout(() => {
        close(menu);
        menu.open = true;
        preview = true;
      }, 150);
    });
    summary.addEventListener("click", (event) => {
      cancel();
      if (preview && menu.open && event.detail) event.preventDefault();
      preview = false;
    });
    menu.addEventListener("pointerenter", cancel);
    menu.addEventListener("pointerleave", () => {
      cancel();
      if (preview && !menu.contains(document.activeElement)) {
        timer = setTimeout(() => {
          menu.open = false;
          preview = false;
        }, 210);
      }
    });
    menu.addEventListener("toggle", () => {
      if (!menu.open) preview = false;
    });
  }
})();
