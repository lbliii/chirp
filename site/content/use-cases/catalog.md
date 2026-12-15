---
title: "Find the right listing."
description: "A shopper wants to narrow a long catalog and send someone the results. Give them a URL that works on its own and a list that responds as they type."
layout: page
type: doc
weight: 10
---

## Start with a shareable result

Run the [two-file search app](/docs/get-started/search/). Visit `/search?q=ap` in a new tab. The input contains the query, and the list shows apple and apricot. A normal GET form gives visitors the same path with JavaScript off.

## Keep the input in place

Let htmx submit the form after a short pause in typing. Target just the results and keep the label and input outside that target. The handler returns a [page or fragment](/product/pages/) from one template.

Try `zz` and then `ap`. Even the empty state needs the same list ID, or the next search will have nowhere to land. Mark the result region as live so assistive technology can announce the update.

## Check the link you send

The tutorial supports direct query URLs. For a production catalog where people copy the address bar as they type, configure htmx to replace the current URL with the submitted query. Open the copied link in a clean tab and compare the list. Include active filters and the page number in the query too.

[Inspect both HTTP responses](/docs/get-started/search/#inspect-the-response) · [Test rendered HTML](/docs/quality/testing/assertions/)
