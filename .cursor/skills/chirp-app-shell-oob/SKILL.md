---
name: chirp-app-shell-oob
description: Build an application-owned Kida shell with explicit Chirp outlet and OOB targets.
---

# Chirp shell and out-of-band updates

Use the generated shell and the [shell guide](../../../site/content/docs/build-apps/ui-extensions/app-shell.md). Declare the outlet explicitly. Use a single `main` around `page-content`. Register each OOB region with its actual target id and keep the outer wrapper outside the swap.

Check a normal GET, a boosted link, back navigation and a plain form POST. Keep CSRF inputs, keyboard focus, title replacement and the `chirp-shell-actions` target intact. Compare response shape and inheritance in Chirp DevTools with `Ctrl+Shift+D`.
