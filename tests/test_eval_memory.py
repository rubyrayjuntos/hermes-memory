import re

import pytest
from scripts.eval_memory import _validate_eval_dsn


def test_eval_memory_refuses_port_5450_even_with_eval_database_name():
    with pytest.raises(SystemExit, match="port 5450"):
        _validate_eval_dsn("postgres://hermes@127.0.0.1:5450/hermes_memory_eval")
    with pytest.raises(SystemExit, match="port 5450"):
        _validate_eval_dsn("host=127.0.0.1 port=5450 dbname=hermes_memory_eval")


def test_eval_memory_requires_an_eval_database():
    with pytest.raises(SystemExit, match="must name"):
        _validate_eval_dsn("postgres://hermes@127.0.0.1:5453/hermes_memory")


def test_eval_memory_allows_a_named_eval_database_on_another_port():
    _validate_eval_dsn("postgres://hermes@127.0.0.1:5453/hermes_memory_eval")


def test_eval_memory_accepts_eval_as_a_segment_in_longmemeval_500():
    # The historical `_eval\\b` pattern rejects this name because "_" is a
    # word character. Acceptance is the segment test, not that pattern.
    name = "hermes_memory_eval_longmemeval_500"
    assert re.search(r"_eval\b", name) is None
    try:
        _validate_eval_dsn(f"postgres://hermes@127.0.0.1:5453/{name}")
    except SystemExit as exc:
        pytest.fail(f"legal eval name was refused: {exc}")


def test_eval_memory_accepts_v102_eval_database():
    _validate_eval_dsn(
        "postgres://hermes@127.0.0.1:5453/hermes_memory_eval_lme500_v102"
    )


def test_eval_memory_refuses_installed_database_and_port_5452():
    with pytest.raises(SystemExit, match="hermes_memory_installed"):
        _validate_eval_dsn(
            "postgres://hermes@127.0.0.1:5453/hermes_memory_installed"
        )
    with pytest.raises(SystemExit, match="port 5452"):
        _validate_eval_dsn(
            "postgres://hermes@127.0.0.1:5452/hermes_memory_eval_longmemeval_500"
        )
    with pytest.raises(SystemExit, match="port 5452"):
        _validate_eval_dsn(
            "host=127.0.0.1 port=5452 dbname=hermes_memory_eval_lme500_v102"
        )


def test_eval_memory_still_allows_release_gate_on_a_non_forbidden_port():
    _validate_eval_dsn("postgres://hermes@127.0.0.1:5453/hermes_release_gate_x")
