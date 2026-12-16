"""Tests for the structured ValueUnit / MinMaxUnit classes in models/common.py."""

from decimal import Decimal

import pytest

from specodex.models.common import (
    Current,
    CurrentRange,
    Force,
    ForceRange,
    Inductance,
    Inertia,
    Length,
    Mass,
    MinMaxUnit,
    Torque,
    Voltage,
    ValueUnit,
    VoltageRange,
    _coerce_dict_to_min_max_unit_dict,
    _coerce_dict_to_value_unit_dict,
    _coerce_ip_rating,
    _coerce_str_to_min_max_unit_dict,
    _coerce_str_to_value_unit_dict,
)
from pydantic import BaseModel
from typing import Optional


class TestValueUnit:
    """The structured ValueUnit BaseModel."""

    def test_dict_with_value_and_unit(self):
        v = ValueUnit.model_validate({"value": 100, "unit": "W"})
        assert v.value == 100.0
        assert v.unit == "W"

    def test_dict_cleans_plus_signs(self):
        v = ValueUnit.model_validate({"value": "100+", "unit": "W"})
        assert v.value == 100.0
        assert v.unit == "W"

    def test_dict_cleans_tilde(self):
        v = ValueUnit.model_validate({"value": "~50", "unit": "rpm"})
        assert v.value == 50.0
        assert v.unit == "rpm"

    def test_dict_with_min_collapses_to_value(self):
        v = ValueUnit.model_validate({"min": 10, "unit": "V"})
        assert v.value == 10.0
        assert v.unit == "V"

    def test_dict_with_min_max_collapses_to_min(self):
        v = ValueUnit.model_validate({"min": 10, "max": 50, "unit": "V"})
        assert v.value == 10.0
        assert v.unit == "V"

    def test_space_separated_string(self):
        v = ValueUnit.model_validate("100 W")
        assert v.value == 100.0
        assert v.unit == "W"

    def test_compact_string_legacy(self):
        v = ValueUnit.model_validate("100;W")
        assert v.value == 100.0
        assert v.unit == "W"

    def test_normalizes_unit(self):
        v = ValueUnit.model_validate({"value": 500, "unit": "mNm"})
        assert v.value == 0.5
        assert v.unit == "Nm"

    def test_empty_dict_rejected(self):
        with pytest.raises(Exception):
            ValueUnit.model_validate({})

    def test_unit_only_dict_rejected(self):
        with pytest.raises(Exception):
            ValueUnit.model_validate({"unit": "V"})

    def test_serialises_as_dict(self):
        v = ValueUnit(value=100, unit="W")
        assert v.model_dump() == {"value": 100.0, "unit": "W"}

    def test_scientific_notation_passes_through(self):
        """The semicolon-canary case from the original bug report."""
        v = ValueUnit.model_validate({"value": 5.5e-5, "unit": "kg·cm²"})
        assert v.value == 5.5e-5
        assert v.unit == "kg·cm²"


class TestMinMaxUnit:
    """The structured MinMaxUnit BaseModel."""

    def test_dict_with_min_max_unit(self):
        v = MinMaxUnit.model_validate({"min": 0, "max": 100, "unit": "°C"})
        assert v.min == 0.0
        assert v.max == 100.0
        assert v.unit == "°C"

    def test_dict_with_min_only(self):
        v = MinMaxUnit.model_validate({"min": -20, "unit": "°C"})
        assert v.min == -20.0
        assert v.max is None
        assert v.unit == "°C"

    def test_dict_with_value_unit_collapses(self):
        """ValueUnit shape arriving on a MinMaxUnit field becomes min-only."""
        v = MinMaxUnit.model_validate({"value": 24, "unit": "V"})
        assert v.min == 24.0
        assert v.max is None
        assert v.unit == "V"

    def test_compact_range_string(self):
        v = MinMaxUnit.model_validate("100-240;V")
        assert v.min == 100.0
        assert v.max == 240.0
        assert v.unit == "V"

    def test_to_separator_in_string(self):
        v = MinMaxUnit.model_validate("10 to 50;V")
        assert v.min == 10.0
        assert v.max == 50.0

    def test_unit_only_dict_rejected(self):
        with pytest.raises(Exception):
            MinMaxUnit.model_validate({"unit": "V"})

    def test_no_min_max_rejected(self):
        with pytest.raises(Exception):
            MinMaxUnit.model_validate({"value": None, "unit": "V"})


class TestTypedAliases:
    """Typed aliases (Voltage, Current, ...) drop wrong-family units to None."""

    class _Probe(BaseModel):
        v: Optional[ValueUnit] = None  # type: ignore[assignment]
        # Wrap typed alias inside a real model so the BeforeValidator runs.

    def test_voltage_accepts_voltage_unit(self):
        class M(BaseModel):
            v: Voltage = None

        m = M(v={"value": 100, "unit": "V"})
        assert m.v.value == 100.0
        assert m.v.unit == "V"

    def test_voltage_rejects_wrong_family(self):
        class M(BaseModel):
            v: Voltage = None

        m = M(v={"value": 100, "unit": "rpm"})
        assert m.v is None

    def test_current_accepts_mA_normalised(self):
        class M(BaseModel):
            v: Current = None

        m = M(v={"value": 500, "unit": "mA"})
        assert m.v.value == 0.5
        assert m.v.unit == "A"

    def test_voltage_range_accepts(self):
        class M(BaseModel):
            v: VoltageRange = None

        m = M(v={"min": 100, "max": 240, "unit": "V"})
        assert m.v.min == 100.0
        assert m.v.max == 240.0
        assert m.v.unit == "V"

    def test_voltage_range_rejects_wrong_family(self):
        class M(BaseModel):
            v: VoltageRange = None

        m = M(v={"min": 0, "max": 50, "unit": "°C"})
        assert m.v is None


class TestForceKgCoercion:
    """Force fields rewrite ``kg`` to ``kgf`` (catalog convention).

    Lintech and similar industrial vendors publish load capacities as
    ``703 kg`` when they mean kilogram-force, not mass. The Force
    family's ``pre_rewrite`` table coerces this BEFORE the family
    check so the existing ``kgf → N`` (×9.80665) normaliser handles
    the conversion in one pass. The rewrite is family-scoped — Mass
    fields still treat ``kg`` as canonical.
    """

    def test_force_dict_kg_coerces_to_N(self):
        class M(BaseModel):
            v: Force = None

        m = M(v={"value": 703, "unit": "kg"})
        assert m.v is not None
        assert m.v.unit == "N"
        # 703 kgf × 9.80665 = 6,892.0... N
        assert m.v.value == pytest.approx(6892.07, rel=1e-3)

    def test_force_dict_kgf_still_works(self):
        class M(BaseModel):
            v: Force = None

        m = M(v={"value": 100, "unit": "kgf"})
        assert m.v is not None
        assert m.v.unit == "N"
        assert m.v.value == pytest.approx(980.665, rel=1e-3)

    def test_force_dict_N_still_canonical(self):
        class M(BaseModel):
            v: Force = None

        m = M(v={"value": 500, "unit": "N"})
        assert m.v is not None
        assert m.v.unit == "N"
        assert m.v.value == 500.0

    def test_mass_field_kg_still_canonical(self):
        class M(BaseModel):
            v: Mass = None

        m = M(v={"value": 5, "unit": "kg"})
        assert m.v is not None
        assert m.v.unit == "kg"
        assert m.v.value == 5.0

    def test_voltage_field_rejects_kg(self):
        class M(BaseModel):
            v: Voltage = None

        m = M(v={"value": 100, "unit": "kg"})
        assert m.v is None

    def test_force_value_unit_instance_kg_rewrites(self):
        class M(BaseModel):
            v: Force = None

        vu = ValueUnit(value=50, unit="kg")
        m = M(v=vu)
        assert m.v is not None
        assert m.v.unit == "N"
        assert m.v.value == pytest.approx(490.33, rel=1e-3)

    def test_force_min_max_kg_coerces_via_kgf(self):
        class M(BaseModel):
            v: Force = None

        m = M(v={"min": 100, "max": 500, "unit": "kg"})
        assert m.v is not None
        assert m.v.unit == "N"
        # collapses to scalar = min after passing the family check
        assert m.v.value == pytest.approx(980.665, rel=1e-3)

    def test_force_range_kg_coerces_via_kgf(self):
        class M(BaseModel):
            v: ForceRange = None

        m = M(v={"min": 100, "max": 500, "unit": "kg"})
        assert m.v is not None
        assert m.v.unit == "N"
        assert m.v.min == pytest.approx(980.665, rel=1e-3)
        assert m.v.max == pytest.approx(4903.32, rel=1e-3)

    def test_force_kg_emits_warning(self, caplog):
        class M(BaseModel):
            v: Force = None

        with caplog.at_level("WARNING", logger="specodex.models.common"):
            M(v={"value": 703, "unit": "kg"})
        assert any(
            "force field" in rec.message.lower()
            and "'kg'" in rec.message
            and "'kgf'" in rec.message
            for rec in caplog.records
        )

    def test_force_kgf_emits_no_rewrite_warning(self, caplog):
        class M(BaseModel):
            v: Force = None

        with caplog.at_level("WARNING", logger="specodex.models.common"):
            M(v={"value": 100, "unit": "kgf"})
        assert not any("rewriting unit" in rec.message for rec in caplog.records)


class TestStrCoercer:
    def test_compact(self):
        assert _coerce_str_to_value_unit_dict("100;W") == {"value": 100.0, "unit": "W"}

    def test_space(self):
        assert _coerce_str_to_value_unit_dict("100 W") == {"value": 100.0, "unit": "W"}

    def test_empty_returns_none(self):
        assert _coerce_str_to_value_unit_dict("") is None

    def test_garbage_returns_none(self):
        assert _coerce_str_to_value_unit_dict("approx 5") is None


class TestDictCoercer:
    def test_value_unit(self):
        assert _coerce_dict_to_value_unit_dict({"value": 1, "unit": "V"}) == {
            "value": 1.0,
            "unit": "V",
        }

    def test_empty_returns_none(self):
        assert _coerce_dict_to_value_unit_dict({}) is None

    def test_min_max_collapses(self):
        d = _coerce_dict_to_value_unit_dict({"min": 1, "max": 5, "unit": "V"})
        assert d == {"value": 1.0, "unit": "V"}


class TestMinMaxStrCoercer:
    def test_range(self):
        assert _coerce_str_to_min_max_unit_dict("10-50;V") == {
            "min": 10.0,
            "max": 50.0,
            "unit": "V",
        }

    def test_to_separator(self):
        assert _coerce_str_to_min_max_unit_dict("10 to 50;V") == {
            "min": 10.0,
            "max": 50.0,
            "unit": "V",
        }


class TestMinMaxDictCoercer:
    def test_min_max(self):
        assert _coerce_dict_to_min_max_unit_dict({"min": 1, "max": 5, "unit": "V"}) == {
            "min": 1.0,
            "max": 5.0,
            "unit": "V",
        }

    def test_unit_only_returns_none(self):
        assert _coerce_dict_to_min_max_unit_dict({"unit": "V"}) is None


class TestCoerceIpRating:
    def test_none_passthrough(self):
        assert _coerce_ip_rating(None) is None

    def test_int_passthrough(self):
        assert _coerce_ip_rating(54) == 54

    def test_plain_digit_string(self):
        assert _coerce_ip_rating("54") == 54

    def test_ip_prefix_string(self):
        assert _coerce_ip_rating("IP54") == 54

    def test_ip_prefix_lowercase(self):
        assert _coerce_ip_rating("ip67") == 67

    def test_legacy_value_dict(self):
        assert _coerce_ip_rating({"value": 65, "unit": "IP"}) == 65

    def test_legacy_min_dict(self):
        assert _coerce_ip_rating({"min": 54, "unit": ""}) == 54

    def test_garbage_becomes_none(self):
        assert _coerce_ip_rating("unknown") is None

    def test_list_input_becomes_none(self):
        """Hypothesis-found regression: list input was returning the list
        unchanged instead of None. The docstring says "Anything else
        becomes None" but the original fall-through `return v` violated
        that contract for lists, tuples, and floats."""
        assert _coerce_ip_rating([]) is None
        assert _coerce_ip_rating([1, 2, 3]) is None

    def test_tuple_input_becomes_none(self):
        assert _coerce_ip_rating((54,)) is None

    def test_float_input_becomes_none(self):
        assert _coerce_ip_rating(54.0) is None

    def test_bool_input_becomes_none(self):
        """bool is an int subclass in Python — without an explicit check,
        ``True``/``False`` slip through ``isinstance(v, int)`` and become
        IP ratings of 1/0. Real IP ratings are two digits; treat bools
        as garbage."""
        assert _coerce_ip_rating(True) is None
        assert _coerce_ip_rating(False) is None

    def test_bare_dict_becomes_none(self):
        assert _coerce_ip_rating({"unit": "IP"}) is None

    def test_integral_decimal_from_dynamodb(self):
        assert _coerce_ip_rating(Decimal("66")) == 66
        assert _coerce_ip_rating(Decimal("20")) == 20
        assert _coerce_ip_rating(Decimal("69")) == 69

    def test_non_integral_decimal_becomes_none(self):
        assert _coerce_ip_rating(Decimal("65.5")) is None

    def test_non_finite_decimal_becomes_none(self):
        for bad in ("NaN", "sNaN", "Infinity", "-Infinity"):
            assert _coerce_ip_rating(Decimal(bad)) is None


@pytest.mark.unit
class TestLegacyCompactStringRecovery:
    """Regression (2026-07-22): 217 robot_arm rows + ~150 other rows on
    products-dev were invisible because ONE legacy compact-string field
    failed coercion and killed the whole row. Shapes below are copied
    verbatim from the failing DB rows."""

    # -- Unicode qualifiers (≤/≥) previously not stripped --
    def test_leq_qualifier_value_unit(self) -> None:
        assert _coerce_str_to_value_unit_dict("≤ 3;arc-min") == {
            "value": 3.0,
            "unit": "arc-min",
        }

    def test_leq_qualifier_no_space(self) -> None:
        got = _coerce_str_to_value_unit_dict("≤55;dB (1.000 rpm) / 65 dB (3.000 rpm)")
        assert got is not None
        assert got["value"] == 55.0

    def test_geq_qualifier(self) -> None:
        assert _coerce_str_to_value_unit_dict("≥ 20;kHz") == {
            "value": 20.0,
            "unit": "kHz",
        }

    # -- ± with degree glyph + literal "null" unit ("±180°;null") --
    def test_plus_minus_degree_null_unit_value_unit(self) -> None:
        assert _coerce_str_to_value_unit_dict("±180°;null") == {
            "value": 180.0,
            "unit": "°",
        }

    def test_plus_minus_range_min_max(self) -> None:
        assert _coerce_str_to_min_max_unit_dict("±180°;null") == {
            "min": -180.0,
            "max": 180.0,
            "unit": "°",
        }

    def test_plus_minus_plain_unit(self) -> None:
        assert _coerce_str_to_min_max_unit_dict("±0.02;mm") == {
            "min": -0.02,
            "max": 0.02,
            "unit": "mm",
        }

    # -- negative-to-positive range with glyph + null unit --
    def test_negative_range_degree_null_unit_min_max(self) -> None:
        assert _coerce_str_to_min_max_unit_dict("-90-135°;null") == {
            "min": -90.0,
            "max": 135.0,
            "unit": "°",
        }

    def test_negative_range_collapses_to_min_for_value_unit(self) -> None:
        # Matches the MinMaxUnit → ValueUnit collapse convention
        # (scalar = min when present).
        assert _coerce_str_to_value_unit_dict("-90-135°;null") == {
            "value": -90.0,
            "unit": "°",
        }

    # -- trailing parenthetical annotation on the value side --
    def test_trailing_parenthetical_stripped(self) -> None:
        assert _coerce_str_to_value_unit_dict("340 (360 option);degrees") == {
            "value": 340.0,
            "unit": "degrees",
        }

    def test_parenthetical_only_still_none(self) -> None:
        assert _coerce_str_to_value_unit_dict("(360 option);degrees") is None

    # -- slash-separated per-variant alternatives --
    def test_slash_alternatives_take_first(self) -> None:
        assert _coerce_str_to_value_unit_dict("±180 / ±165;°") == {
            "value": 180.0,
            "unit": "°",
        }

    # -- explicit + sign on the upper bound ("-160-+65;deg") --
    def test_signed_upper_bound_range(self) -> None:
        assert _coerce_str_to_min_max_unit_dict("-160-+65;deg") == {
            "min": -160.0,
            "max": 65.0,
            "unit": "deg",
        }

    def test_signed_upper_bound_collapses_for_value_unit(self) -> None:
        assert _coerce_str_to_value_unit_dict("-51-+190;deg") == {
            "value": -51.0,
            "unit": "deg",
        }

    # -- empty-first slash segment ("/-140;°") takes next parseable --
    def test_empty_first_slash_segment(self) -> None:
        assert _coerce_str_to_value_unit_dict("/-140;°") == {
            "value": -140.0,
            "unit": "°",
        }

    # -- real "null" unit with no recoverable glyph stays dead --
    def test_null_unit_without_glyph_still_none(self) -> None:
        assert _coerce_str_to_value_unit_dict("garbage;null") is None

    def test_row_level_recovery_robot_arm_joint(self) -> None:
        """The actual failing joints shape from products-dev."""
        from specodex.models.robot_arm import JointSpecs

        j = JointSpecs.model_validate(
            {
                "joint_name": "J1",
                "working_range": "±180°;null",
                "max_speed": {"value": "160", "unit": "°/s"},
            }
        )
        assert j.working_range is not None
        assert j.working_range.value == 180.0
        assert j.working_range.unit == "°"


class TestLenientGenericAliases:
    """REGRESSION — 2026-07-24: Gemini empty-object stubs killed whole rows.

    The Nidec ABLE VR planetary ingest emitted ``service_life: {}`` and
    the bare ``Optional[ValueUnit]`` field raised (``could not extract
    value+unit from {}``), killing every row on the page. Typed family
    aliases (Torque, Speed, ...) already drop unparseable input to None;
    the generic fields (service_life, backlash, noise_level, ...) had no
    such dropper. LenientValueUnit / LenientMinMaxUnit close that gap:
    a malformed optional spec degrades to None, never a dead row.
    """

    def test_gearhead_survives_empty_object_stub(self):
        from specodex.models.gearhead import Gearhead

        g = Gearhead(
            product_name="ABLE VR Series",
            manufacturer="Nidec Drive Technology",
            part_number="VRXF-B-3-3",
            service_life={},
        )
        assert g.service_life is None
        assert g.part_number == "VRXF-B-3-3"

    @pytest.mark.parametrize(
        "bad",
        [
            {},
            {"unit": "h"},
            {"value": None},
            {"value": None, "unit": None},
            "not a spec at all",
            ["20000", "h"],
            12j,
        ],
    )
    def test_lenient_value_unit_drops_garbage(self, bad):
        from specodex.models.common import LenientValueUnit

        class M(BaseModel):
            f: LenientValueUnit = None

        assert M(f=bad).f is None

    def test_lenient_value_unit_still_parses_good_input(self):
        from specodex.models.common import LenientValueUnit

        class M(BaseModel):
            f: LenientValueUnit = None

        m = M(f={"value": 20000, "unit": "h"})
        assert m.f is not None
        assert m.f.value == 20000.0
        assert m.f.unit == "h"
        m2 = M(f="15 arcmin")
        assert m2.f is not None
        assert m2.f.value == 15.0

    @pytest.mark.parametrize(
        "bad",
        [{}, {"unit": "°C"}, {"min": None, "max": None}, "garbage", 3 + 4j],
    )
    def test_lenient_min_max_unit_drops_garbage(self, bad):
        from specodex.models.common import LenientMinMaxUnit

        class M(BaseModel):
            f: LenientMinMaxUnit = None

        assert M(f=bad).f is None

    def test_lenient_min_max_unit_still_parses_good_input(self):
        from specodex.models.common import LenientMinMaxUnit

        class M(BaseModel):
            f: LenientMinMaxUnit = None

        m = M(f={"min": 35, "max": 40, "unit": "ms"})
        assert m.f is not None
        assert m.f.min == 35.0
        assert m.f.max == 40.0


class TestFlangeMountingDimensions:
    """Motor/gearhead mounting-flange geometry read off dimensional drawings."""

    def test_full_construction(self):
        from specodex.models.common import FlangeMountingDimensions

        f = FlangeMountingDimensions(
            bolt_circle_diameter={"value": 63, "unit": "mm"},
            bolt_hole_diameter={"value": 5.5, "unit": "mm"},
            bolt_hole_count=4,
            pilot_diameter={"value": 40, "unit": "mm"},
            pilot_depth={"value": 3, "unit": "mm"},
            mounting_standard="NEMA",
        )
        assert f.bolt_circle_diameter.value == 63.0
        assert f.bolt_hole_diameter.unit == "mm"
        assert f.bolt_hole_count == 4
        assert f.pilot_diameter.value == 40.0
        assert f.pilot_depth.value == 3.0
        assert f.mounting_standard == "NEMA"

    def test_all_fields_optional(self):
        from specodex.models.common import FlangeMountingDimensions

        f = FlangeMountingDimensions()
        assert f.bolt_circle_diameter is None
        assert f.mounting_standard is None

    def test_rejects_unknown_mounting_standard(self):
        from specodex.models.common import FlangeMountingDimensions

        with pytest.raises(Exception):
            FlangeMountingDimensions(mounting_standard="ANSI")

    def test_motor_carries_shaft_length_and_modification(self):
        from specodex.models.motor import Motor

        m = Motor(
            product_name="Test Motor",
            manufacturer="Acme",
            shaft_length={"value": 50, "unit": "mm"},
            shaft_modification=["keyway", "flat"],
            mounting_flange={
                "bolt_circle_diameter": {"value": 63, "unit": "mm"},
                "mounting_standard": "NEMA",
            },
        )
        assert m.shaft_length.value == 50.0
        assert m.shaft_modification == ["keyway", "flat"]
        assert m.mounting_flange.bolt_circle_diameter.value == 63.0

    def test_motor_shaft_modification_rejects_unknown_value(self):
        from specodex.models.motor import Motor

        with pytest.raises(Exception):
            Motor(
                product_name="Test Motor",
                manufacturer="Acme",
                shaft_modification=["welded"],
            )

    def test_gearhead_input_mounting_flange(self):
        from specodex.models.gearhead import Gearhead

        g = Gearhead(
            product_name="Test Gearhead",
            manufacturer="Acme",
            input_mounting_flange={
                "bolt_circle_diameter": {"value": 70, "unit": "mm"},
                "bolt_hole_count": 4,
            },
        )
        assert g.input_mounting_flange.bolt_circle_diameter.value == 70.0
        assert g.input_mounting_flange.bolt_hole_count == 4

    def test_motor_mounting_flange_defaults_to_none(self):
        from specodex.models.motor import Motor

        m = Motor(product_name="Test Motor", manufacturer="Acme")
        assert m.mounting_flange is None
        assert m.shaft_length is None
        assert m.shaft_modification is None


# ---------------------------------------------------------------------------
# MICRO SIGN (U+00B5) vs GREEK SMALL LETTER MU (U+03BC)
#
# PDFs and Gemini output almost always spell micro with the MICRO SIGN ``µ``;
# the unit tables spell it with Greek ``μ``. The two are the same unit to a
# reader, so a typed field must treat them identically: never drop the
# micro-sign spelling, and produce exactly what the Greek spelling produces.
# Superscripts in canonical units (``kg·cm²``, ``m/s²``) must survive — a
# blanket NFKC fold would turn ``²`` into ``2``.
# ---------------------------------------------------------------------------

_GREEK_MU = "μ"
_MICRO_SIGN = "µ"


def _probe(alias):
    class _M(BaseModel):
        v: alias = None

    return _M


def _as_tuple(x):
    if x is None:
        return None
    if isinstance(x, MinMaxUnit):
        return (x.min, x.max, x.unit)
    return (x.value, x.unit)


# (alias, family-unit with Greek-mu prefix)
_MICRO_PREFIXED = [
    pytest.param(Current, "μA", id="current-uA"),
    pytest.param(Torque, "μNm", id="torque-uNm"),
    pytest.param(Length, "μm", id="length-um"),
    pytest.param(Inductance, "μH", id="inductance-uH"),
]


class TestMicroSignUnits:
    def test_code_points_are_the_ones_under_test(self):
        assert _GREEK_MU == "μ" and ord(_GREEK_MU) == 0x03BC
        assert _MICRO_SIGN == "µ" and ord(_MICRO_SIGN) == 0x00B5
        assert _GREEK_MU != _MICRO_SIGN

    @pytest.mark.parametrize("alias,greek_unit", _MICRO_PREFIXED)
    def test_greek_mu_dict_is_accepted(self, alias, greek_unit):
        """Baseline: the Greek-mu spelling is accepted today."""
        M = _probe(alias)
        assert M(v={"value": 8, "unit": greek_unit}).v is not None

    @pytest.mark.parametrize("alias,greek_unit", _MICRO_PREFIXED)
    def test_micro_sign_dict_matches_greek_mu(self, alias, greek_unit):
        M = _probe(alias)
        micro_unit = greek_unit.replace(_GREEK_MU, _MICRO_SIGN)
        greek = M(v={"value": 8, "unit": greek_unit}).v
        micro = M(v={"value": 8, "unit": micro_unit}).v
        assert micro is not None, (
            f"{micro_unit!r} dropped; {greek_unit!r} gives {greek!r}"
        )
        assert _as_tuple(micro) == _as_tuple(greek)

    @pytest.mark.parametrize("alias,greek_unit", _MICRO_PREFIXED)
    def test_micro_sign_string_matches_greek_mu(self, alias, greek_unit):
        M = _probe(alias)
        micro_unit = greek_unit.replace(_GREEK_MU, _MICRO_SIGN)
        greek = M(v=f"8 {greek_unit}").v
        micro = M(v=f"8 {micro_unit}").v
        assert greek is not None
        assert micro is not None, (
            f"'8 {micro_unit}' dropped; '8 {greek_unit}' gives {greek!r}"
        )
        assert _as_tuple(micro) == _as_tuple(greek)

    def test_micro_sign_range_dict_matches_greek_mu(self):
        M = _probe(CurrentRange)
        greek = M(v={"min": 1, "max": 8, "unit": "μA"}).v
        micro = M(v={"min": 1, "max": 8, "unit": "µA"}).v
        assert greek is not None
        assert micro is not None, f"'µA' range dropped; 'μA' gives {greek!r}"
        assert _as_tuple(micro) == _as_tuple(greek)

    def test_micro_sign_range_string_matches_greek_mu(self):
        M = _probe(CurrentRange)
        greek = M(v="1-8;μA").v
        micro = M(v="1-8;µA").v
        assert greek is not None
        assert micro is not None, f"'1-8;µA' dropped; '1-8;μA' gives {greek!r}"
        assert _as_tuple(micro) == _as_tuple(greek)

    @pytest.mark.parametrize(
        "raw",
        [
            pytest.param({"value": 8, "unit": "µm"}, id="dict"),
            pytest.param("8 µm", id="string"),
        ],
    )
    def test_linear_actuator_repeatability_reported_case(self, raw):
        """The reported reproduction: LinearActuator.positioning_repeatability."""
        from specodex.models.linear_actuator import LinearActuator

        greek_raw = {"value": 8, "unit": "μm"} if isinstance(raw, dict) else "8 μm"
        greek = LinearActuator(
            product_name="x", manufacturer="y", positioning_repeatability=greek_raw
        ).positioning_repeatability
        micro = LinearActuator(
            product_name="x", manufacturer="y", positioning_repeatability=raw
        ).positioning_repeatability
        assert greek is not None
        assert micro is not None, f"{raw!r} dropped; Greek spelling gives {greek!r}"
        assert _as_tuple(micro) == _as_tuple(greek)

    # --- negative: the micro sign is not a free pass -----------------------

    @pytest.mark.parametrize(
        "alias", [Current, Torque, Length, Inductance, Voltage, Mass]
    )
    @pytest.mark.parametrize("mu", [_MICRO_SIGN, _GREEK_MU], ids=["micro", "greek"])
    def test_lone_mu_is_rejected(self, alias, mu):
        M = _probe(alias)
        assert M(v={"value": 8, "unit": mu}).v is None
        assert M(v=f"8 {mu}").v is None

    @pytest.mark.parametrize(
        "alias,unit",
        [
            pytest.param(Length, "µA", id="length-uA"),
            pytest.param(Current, "µm", id="current-um"),
            pytest.param(Torque, "µH", id="torque-uH"),
            pytest.param(Inductance, "µNm", id="inductance-uNm"),
            pytest.param(Voltage, "µV", id="voltage-uV-not-in-family"),
            pytest.param(Mass, "µg", id="mass-ug-not-in-family"),
            pytest.param(Length, "µµm", id="length-double-micro"),
            pytest.param(Length, "µμm", id="length-micro-plus-greek"),
            pytest.param(Current, "µmA", id="current-micro-milli"),
        ],
    )
    def test_micro_sign_glued_to_foreign_unit_is_rejected(self, alias, unit):
        M = _probe(alias)
        assert M(v={"value": 8, "unit": unit}).v is None
        assert M(v=f"8 {unit}").v is None

    # --- superscripts must survive -----------------------------------------

    @pytest.mark.parametrize(
        "raw,expected",
        [
            pytest.param(
                {"value": 1.5, "unit": "kg·cm²"}, (1.5, "kg·cm²"), id="dict-canonical"
            ),
            pytest.param("1.5 kg·cm²", (1.5, "kg·cm²"), id="string-canonical"),
            pytest.param(
                {"value": 1.5, "unit": "g·cm²"}, (0.0015, "kg·cm²"), id="dict-g-cm2"
            ),
        ],
    )
    def test_inertia_superscript_preserved(self, raw, expected):
        M = _probe(Inertia)
        got = M(v=raw).v
        assert got is not None
        assert got.unit == "kg·cm²"
        assert "2" not in got.unit
        assert got.value == pytest.approx(expected[0])

    @pytest.mark.parametrize(
        "raw", [{"value": 9.8, "unit": "m/s²"}, "9.8 m/s²"], ids=["dict", "string"]
    )
    def test_generic_acceleration_superscript_preserved(self, raw):
        v = ValueUnit.model_validate(raw)
        assert v.value == 9.8
        assert v.unit == "m/s²"


def _dynamo_item(product_type: str) -> dict:
    """Shape of a row as boto3 returns it: every number is a Decimal."""
    return {
        "product_id": "00000000-0000-0000-0000-000000000001",
        "product_type": product_type,
        "manufacturer": "Acme",
        "product_name": "X1",
        "part_number": "X1-100",
        "ip_rating": Decimal("66"),
        "release_year": Decimal("2024"),
    }


@pytest.mark.unit
class TestIpRatingSurvivesDynamoRoundTrip:
    """Regression: promote reads rows via the models and writes them back;
    Decimal ip_rating was silently erased (read back as None)."""

    @pytest.mark.parametrize(
        "cls_name,ptype",
        [
            ("LinearActuator", "linear_actuator"),
            ("ElectricCylinder", "electric_cylinder"),
        ],
    )
    def test_decimal_ip_rating_survives_validation_and_roundtrip(self, cls_name, ptype):
        from specodex.models.electric_cylinder import ElectricCylinder
        from specodex.models.linear_actuator import LinearActuator

        cls = {"LinearActuator": LinearActuator, "ElectricCylinder": ElectricCylinder}[
            cls_name
        ]
        first = cls.model_validate(_dynamo_item(ptype))
        assert first.ip_rating == 66

        stored = first.model_dump(by_alias=False, exclude_none=True)
        assert stored["ip_rating"] == 66
        # Simulate DynamoDB handing the number back as Decimal again.
        stored["ip_rating"] = Decimal(stored["ip_rating"])
        second = cls.model_validate(stored)
        assert second.ip_rating == 66
