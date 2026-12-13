from ..config import Constraints


class ConstraintChecker:
    def __init__(self, constraints: Constraints) -> None:
        self._constraints = constraints

    def mutex_conflicts(self, running: set[str], starting: set[str]) -> list[tuple[str, str]]:
        loaded = running | starting
        conflicts: list[tuple[str, str]] = []
        for pair in self._constraints.mutex:
            if len(pair) != 2:
                continue
            a, b = pair
            if a in loaded and b in loaded:
                conflicts.append((a, b))
        return conflicts

    def gen_conflicts(self, running_gen: int, starting_gen: int) -> bool:
        return running_gen + starting_gen > self._constraints.max_concurrent_gen
