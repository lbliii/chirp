# LLM Playground

Compare two Ollama models side by side with the same prompt. Each card renders
its response as Markdown while the model generates it.

## Run

```bash
pip install chirp[ai,markdown] chirp-ui
ollama pull llama3.2
ollama pull mistral
ollama serve            # in another terminal

PYTHONPATH=src python examples/chirpui/llm_playground/app.py
```

Open http://127.0.0.1:8000, choose two models, and submit a prompt with **Compare**.

## How streaming works

- Chirp manages htmx 4.0.2 and its native SSE extension. `use_chirp_ui()` supplies
  the managed Alpine scripts and the ChirpUI component runtime for the theme toggle.
- `POST /ask` swaps in two cards. Each uses `hx-sse:connect` to open its own
  stream and `hx-target` to update only its response body. Each HTML fragment
  contains the Markdown rendered from that model's accumulated tokens.
- At EOF, Chirp emits `done` and the matching `hx-sse:close="done"` closes that
  connection. A blank prompt returns a prompt message without opening streams.
