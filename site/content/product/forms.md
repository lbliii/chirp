---
title: "Save the good parts."
description: "Someone submits a task without a title. Show the error beside the field and keep the description they already wrote."
layout: page
type: doc
weight: 20
---

## Describe the submission in Python

In a task editor, require a short title and allow a longer description. Declare those rules alongside the data your handler expects.

```python
from dataclasses import dataclass
from typing import Annotated
from chirp.validation import required, max_length

@dataclass(frozen=True, slots=True)
class TaskForm:
    title: Annotated[str, required, max_length(100)]
    description: str = ""
```

## Separate correction from saving

In the POST handler, bind the submitted values and name the form block that will show any errors.

```python
result = await form_or_errors(request, TaskForm, "tasks.html", "task_form")
if isinstance(result, ValidationError):
    return result
```

On invalid input, the 422 response can render the raw values and field errors together. Make sure the browser swaps validation responses and that each message is associated with its input. On success, the handler receives a typed task and decides how to save it.

## Test the second attempt

Submit a blank title with a description. Verify that nothing was saved, the description survived and the error is visible. Correct the title, resubmit and check that exactly one task appears.

[Build a form](/docs/get-started/first-fragment-app/) · [Work through a shared board](/use-cases/board/)
