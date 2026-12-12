# LLM backend interface

Project Akira talks to language-model implementations through
`ai.llm_backend.LLMBackend`.

The interface keeps conversation and Discord independent of the inference server. LM Studio is implemented by `ai.lm_studio_backend.LMStudioBackend`; the
OpenAI-compatible transport remains available for other external servers, and
`ai.llama_cpp_backend.LlamaCppBackend` owns a local llama-server process without
changing conversation callers.

The built-in backends share the layered prompt builder. [Prompt preview](memory.md#prompt-preview) inspects the default chat backend. Separate Discord sessions and arbitrary custom implementations do not expose their last prompt through this page.

## Required contract

A backend provides:

- `info` — stable ID, display name, and whether Akira manages its process
- `ask(prompt)` — generate one reply
- `reset_short_term_memory()` — clear the active model conversation
- `load_short_term_history(turns)` — restore saved user/assistant turns
- `set_system_prompt(prompt)` — update the active companion prompt
- `close()` — release clients or managed processes

Backends are structurally typed. Third-party implementations do not need to
inherit from a Project Akira base class, but they must provide every protocol
member.

## Factory boundary

Call `ai.llm.create_llm_backend()` instead of constructing a transport
directly. The factory selects `LMStudioBackend` for `lm_studio`, preserves the
OpenAI-compatible implementation for `openai_compatible`, and selects
`LlamaCppBackend` for `llama_cpp`.

`ConversationService.from_default_components()` and
`ConversationService.from_text_components()` also accept an optional
`llm_backend=` argument. This makes custom backends testable without importing
OpenAI, LM Studio, CUDA, microphone, or TTS components.
