# Gossip for Chirp

Gossip uses the Docs layout for navigation, search and reading tools. Vanilla provides the base palette. The local pack owns the header and artwork. The cover is printed in black and pink. The documentation, search and installation guide honor the reader’s appearance setting.

The first headline and all guide links work without JavaScript. The homepage script cycles through local headlines and updates a single accessible heading. No application server runs on GitHub Pages. Follow the linked search tutorial for the live Chirp route and named template block.

Edit the stories in `scripts/scoop.js` and the first headline in `templates/views/home.html`. Keep the visible lines and spoken headline together. The illustration is an original generated halftone portrait. Anton and Bodoni Moda are self-hosted Latin subsets from Fontsource. Their SIL Open Font Licenses ship beside the fonts.

Use the Furatena version pinned in the Pages workflow. From the repository root, run `fura --app-root site serve`. Check keyboard activation, the headline announcement, search, the guide link and both reader modes. For the deployed path, run `fura --app-root site build --full --base-path /chirp --base-url https://lbliii.github.io/chirp` and run `site/verify_pages.py` as in the workflow.

## Product and use-case pages

Edit the walkthroughs under `site/content/product/` and `site/content/use-cases/`. The two navigation groups in `site/docs.yaml` feed the menus, homepage and related links. Register new slugs in the same file’s view overrides, add the guide link in `templates/partials/story_actions.html` and include the route in `site/verify_pages.py`.

The menu uses native disclosures. Check keyboard focus, Escape, touch links and the no-script fallback on the homepage, a walkthrough and a docs page. The homepage comparison is illustrative and works with native radio controls.
