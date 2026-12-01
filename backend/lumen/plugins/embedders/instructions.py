"""Query instructions per embedding model (DESIGN §8.6).

Harrier and Qwen3-Embedding expect a short instruction in front of questions, never
in front of documents; bge-m3 and hosted models take none. A wrong prefix quietly
lowers search quality, so this one function decides it for every embedder.
"""

from __future__ import annotations

# Lower-case pieces of model names, as used on Hugging Face and in Ollama.
QWEN_STYLE = ("qwen3-embedding",)  # official format: "Instruct: {task}\nQuery:{question}"
HARRIER_STYLE = ("harrier",)  # model card format: "Instruct: {task}\nQuery: {question}"


def query_prefix(model: str, instruction: str) -> str:
    """The text to put before a question for this model ("" when it takes none)."""
    name = model.lower()
    if not instruction:
        return ""
    if any(piece in name for piece in QWEN_STYLE):
        return f"Instruct: {instruction}\nQuery:"
    if any(piece in name for piece in HARRIER_STYLE):
        return f"Instruct: {instruction}\nQuery: "
    return ""
