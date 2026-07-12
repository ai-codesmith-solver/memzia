"""A tiny personal-assistant loop showing remember + recall + compose.

Run with a real key set:  OPENAI_API_KEY=sk-...  python examples/personal_assistant.py
"""

from __future__ import annotations

import os

from memzia import Memzia


def main() -> None:
    memzia = Memzia(
        llm_api_key=os.environ["OPENAI_API_KEY"], db_path="./personal_assistant.db"
    )
    user = "assistant_user"

    # Teach the assistant a few durable facts.
    facts = [
        "I'm vegetarian.",
        "I'm allergic to peanuts.",
        "I usually cook dinner around 7pm.",
    ]
    for fact in facts:
        memzia.remember(fact, user_id=user)

    # Ask a question; compose() answers using only active memory, most-recent-first.
    answer = memzia.compose("Can you suggest a quick dinner idea for me?", user_id=user)
    print("assistant:", answer)

    # Correct a fact; the old one is superseded and won't be used again.
    memzia.remember("I'm no longer vegetarian — I eat chicken now.", user_id=user)
    print("\nafter correction:")
    print("assistant:", memzia.compose("What can I eat?", user_id=user))


if __name__ == "__main__":
    main()
