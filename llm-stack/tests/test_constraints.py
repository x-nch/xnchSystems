from xnch_llm.config import Constraints
from xnch_llm.daemon.constraints import ConstraintChecker


def test_mutex_detects_conflict_across_running_and_starting():
    checker = ConstraintChecker(Constraints(mutex=[["uitars", "wan21-14b"]]))
    assert checker.mutex_conflicts(running={"uitars"}, starting={"wan21-14b"}) == [
        ("uitars", "wan21-14b")
    ]


def test_mutex_ok_when_one_unloaded():
    checker = ConstraintChecker(Constraints(mutex=[["uitars", "wan21-14b"]]))
    assert checker.mutex_conflicts(running=set(), starting={"wan21-14b"}) == []


def test_gen_limit():
    checker = ConstraintChecker(Constraints(max_concurrent_gen=1))
    assert checker.gen_conflicts(running_gen=1, starting_gen=1) is True
    assert checker.gen_conflicts(running_gen=0, starting_gen=1) is False
