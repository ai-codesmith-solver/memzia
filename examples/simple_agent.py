"""Framework-free Memzia usage.

Run with a real key set:  OPENAI_API_KEY=sk-...  python examples/simple_agent.py
"""

from __future__ import annotations

import os

from memzia import Memzia


def main() -> None:
    memzia = Memzia(llm_api_key=os.environ["OPENAI_API_KEY"], db_path="./simple_agent.db")
    user = "demo_user"

    # Store a preference, then correct it.
    memzia.remember("I like my summaries in bullet points.", user_id=user)
    result = memzia.remember("Actually, I prefer summaries as short paragraphs.", user_id=user)
    print("second remember superseded:", result["superseded"])

    # Recall returns only the current, active preference.
    for item in memzia.recall("how should summaries be formatted?", user_id=user):
        print("recall:", item["content"])

    # Forget it entirely; it becomes unretrievable.
    memzia.forget(user_id=user, query="summary formatting preference")
    print("after forget:", memzia.recall("summary formatting", user_id=user))


if __name__ == "__main__":
    main()
