---
title: Chirp | Python web framework
description: A visitor opening a URL gets the full page. Typing a query updates only the results. Both responses come from the same template.
layout: home
---

**Alpha · Python 3.14+**

```bash
pip install bengal-chirp
```

Start with two files, a Python route and an HTML template.
[Build the live search example](/docs/get-started/search/) to compare the full page
with the response to an htmx request. Type **ap** and the list narrows to apple and
apricot. The form stays in place.

A route returns `Page("search.html", "results", items=matches, query=query)`.
Chirp uses the named block for a narrow update. The application owns its HTML
and CSS. Existing integrations can keep their explicitly configured components.

## Continue

- [Build the search page](/docs/get-started/search/)
- [Explore typed returns](/docs/about/core-concepts/return-values/)
- [Browse the documentation](/docs/)
- [How Chirp works](https://github.com/lbliii/chirp/blob/main/docs/architecture-guide.md)
