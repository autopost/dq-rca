from random import Random

from dq_rca.generator.params import resolve


def test_literals_pass_through() -> None:
    assert resolve({"field": "amount", "factor": 100}, Random(0)) == {
        "field": "amount",
        "factor": 100,
    }


def test_random_specs_are_resolved_within_bounds() -> None:
    spec = {
        "column": {"choice": ["a", "b"]},
        "at": {"randint": [28, 33]},
        "rate": {"uniform": [0.1, 0.2]},
        "nested": [{"choice": ["x"]}],
    }
    value = resolve(spec, Random(7))

    assert value["column"] in {"a", "b"}
    assert 28 <= value["at"] <= 33
    assert 0.1 <= value["rate"] <= 0.2
    assert value["nested"] == ["x"]


def test_resolution_is_deterministic_per_seed() -> None:
    spec = {"at": {"randint": [0, 1_000_000]}}
    assert resolve(spec, Random("s:1")) == resolve(spec, Random("s:1"))
    assert resolve(spec, Random("s:1")) != resolve(spec, Random("s:2"))
