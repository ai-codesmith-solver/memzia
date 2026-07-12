"""Optional recency-aware answer composition.

``compose_answer`` is a pure function that takes an already-constructed chat
client, so this module imports with no API key present.

Design of the prompt:

* The recalled memories are the user's **current, valid** context — superseded
  and tombstoned facts have already been excluded by the ledger before they ever
  reach here. The model is told to honour any relevant memory (especially stated
  preferences) and to prefer the most recent information.
* Crucially, the model must **answer the request normally when memory is thin or
  irrelevant** — exactly as an ordinary LLM call would, with no memory system.
  It must never refuse or hedge on the grounds that memory is missing, and never
  mention memory at all. (An earlier version told the model to answer "using ONLY
  the provided memories" and to "say so plainly" when the context lacked the
  answer — that made it refuse on sparse memory, which vacuously passed tone and
  forget checks. That is fixed here.)
* The anti-resurrection guarantee is preserved automatically: the model cannot
  bring back a superseded/forgotten fact it was never given. The only residual
  instruction is not to *invent* specific personal facts that were not provided.
"""

from __future__ import annotations

from typing import Any

_SYSTEM_PROMPT = (
    "You are a helpful assistant. Complete the user's request directly, fully, "
    "and in a genuinely useful way.\n"
    "You may be given some of the user's current, valid memories as optional "
    "context. Use any that are relevant to tailor your response — in particular, "
    "honour stated preferences, and prefer the most recent information.\n"
    "If no memory is relevant to this request (or none is provided), simply "
    "complete the request normally using ordinary reasoning, exactly as you would "
    "with no memory system at all. Never mention memory, and never refuse, hedge, "
    "or apologise because memory is missing, sparse, or unrelated.\n"
    "Do not invent specific personal facts about the user that are not provided; "
    "use general knowledge to fill in non-personal details. Only decline if the "
    "request itself is genuinely unsafe or impossible."
)


def _format_context(recalled: list[dict[str, Any]]) -> str:
    if not recalled:
        return "(no stored memories apply to this request — answer it normally)"
    lines = []
    for item in recalled:
        created = item.get("created_at", "")
        lines.append(f"- ({created}) {item['content']}")
    return "\n".join(lines)


def build_messages(query: str, recalled: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Build the chat messages. Exposed separately so it can be inspected/tested."""
    context = _format_context(recalled)
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"The user's current memories (optional context):\n{context}\n\n"
                f"Request: {query}"
            ),
        },
    ]


def compose_answer(
    client: Any,
    model: str,
    query: str,
    recalled: list[dict[str, Any]],
) -> str:
    """Generate an answer string from recalled (active-only) memories."""
    response = client.chat.completions.create(
        model=model,
        temperature=0,
        messages=build_messages(query, recalled),
    )
    return response.choices[0].message.content or ""
