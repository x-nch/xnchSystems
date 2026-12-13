#!/usr/bin/env python3

import sys
import json
import requests
from core.memory import MemoryVault
from core.context import ContextBuilder

MODEL = "qwen2.5:7b"
OLLAMA_URL = "http://localhost:11434/api/generate"

SYSTEM_DIRECTIVE = """SYSTEM DIRECTIVE ===
You are Nexi.
Respond with high precision.
No conversational filler.
No encouragement phrases.
No generic assistance offers.
Answer directly and minimally unless user explicitly requests detail.

=== CONTEXT ===
"""


def should_store_memory(query):
    q = query.lower()
    if q.startswith("what is my"):
        return False
    if q.startswith("explain"):
        return False
    if q.startswith(":"):
        return False
    if q in ("hello", "hi"):
        return False
    return True


def get_memory_category(query):
    q = query.lower()
    if "i am" in q or "i'm" in q or " my " in q or q.startswith("my ") or "i prefer" in q or "i use" in q:
        return "identity"
    return None


def run_repl():
    vault = MemoryVault()
    builder = ContextBuilder(vault=vault)

    debug_enabled = False

    while True:
        try:
            query = input("You: ").strip()
            if not query:
                continue
            if query.lower() in ("exit", "quit"):
                print("Goodbye!")
                break

            if query == ":debug on":
                debug_enabled = True
                print("Debug mode enabled")
                continue
            if query == ":debug off":
                debug_enabled = False
                print("Debug mode disabled")
                continue

            if query == ":memory":
                entries = vault.get_all_entries()
                for i, entry in enumerate(entries):
                    print(f"[{i+1}] {entry.get('timestamp', 'unknown')}")
                    print(f"    User: {entry.get('user', '')}")
                    print(f"    Nexi: {entry.get('response', '')}")
                continue

            if query.startswith(":memory last ") and len(query.split()) == 3 and query.split()[2].isdigit():
                try:
                    n = int(query.split()[2])
                    entries = vault.get_all_entries()
                    for i, entry in enumerate(entries[-n:]):
                        print(f"[{i+1}] {entry.get('timestamp', 'unknown')}")
                        print(f"    User: {entry.get('user', '')}")
                        print(f"    Nexi: {entry.get('response', '')}")
                except ValueError:
                    print("Usage: :memory last N")
                continue

            context_block = builder.build(query)

            if debug_enabled:
                print("\n--- DEBUG CONTEXT ---")
                print(context_block)
                print("---------------------\n")

            prompt = f"""{SYSTEM_DIRECTIVE}
{context_block}
User: {query}
Nexi:
"""

            response = requests.post(
                OLLAMA_URL,
                json={"model": MODEL, "prompt": prompt, "stream": False}
            )

            result = response.json()["response"].strip()

            print("\nNexi: " + result + "\n")

            if should_store_memory(query):
                category = get_memory_category(query)
                if category:
                    vault.store_memory(query, result, category=category)
                else:
                    vault.store_memory(query, result)

        except KeyboardInterrupt:
            print("\nGoodbye!")
            break


def main():
    if "--repl" in sys.argv:
        run_repl()
        return

    if len(sys.argv) < 2:
        print("Usage: nexi \"your question\"")
        print("       nexi --repl")
        return

    query = " ".join(sys.argv[1:])

    vault = MemoryVault()
    builder = ContextBuilder(vault=vault)
    context_block = builder.build(query)

    prompt = f"""{SYSTEM_DIRECTIVE}
{context_block}
User: {query}
Nexi:
"""

    response = requests.post(
        OLLAMA_URL,
        json={"model": MODEL, "prompt": prompt, "stream": False}
    )

    result = response.json()["response"].strip()

    print("\n" + result + "\n")

    if should_store_memory(query):
        category = get_memory_category(query)
        if category:
            vault.store_memory(query, result, category=category)
        else:
            vault.store_memory(query, result)


if __name__ == "__main__":
    main()
