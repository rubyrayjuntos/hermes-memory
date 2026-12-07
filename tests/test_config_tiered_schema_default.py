"""The setup schema must advertise the same tiered_injection default as the dataclass.

Spec 8 gate G8 passed on 2026-11-25 and the dataclass default became True. The
setup schema kept saying False, so a setup UI showed the opposite of the code.
"""
from __future__ import annotations

from hermes_memory.config import CONFIG_SCHEMA_FIELDS, HybridAgeConfig


def _field(key):
    return next(f for f in CONFIG_SCHEMA_FIELDS if f["key"] == key)


def test_tiered_injection_schema_default_matches_the_dataclass_default():
    assert HybridAgeConfig().tiered_injection is True
    assert _field("tiered_injection")["default"] is HybridAgeConfig().tiered_injection


def test_tiered_injection_schema_description_no_longer_says_off_until_g8():
    assert "Off until Gate G8" not in _field("tiered_injection")["description"]
