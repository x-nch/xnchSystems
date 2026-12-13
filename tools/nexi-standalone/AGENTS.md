# Nexi — Agent Guidelines

## Project Overview

Nexi is a sovereign cognitive infrastructure designed for 40+ year durability. It consists of:
- **nexi.py** — CLI/REPL entry point
- **core/memory.py** — MemoryVault storage layer (JSONL + FAISS)
- **core/context.py** — ContextBuilder injection layer

---

## Build / Run Commands

```bash
# Run single query
python nexi.py "your question"

# Run REPL
python nexi.py --repl

# Run tests
python test_memory.py
```

There is no formal test framework (no pytest). Tests are simple scripts.

**Running a single test:** Just run the test file directly — no test runner needed.

---

## Code Style Guidelines

### Imports
- Standard library first, then third-party
- Absolute imports (e.g., `from core.memory import ...`)
- No wildcards (`from x import *`)

### Formatting
- 4 spaces per indent level
- Maximum line length: 100 characters
- Blank lines: 2 between top-level definitions, 1 between functions
- Use f-strings for string formatting

### Types
- Use type hints for function signatures (see `core/context.py` for reference)
- Common types: `str`, `int`, `list`, `Optional[Type]`

### Naming
- **Functions/variables**: snake_case (`store_memory`, `memory_dir`)
- **Classes**: PascalCase (`MemoryVault`, `ContextBuilder`)
- **Constants**: UPPER_SNAKE_CASE (`MODEL`, `OLLAMA_URL`)
- **Private methods**: prefix with underscore (`_load_or_initialize`)

### Error Handling
- Use exceptions for unexpected errors
- Keep error messages concise
- Avoid bare `except:` — catch specific exceptions

### Comments
- No comments unless explaining non-obvious logic
- Prefer self-documenting code

---

## Architectural Constraints

1. **Stability over speed** — Never sacrifice durability for performance
2. **No cloud dependencies** — All data stays local
3. **JSONL is canonical** — FAISS index must be rebuildable from JSONL
4. **No schema changes** — Memory schema must not change without migration plan
5. **Separation of concerns**:
   - MemoryVault = storage layer
   - ContextBuilder = injection layer
   - nexi.py = interaction layer
6. **REPL must remain lightweight** — No heavy dependencies in REPL path

---

## Modification Rules

- **DO NOT** modify `core/memory.py` schema
- **DO NOT** introduce new dependencies without approval
- **DO NOT** refactor unrelated files
- **DO** show patch diff only unless explicitly asked
- **DO** keep changes minimal and surgical
- **DO** preserve backward compatibility

When modifying nexi.py:
- Commands must match exactly (no fuzzy matching)
- Memory storage guards should be minimal
- Identity classification uses: "I am", "I'm", "My", "I prefer", "I use"

---

## Long-Term Goals

Nexi must remain:
- Hardware-agnostic
- Migratable across decades
- Deterministic in prompt structure
- Modular and replaceable
