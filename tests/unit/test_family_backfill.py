"""Tests for specodex.family_backfill — cross-family shared-field fill."""

from __future__ import annotations

from specodex.family_backfill import (
    SHARED_FIELDS_BY_TYPE,
    backfill_shared_fields,
)
from specodex.models.motor import Motor


def _make_motor(**kwargs) -> Motor:
    defaults = {
        "product_type": "motor",
        "product_name": "Test Motor",
        "manufacturer": "TestCorp",
        "product_family": "T-Series",
    }
    defaults.update(kwargs)
    return Motor(**defaults)


class TestSingletonFamily:
    def test_singleton_family_passes_through(self):
        m = _make_motor(part_number="T-100", ip_rating=None)
        result, summary = backfill_shared_fields([m])
        assert len(result) == 1
        assert result[0].ip_rating is None
        assert summary.fields_filled == 0
        assert summary.skipped_singleton_families == 1


class TestConsensusFill:
    def test_fills_null_when_siblings_agree(self):
        m_filled = _make_motor(part_number="T-100", ip_rating=65)
        m_null = _make_motor(part_number="T-200", ip_rating=None)
        result, summary = backfill_shared_fields([m_filled, m_null])
        by_part = {p.part_number: p for p in result}
        assert by_part["T-100"].ip_rating == 65
        assert by_part["T-200"].ip_rating == 65
        assert summary.fields_filled == 1
        assert summary.fills_by_field["ip_rating"] == 1

    def test_fills_multiple_nulls_from_one_filled_sibling(self):
        # One variant has the spec, three don't — all three get filled.
        m_filled = _make_motor(part_number="T-1", ip_rating=54)
        nulls = [_make_motor(part_number=f"T-{i}") for i in (2, 3, 4)]
        result, summary = backfill_shared_fields([m_filled, *nulls])
        assert all(p.ip_rating == 54 for p in result)
        assert summary.fields_filled == 3
        assert summary.products_touched == 3


class TestNonOverwrite:
    def test_does_not_overwrite_existing_value(self):
        # Two motors, both have ip_rating but different values. Neither
        # is null — backfill must not touch either.
        m_a = _make_motor(part_number="T-100", ip_rating=54)
        m_b = _make_motor(part_number="T-200", ip_rating=65)
        result, summary = backfill_shared_fields([m_a, m_b])
        by_part = {p.part_number: p for p in result}
        assert by_part["T-100"].ip_rating == 54
        assert by_part["T-200"].ip_rating == 65
        # No nulls existed to fill, so fields_filled stays zero — but
        # the disagreement is a conflict the next-null fill would care about.
        assert summary.fields_filled == 0


class TestConflictBlocksFill:
    def test_conflicting_siblings_leave_null_in_place(self):
        # Siblings disagree (54 vs 65); a third sibling has null.
        # The strict-consensus rule says: don't fill, log conflict.
        m_a = _make_motor(part_number="T-100", ip_rating=54)
        m_b = _make_motor(part_number="T-200", ip_rating=65)
        m_null = _make_motor(part_number="T-300", ip_rating=None)
        result, summary = backfill_shared_fields([m_a, m_b, m_null])
        by_part = {p.part_number: p for p in result}
        assert by_part["T-300"].ip_rating is None
        assert summary.fields_filled == 0
        assert summary.conflicts_by_field["ip_rating"] == 1


class TestAllowlistEnforced:
    def test_non_allowlisted_field_is_not_filled(self):
        # rated_current is per-variant — not in the motor allowlist.
        # Even if one sibling has it and another doesn't, do not propagate.
        m_with = _make_motor(
            part_number="T-100",
            rated_current={"value": 10, "unit": "A"},
        )
        m_without = _make_motor(part_number="T-200")
        result, summary = backfill_shared_fields([m_with, m_without])
        by_part = {p.part_number: p for p in result}
        assert by_part["T-100"].rated_current is not None
        assert by_part["T-200"].rated_current is None
        assert "rated_current" not in SHARED_FIELDS_BY_TYPE["motor"]

    def test_part_number_never_propagates(self):
        # Even if asked explicitly, NEVER_BACKFILL fields stay null.
        m_with = _make_motor(part_number="T-100")
        m_without = _make_motor(part_number=None)
        result, summary = backfill_shared_fields(
            [m_with, m_without],
            allowlist=frozenset({"part_number"}),
        )
        by_part = {(p.part_number or "MISSING"): p for p in result}
        assert by_part["MISSING"].part_number is None


class TestFamilyGrouping:
    def test_different_families_do_not_share(self):
        a = _make_motor(part_number="A-1", product_family="A-Series", ip_rating=54)
        b = _make_motor(part_number="B-1", product_family="B-Series", ip_rating=None)
        result, _ = backfill_shared_fields([a, b])
        by_part = {p.part_number: p for p in result}
        assert by_part["A-1"].ip_rating == 54
        assert by_part["B-1"].ip_rating is None

    def test_different_manufacturers_do_not_share(self):
        a = _make_motor(part_number="A-1", manufacturer="Acme", ip_rating=54)
        b = _make_motor(part_number="B-1", manufacturer="Beta", ip_rating=None)
        result, _ = backfill_shared_fields([a, b])
        by_part = {p.part_number: p for p in result}
        assert by_part["B-1"].ip_rating is None

    def test_missing_family_excludes_product_from_groups(self):
        m_in = _make_motor(part_number="T-1", ip_rating=65)
        m_in2 = _make_motor(part_number="T-2")
        # product_family missing — should not get filled, even though
        # a sibling in the same manufacturer has the value.
        m_unfamilied = _make_motor(part_number="T-3", product_family=None)
        result, summary = backfill_shared_fields([m_in, m_in2, m_unfamilied])
        by_part = {p.part_number: p for p in result}
        assert by_part["T-2"].ip_rating == 65
        assert by_part["T-3"].ip_rating is None


class TestStructuredFieldEquality:
    def test_warranty_value_unit_consensus(self):
        # warranty is a ValueUnit — equality must work on the Pydantic model.
        m_a = _make_motor(part_number="T-1", warranty={"value": 2, "unit": "years"})
        m_b = _make_motor(part_number="T-2")
        result, summary = backfill_shared_fields([m_a, m_b])
        by_part = {p.part_number: p for p in result}
        assert by_part["T-2"].warranty is not None
        assert by_part["T-2"].warranty.value == 2
        assert by_part["T-2"].warranty.unit == "years"

    def test_warranty_conflict_blocks_fill(self):
        m_a = _make_motor(part_number="T-1", warranty={"value": 2, "unit": "years"})
        m_b = _make_motor(part_number="T-2", warranty={"value": 5, "unit": "years"})
        m_null = _make_motor(part_number="T-3")
        result, summary = backfill_shared_fields([m_a, m_b, m_null])
        by_part = {p.part_number: p for p in result}
        assert by_part["T-3"].warranty is None
        assert summary.conflicts_by_field["warranty"] == 1


class TestEmptyInput:
    def test_empty_list_returns_empty(self):
        result, summary = backfill_shared_fields([])
        assert result == []
        assert summary.fields_filled == 0
        assert summary.families_seen == 0
