"""Boundary tests for specodex/quality.py.

Existing `test_quality.py` covers the happy paths. This file focuses on the
cliffs: exactly-at-threshold records, all-None records, records where the
part_number string is itself a placeholder.
"""

from __future__ import annotations

import math
from typing import Any, Type

import pytest

from specodex.models.electric_cylinder import ElectricCylinder
from specodex.models.linear_actuator import LinearActuator
from specodex.models.motor import Motor
from specodex.models.product import ProductBase
from specodex.quality import (
    DEFAULT_MIN_QUALITY,
    filter_products,
    score_product,
    spec_fields_for_model,
)


# Motor ValueUnit fields paired with a unit in their family so the typed
# Pydantic aliases (Voltage / Current / Power / ...) accept the value.
# "1;W" was fine when every field was untyped ValueUnit; after the
# per-quantity narrowing a mismatched unit gets rejected and the field
# stays None — so each entry here must be unit-correct.
_VALUE_UNIT_FIELDS: list[tuple[str, str]] = [
    ("rated_speed", "1;rpm"),
    ("max_speed", "1;rpm"),
    ("rated_torque", "1;Nm"),
    ("peak_torque", "1;Nm"),
    ("rated_power", "1;W"),
    ("rated_current", "1;A"),
    ("peak_current", "1;A"),
    ("voltage_constant", "1;V/krpm"),
    ("torque_constant", "1;Nm/A"),
    ("resistance", "1;Ω"),
    ("inductance", "1;mH"),
    ("rotor_inertia", "1;kg·cm²"),
    ("weight", "1;kg"),
    ("msrp", "1;USD"),
    ("warranty", "1;years"),
]


def _motor(**specs) -> Motor:
    """Build a Motor with just the supplied spec fields populated."""
    return Motor(manufacturer="Acme", product_name="test", **specs)


def _fill_n_spec_fields(n: int) -> dict:
    """Return kwargs that populate exactly `n` ValueUnit spec fields."""
    return {name: value for name, value in _VALUE_UNIT_FIELDS[:n]}


class TestBoundary:
    def test_at_or_above_threshold_passes(self) -> None:
        """A record at or above min_quality must PASS (score >= threshold)."""
        total = len(spec_fields_for_model(Motor))
        # Fill enough fields to comfortably exceed the threshold.
        target = min(len(_VALUE_UNIT_FIELDS), int(total * DEFAULT_MIN_QUALITY) + 2)
        m = _motor(**_fill_n_spec_fields(target))
        score, *_ = score_product(m)
        assert score >= DEFAULT_MIN_QUALITY
        passed, rejected = filter_products([m])
        assert len(passed) == 1 and len(rejected) == 0

    def test_just_below_threshold_rejects(self) -> None:
        total = len(spec_fields_for_model(Motor))
        # Fill one field less than threshold demands, floor at 0.
        target = max(0, int(total * DEFAULT_MIN_QUALITY) - 1)
        m = _motor(**_fill_n_spec_fields(target))
        score, *_ = score_product(m)
        assert score < DEFAULT_MIN_QUALITY
        passed, rejected = filter_products([m])
        assert len(rejected) == 1

    def test_all_none_rejects_unless_threshold_is_zero(self) -> None:
        m = _motor()
        passed, rejected = filter_products([m])
        # DEFAULT_MIN_QUALITY > 0 today, so this must reject.
        assert DEFAULT_MIN_QUALITY > 0
        assert len(rejected) == 1

    def test_custom_threshold_zero_passes_everything(self) -> None:
        m = _motor()
        passed, rejected = filter_products([m], min_quality=0.0)
        assert len(passed) == 1
        assert len(rejected) == 0


class TestScore:
    def test_score_returns_score_filled_total_missing(self) -> None:
        m = _motor(rated_power="100;W")
        score, filled, total, missing = score_product(m)
        assert 0.0 < score < 1.0
        assert filled >= 1
        assert total == len(spec_fields_for_model(Motor))
        assert "rated_power" not in missing

    def test_meta_fields_do_not_count_toward_score(self) -> None:
        """manufacturer + product_name are set on every motor; if they counted,
        an all-None spec record would score >0. Verify they don't."""
        m = _motor()
        score, filled, total, missing = score_product(m)
        assert filled == 0


class TestPlaceholderPartNumbers:
    """Placeholder strings in `part_number` are now coerced to None at the
    ProductBase validator layer, so quality scoring sees them as missing.
    This is the fix for the latent bug documented in todo/fundamental-flaws.md."""

    @pytest.mark.parametrize("placeholder", ["N/A", "TBD", "-", "None", "null"])
    def test_placeholder_part_number_is_coerced_to_none(self, placeholder: str) -> None:
        m = _motor(part_number=placeholder)
        assert m.part_number is None

    @pytest.mark.parametrize("placeholder", ["N/A", "TBD", "-", "None", "null"])
    def test_placeholder_part_number_does_not_affect_quality(
        self, placeholder: str
    ) -> None:
        m = _motor(part_number=placeholder)
        score, filled, total, missing = score_product(m)
        # Placeholder part_number coerced to None → part_number is a meta-field
        # anyway, so filled count from specs alone is 0.
        assert filled == 0


class TestFilterProducts:
    def test_empty_list_returns_empty_pairs(self) -> None:
        passed, rejected = filter_products([])
        assert passed == []
        assert rejected == []

    def test_mixed_quality_partitions_correctly(self) -> None:
        high = _motor(**_fill_n_spec_fields(len(_VALUE_UNIT_FIELDS)))
        low = _motor()
        passed, rejected = filter_products([high, low])
        assert high in passed
        assert low in rejected


# ---------------------------------------------------------------------------
# Stroke-range refinements (min_stroke, stroke_increment) are not scored
# ---------------------------------------------------------------------------
#
# PR #540 added `min_stroke` and `stroke_increment` to LinearActuator and
# ElectricCylinder. They refine `stroke` (the max), few catalogs print them,
# and rows ingested before #540 never carry them. They must not move the
# quality score at all — not the denominator, not the numerator — so a row
# that cleared the 25% gate before #540 still clears it, and a row that
# failed still fails. Regression: a Thomson ElectricCylinder row
# ('PPA90-18B65') was rejected after #540 purely because the spec-field
# count grew.

_STROKE_REFINEMENTS = ("min_stroke", "stroke_increment")

# Unit-correct seeds for real (non-refinement) spec fields, so the typed
# aliases accept every value and each entry fills exactly one spec field.
_LA_SEED: list[tuple[str, Any]] = [
    ("part_number", "LA-1"),
    ("series", "S1"),
    ("stroke", "500;mm"),
    ("max_work_load", "10;kg"),
    ("max_push_force", "100;N"),
    ("holding_force", "50;N"),
    ("dynamic_load_rating", "1000;N"),
    ("static_load_rating", "2000;N"),
    ("max_linear_speed", "500;mm/s"),
    ("positioning_repeatability", "0.01;mm"),
    ("backlash", "0.05;mm"),
    ("lead_screw_pitch", "10;mm"),
    ("screw_diameter", "12;mm"),
    ("rated_current", "2;A"),
    ("rated_power", "200;W"),
    ("weight", "1;kg"),
    ("ip_rating", 54),
]
_EC_SEED: list[tuple[str, Any]] = [
    ("part_number", "EC-1"),
    ("series", "S1"),
    ("stroke", "500;mm"),
    ("max_push_force", "1000;N"),
    ("max_pull_force", "900;N"),
    ("continuous_force", "500;N"),
    ("max_linear_speed", "300;mm/s"),
    ("positioning_repeatability", "0.02;mm"),
    ("rated_current", "3;A"),
    ("peak_current", "6;A"),
    ("rated_power", "400;W"),
    ("lead_screw_pitch", "5;mm"),
    ("backlash", "0.1;mm"),
    ("max_radial_load", "100;N"),
    ("max_axial_load", "2000;N"),
    ("weight", "2;kg"),
    ("ip_rating", 65),
]
_STROKE_CASES = [
    pytest.param(LinearActuator, _LA_SEED, id="linear_actuator"),
    pytest.param(ElectricCylinder, _EC_SEED, id="electric_cylinder"),
]


def _stroke_row(
    cls: Type[ProductBase], seed: list[tuple[str, Any]], n: int, **extra: Any
) -> ProductBase:
    kwargs: dict[str, Any] = dict(seed[:n])
    kwargs.update(extra)
    return cls(manufacturer="Acme", product_name="test", **kwargs)


def _baseline_total(cls: Type[ProductBase]) -> int:
    """Spec-field count as if the two refinements did not exist (pre-#540)."""
    return len([f for f in spec_fields_for_model(cls) if f not in _STROKE_REFINEMENTS])


def _at_threshold(cls: Type[ProductBase]) -> int:
    """Smallest filled count that clears DEFAULT_MIN_QUALITY at the baseline."""
    return math.ceil(_baseline_total(cls) * DEFAULT_MIN_QUALITY)


@pytest.mark.unit
class TestStrokeRefinementsNotScored:
    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    def test_spec_fields_exclude_refinements(self, cls: Type[ProductBase]) -> None:
        fields = spec_fields_for_model(cls)
        for name in _STROKE_REFINEMENTS:
            assert name not in fields, f"{cls.__name__}: {name} is scored: {fields}"

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    def test_max_stroke_still_scored(self, cls: Type[ProductBase]) -> None:
        # Over-exclusion guard: `stroke` is a real datasheet spec.
        assert "stroke" in spec_fields_for_model(cls)

    @pytest.mark.parametrize(("cls", "seed"), _STROKE_CASES)
    def test_seed_fills_one_field_each(
        self, cls: Type[ProductBase], seed: list[tuple[str, Any]]
    ) -> None:
        # Fixture sanity: if a seed value stopped validating, the boundary
        # tests below would be measuring the wrong count.
        _, filled, _, _ = score_product(_stroke_row(cls, seed, len(seed)))
        assert filled == len(seed)

    @pytest.mark.parametrize(("cls", "seed"), _STROKE_CASES)
    @pytest.mark.parametrize(
        "refinements",
        [
            pytest.param({"min_stroke": "50;mm"}, id="min_only"),
            pytest.param({"stroke_increment": "25;mm"}, id="increment_only"),
            pytest.param(
                {"min_stroke": "50;mm", "stroke_increment": "25;mm"}, id="both"
            ),
        ],
    )
    @pytest.mark.parametrize("n", [0, 1, 7, 9, 17])
    def test_score_identical_with_or_without_refinements(
        self,
        cls: Type[ProductBase],
        seed: list[tuple[str, Any]],
        refinements: dict,
        n: int,
    ) -> None:
        bare = score_product(_stroke_row(cls, seed, n))
        refined = score_product(_stroke_row(cls, seed, n, **refinements))
        assert refined[:3] == bare[:3], (
            f"{cls.__name__} n={n}: bare (score, filled, total)={bare[:3]} "
            f"refined={refined[:3]}"
        )
        for name in _STROKE_REFINEMENTS:
            assert name not in refined[3]
            assert name not in bare[3]

    @pytest.mark.parametrize(("cls", "seed"), _STROKE_CASES)
    def test_row_at_pre_540_threshold_passes(
        self, cls: Type[ProductBase], seed: list[tuple[str, Any]]
    ) -> None:
        n = _at_threshold(cls)
        row = _stroke_row(cls, seed, n)
        score, filled, total, _ = score_product(row)
        passed, rejected = filter_products([row], min_quality=0.25)
        assert (len(passed), len(rejected)) == (1, 0), (
            f"{cls.__name__}: {filled}/{total} = {score:.4f} rejected; "
            f"baseline total {_baseline_total(cls)}"
        )

    def test_linear_actuator_exactly_at_threshold(self) -> None:
        # The exact cliff: LinearActuator's baseline divides by 4, so the
        # at-threshold row scores exactly 0.25 and must pass (>=).
        n = _at_threshold(LinearActuator)
        assert n == _baseline_total(LinearActuator) * DEFAULT_MIN_QUALITY
        row = _stroke_row(LinearActuator, _LA_SEED, n)
        score, filled, total, _ = score_product(row)
        assert score == 0.25, f"{filled}/{total}"
        assert filter_products([row], min_quality=0.25)[0] == [row]

    @pytest.mark.parametrize(("cls", "seed"), _STROKE_CASES)
    def test_row_at_threshold_with_refinements_passes(
        self, cls: Type[ProductBase], seed: list[tuple[str, Any]]
    ) -> None:
        row = _stroke_row(
            cls, seed, _at_threshold(cls), min_stroke="50;mm", stroke_increment="25;mm"
        )
        passed, _ = filter_products([row], min_quality=0.25)
        assert passed == [row], str(score_product(row)[:3])

    @pytest.mark.parametrize(("cls", "seed"), _STROKE_CASES)
    def test_row_below_threshold_rejected_even_with_refinements(
        self, cls: Type[ProductBase], seed: list[tuple[str, Any]]
    ) -> None:
        # Numerator side: the refinements must not lift a sub-threshold row
        # over the gate.
        row = _stroke_row(
            cls,
            seed,
            _at_threshold(cls) - 1,
            min_stroke="50;mm",
            stroke_increment="25;mm",
        )
        passed, rejected = filter_products([row], min_quality=0.25)
        assert rejected == [row], str(score_product(row)[:3])

    def test_thomson_regression_shape(self) -> None:
        # The observed row: a Thomson ElectricCylinder with 7 real spec
        # fields and no stroke refinements. Its score must use the baseline
        # denominator, unaffected by the #540 fields.
        row = _stroke_row(ElectricCylinder, _EC_SEED, 7, part_number="PPA90-18B65")
        score, filled, total, _ = score_product(row)
        assert (filled, total) == (7, _baseline_total(ElectricCylinder))
        assert score == 7 / _baseline_total(ElectricCylinder)
