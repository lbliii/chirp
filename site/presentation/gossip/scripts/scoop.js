// The static edition cycles through local copy. Only the headline changes.
(() => {
  const story = document.querySelector(".gossip-home .scoop");
  const button = story?.querySelector("[data-update]");
  if (!button || !button.hidden) return;

  const lines = [...story.querySelectorAll("h2 text")];
  const spoken = story.querySelector("h2 span");
  const headlines = [
    lines.map((line) => line.textContent),
    ["Sidebar", "refuses to", "comment!"],
    ["Fragment", "returns", "alone!"],
    ["Sources say", "nobody", "refreshed!"],
  ];
  let edition = 0;
  button.addEventListener("click", () => {
    edition = (edition + 1) % headlines.length;
    const next = headlines[edition];
    lines.forEach((line, i) => {
      line.textContent = next[i];
    });
    spoken.textContent = next.join(" ");
  });
  button.hidden = false;
})();
