"""Using Memzia as LangChain memory.

Requires the langchain extra:  pip install "memzia[langchain]"
Run with a real key set:  OPENAI_API_KEY=sk-...  python examples/langchain_example.py
"""

from __future__ import annotations

import os

from memzia import Memzia
from memzia.integrations.langchain_memory import MemziaMemory


def main() -> None:
    memzia = Memzia(llm_api_key=os.environ["OPENAI_API_KEY"], db_path="./langchain_example.db")
    memory = MemziaMemory(memzia=memzia, user_id="lc_user", memory_key="history")

    # Simulate two chain turns. save_context stores the human input via remember().
    memory.save_context(
        {"input": "My name is Dana and I work in the Berlin office."},
        {"output": "Nice to meet you, Dana."},
    )
    memory.save_context(
        {"input": "I moved to the Munich office last week."},
        {"output": "Got it, updating that."},
    )

    # load_memory_variables injects only active memory as context.
    variables = memory.load_memory_variables({"input": "which office am I in?"})
    print("injected context:\n" + variables["history"])


if __name__ == "__main__":
    main()
