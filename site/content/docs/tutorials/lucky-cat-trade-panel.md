---
title: "Migrate the Lucky Cat trade form to a Chirp task panel"
description: "Preserve the POST URL, CSRF field, validation message and out-of-band target when replacing the retired panel."
draft: false
weight: 12
lang: en
type: doc
category: tutorial
nav_title: "Lucky Cat trade panel migration"
---

This example was retired with ChirpUI. [Plume](https://github.com/lbliii/plume) is the replacement for those screens. [Read the original source](https://github.com/lbliii/chirp/tree/5f6b934128fd359867d5d0f6fcc10917bc469ef6/examples/chirpui/lucky_cat) if you maintain an existing copy.

Start with the task form in `examples/standalone/kanban`. Preserve the POST URL, CSRF field, validation message and OOB target when replacing an existing panel.

See [[docs/build-apps/ui-extensions/chirp-ui|Migrate from ChirpUI to Plume]] and [[docs/tutorials/full-application-journey|Full application journey]].
