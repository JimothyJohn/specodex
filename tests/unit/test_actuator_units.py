"""Canonical units on LinearActuator and ElectricCylinder spec fields.

The frontend filters read the bare number, so every unit-bearing field on
these two types must come out of validation in one canonical unit:

- length fields                  → mm
- lead_screw_pitch               → mm (per revolution)
- max_linear_speed               → mm/s
- LinearActuator max_acceleration → m/s²

Conversions round to 6 significant figures (3 in → 76.2 mm exactly). A unit
the field cannot hold (speed in RPM, humidity in N, noise in Nm, service
life in kg) validates to None instead of leaking a wrong number into a
filter.
"""

from __future__ import annotations

import logging
import math

import pytest

from specodex.models.electric_cylinder import ElectricCylinder
from specodex.models.linear_actuator import LinearActuator

LA_LENGTH_FIELDS = [
    "stroke",
    "min_stroke",
    "stroke_increment",
    "positioning_repeatability",
    "screw_diameter",
]
EC_LENGTH_FIELDS = [
    "stroke",
    "min_stroke",
    "stroke_increment",
    "positioning_repeatability",
    "backlash",
]
LENGTH_CASES = [
    # (input unit, input value, expected mm)
    ("mm", 50, 50.0),
    ("m", 1.5, 1500.0),
    ("cm", 7, 70.0),
    ("in", 3, 76.2),
    ("inch", 3, 76.2),
    ("ft", 1, 304.8),
    ("μm", 5, 0.005),  # U+03BC Greek mu
    ("µm", 5, 0.005),  # U+00B5 micro sign
    ("um", 5, 0.005),
]

MODELS = {"linear_actuator": LinearActuator, "electric_cylinder": ElectricCylinder}


def _build(cls, field: str, raw):
    return getattr(cls(product_name="X", manufacturer="Acme", **{field: raw}), field)


def _assert_vu(out, value: float, unit: str) -> None:
    assert out is not None, f"expected {value} {unit}, got None"
    assert out.unit == unit, f"unit {out.unit!r} != {unit!r} (value {out.value})"
    assert out.value == pytest.approx(value, rel=1e-9, abs=1e-12)


@pytest.fixture(autouse=True)
def _silence_validation_logs():
    logging.disable(logging.WARNING)
    yield
    logging.disable(logging.NOTSET)


# ---------------------------------------------------------------- length


@pytest.mark.unit
class TestLengthFields:
    @pytest.mark.parametrize("field", LA_LENGTH_FIELDS)
    @pytest.mark.parametrize("unit,value,expected", LENGTH_CASES)
    def test_linear_actuator_length_to_mm(self, field, unit, value, expected) -> None:
        out = _build(LinearActuator, field, {"value": value, "unit": unit})
        _assert_vu(out, expected, "mm")

    @pytest.mark.parametrize("field", EC_LENGTH_FIELDS)
    @pytest.mark.parametrize("unit,value,expected", LENGTH_CASES)
    def test_electric_cylinder_length_to_mm(self, field, unit, value, expected) -> None:
        out = _build(ElectricCylinder, field, {"value": value, "unit": unit})
        _assert_vu(out, expected, "mm")

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    def test_string_input_converts(self, cls) -> None:
        _assert_vu(_build(cls, "stroke", "3 in"), 76.2, "mm")

    def test_three_inches_is_exactly_76_2(self) -> None:
        # 3 * 25.4 is 76.19999999999999 in binary floating point; the
        # 6-significant-figure rounding must land on the literal 76.2.
        out = _build(LinearActuator, "stroke", {"value": 3, "unit": "in"})
        assert out is not None and out.value == 76.2

    @pytest.mark.parametrize(
        "value,expected",
        [
            (1.23456789, 31.358),  # 31.3580244 -> 6 significant figures
            (39371, 1000023.0),  # 1000023.4: never coarser than 1 mm
            (123456.789, 3135802.0),  # 3135802.48 -> whole mm
            (0.0123456789, 0.31358),  # 0.313580244 -> 6 significant figures
        ],
    )
    def test_rounding_six_sig_figs_never_coarser_than_one_unit(
        self, value, expected
    ) -> None:
        # Amended rounding contract (2026-12-15): 6 significant figures, but
        # never coarser than 1 unit of the canonical unit.
        out = _build(LinearActuator, "stroke", {"value": value, "unit": "in"})
        assert out is not None and out.value == expected, out

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    def test_whitespace_around_unit_tolerated(self, cls) -> None:
        _assert_vu(_build(cls, "stroke", {"value": 3, "unit": "  in "}), 76.2, "mm")

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    @pytest.mark.parametrize("unit", ["N", "kg"])
    def test_non_length_unit_is_none(self, cls, unit) -> None:
        assert _build(cls, "stroke", {"value": 3, "unit": unit}) is None

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    def test_canonical_value_unchanged(self, cls) -> None:
        out = _build(cls, "stroke", {"value": 123.456, "unit": "mm"})
        assert out is not None and (out.value, out.unit) == (123.456, "mm")

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    def test_none_stays_none(self, cls) -> None:
        assert _build(cls, "stroke", None) is None

    @pytest.mark.parametrize("value,expected", [(-3, -76.2), (0, 0.0)])
    def test_negative_and_zero_convert(self, value, expected) -> None:
        out = _build(LinearActuator, "stroke", {"value": value, "unit": "in"})
        _assert_vu(out, expected, "mm")


@pytest.mark.unit
class TestEcBacklashIsLength:
    def test_inch_backlash_to_mm(self) -> None:
        out = _build(ElectricCylinder, "backlash", {"value": 0.01, "unit": "in"})
        _assert_vu(out, 0.254, "mm")


@pytest.mark.unit
class TestLinearActuatorBacklash:
    @pytest.mark.parametrize("unit,value,expected", LENGTH_CASES)
    def test_length_backlash_to_mm(self, unit, value, expected) -> None:
        out = _build(LinearActuator, "backlash", {"value": value, "unit": unit})
        _assert_vu(out, expected, "mm")

    def test_arcmin_passes_through(self) -> None:
        out = _build(LinearActuator, "backlash", {"value": 3, "unit": "arcmin"})
        _assert_vu(out, 3.0, "arcmin")


# ---------------------------------------------------------------- lead


@pytest.mark.unit
class TestLeadScrewPitch:
    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    @pytest.mark.parametrize(
        "unit,value,expected",
        [
            ("mm", 5, 5.0),
            ("mm/rev", 10, 10.0),
            ("in", 0.2, 5.08),
            ("in/rev", 0.2, 5.08),
        ],
    )
    def test_to_mm(self, cls, unit, value, expected) -> None:
        out = _build(cls, "lead_screw_pitch", {"value": value, "unit": unit})
        _assert_vu(out, expected, "mm")

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    def test_string_input(self, cls) -> None:
        _assert_vu(_build(cls, "lead_screw_pitch", "0.2 in/rev"), 5.08, "mm")

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    @pytest.mark.parametrize("unit", ["rpm", "N"])
    def test_other_units_are_none(self, cls, unit) -> None:
        assert _build(cls, "lead_screw_pitch", {"value": 5, "unit": unit}) is None


# ---------------------------------------------------------------- speed


SPEED_CASES = [
    ("mm/s", 250, 250.0),
    ("mm/sec", 100, 100.0),
    ("cm/s", 5, 50.0),
    ("m/s", 1.2, 1200.0),
    ("m/sec", 2, 2000.0),
    ("m/min", 1, 16.6667),  # 1000/60 rounded to 6 significant figures
    ("m/min", 6, 100.0),
    ("in/s", 2, 50.8),
    ("in/sec", 2, 50.8),
    ("ips", 2, 50.8),
    ("mm/min", 600, 10.0),
    ("in/min", 60, 25.4),
    ("ft/min", 60, 304.8),
    ("fpm", 1, 5.08),
]


@pytest.mark.unit
class TestMaxLinearSpeed:
    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    @pytest.mark.parametrize("unit,value,expected", SPEED_CASES)
    def test_to_mm_per_s(self, cls, unit, value, expected) -> None:
        out = _build(cls, "max_linear_speed", {"value": value, "unit": unit})
        _assert_vu(out, expected, "mm/s")

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    def test_string_input(self, cls) -> None:
        _assert_vu(_build(cls, "max_linear_speed", "100 mm/sec"), 100.0, "mm/s")

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    @pytest.mark.parametrize("unit", ["RPM", "rpm", "N", "mm", "kg"])
    def test_non_speed_unit_is_none(self, cls, unit) -> None:
        assert _build(cls, "max_linear_speed", {"value": 3000, "unit": unit}) is None


# ---------------------------------------------------------------- accel


@pytest.mark.unit
class TestMaxAcceleration:
    @pytest.mark.parametrize(
        "unit,value,expected",
        [
            ("m/s²", 9.8, 9.8),
            ("m/s2", 3, 3.0),
            ("m/s^2", 3, 3.0),
            ("mm/s²", 5000, 5.0),
            ("mm/s2", 1000, 1.0),
            ("mm/s^2", 2500, 2.5),
            ("G", 1, 9.80665),
            ("g", 2, 19.6133),
            ("m/sec²", 3, 3.0),
            ("m/sec2", 3, 3.0),
            ("mm/sec²", 5000, 5.0),
            ("mm/sec2", 2500, 2.5),
            ("in/s²", 100, 2.54),
            ("in/s2", 100, 2.54),
            ("in/sec²", 100, 2.54),
        ],
    )
    def test_to_m_per_s2(self, unit, value, expected) -> None:
        out = _build(LinearActuator, "max_acceleration", {"value": value, "unit": unit})
        _assert_vu(out, expected, "m/s²")

    def test_one_g_is_exact(self) -> None:
        out = _build(LinearActuator, "max_acceleration", "1 G")
        assert out is not None and (out.value, out.unit) == (9.80665, "m/s²")

    @pytest.mark.parametrize("unit", ["N", "mm/s", "rpm", "kg"])
    def test_other_units_are_none(self, unit) -> None:
        out = _build(LinearActuator, "max_acceleration", {"value": 3, "unit": unit})
        assert out is None


# ---------------------------------------------------------------- whitelists


@pytest.mark.unit
class TestNoiseLevel:
    @pytest.mark.parametrize("unit", ["dB", "dBA", "dB(A)", "dB (A)", "dBa"])
    def test_decibels_kept(self, unit) -> None:
        out = _build(ElectricCylinder, "noise_level", {"value": 60, "unit": unit})
        _assert_vu(out, 60.0, unit)

    @pytest.mark.parametrize("unit", ["mm", "Nm", "kg"])
    def test_other_units_dropped(self, unit) -> None:
        assert (
            _build(ElectricCylinder, "noise_level", {"value": 60, "unit": unit}) is None
        )


@pytest.mark.unit
class TestHumidity:
    @pytest.mark.parametrize("unit", ["%", "%RH", "% RH", "%rh"])
    def test_percent_kept(self, unit) -> None:
        out = _build(
            LinearActuator, "operating_humidity_range", {"value": 85, "unit": unit}
        )
        _assert_vu(out, 85.0, unit)

    @pytest.mark.parametrize("unit", ["N", "mm", "°C"])
    def test_other_units_dropped(self, unit) -> None:
        out = _build(
            LinearActuator, "operating_humidity_range", {"value": 85, "unit": unit}
        )
        assert out is None


@pytest.mark.unit
class TestServiceLife:
    @pytest.mark.parametrize(
        "unit", ["kg", "lb", "N", "kN", "lbf", "Nm", "N-m", "lb-in"]
    )
    def test_mass_force_torque_dropped(self, unit) -> None:
        out = _build(ElectricCylinder, "service_life", {"value": 5000, "unit": unit})
        assert out is None

    @pytest.mark.parametrize("unit", ["hours", "cycles", "km", "million welds"])
    def test_life_units_unchanged(self, unit) -> None:
        out = _build(ElectricCylinder, "service_life", {"value": 5000, "unit": unit})
        _assert_vu(out, 5000.0, unit)


# ---------------------------------------------------------------- unchanged


@pytest.mark.unit
class TestExistingBehaviourHolds:
    def test_torque_dash_normalised(self) -> None:
        out = _build(
            LinearActuator,
            "static_allowable_moment_pitching",
            {"value": 5, "unit": "N-m"},
        )
        _assert_vu(out, 5.0, "Nm")

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    def test_fahrenheit_range_to_celsius(self, cls) -> None:
        out = _build(cls, "operating_temp", {"min": 32, "max": 104, "unit": "F"})
        assert out is not None
        assert (out.min, out.max, out.unit) == (
            pytest.approx(0.0, abs=1e-9),
            pytest.approx(40.0),
            "°C",
        )

    @pytest.mark.parametrize("cls", [LinearActuator, ElectricCylinder])
    def test_c_to_degree_c(self, cls) -> None:
        out = _build(cls, "operating_temp", {"min": 0, "max": 40, "unit": "C"})
        assert out is not None
        assert (out.min, out.max, out.unit) == (0.0, 40.0, "°C")


# ---------------------------------------------------------------- hostile


ALL_FIELDS = [
    (LinearActuator, f)
    for f in LA_LENGTH_FIELDS
    + ["backlash", "lead_screw_pitch", "max_linear_speed", "max_acceleration"]
] + [
    (ElectricCylinder, f)
    for f in EC_LENGTH_FIELDS + ["lead_screw_pitch", "max_linear_speed"]
]


@pytest.mark.unit
class TestHostileInputs:
    @pytest.mark.parametrize("cls,field", ALL_FIELDS)
    @pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, 1e306, -1e306])
    @pytest.mark.parametrize("unit", ["in", "m", "m/s", "G", "mm"])
    def test_non_finite_and_huge_never_raise(self, cls, field, value, unit) -> None:
        # Contract: no exception escapes model construction. The field may be
        # None or keep the value; either is acceptable.
        _build(cls, field, {"value": value, "unit": unit})

    @pytest.mark.parametrize("cls,field", ALL_FIELDS)
    @pytest.mark.parametrize("unit", ["inches", "mm/s/s", "", " ", "m/s/s/s", "°", "μ"])
    def test_near_miss_units_never_raise(self, cls, field, unit) -> None:
        _build(cls, field, {"value": 3, "unit": unit})

    @pytest.mark.parametrize("cls,field", ALL_FIELDS)
    @pytest.mark.parametrize(
        "raw", ["", "in", "3", "nan in", "inf mm", "--3 in", "3 in 4 mm", "N/A"]
    )
    def test_malformed_strings_never_raise(self, cls, field, raw) -> None:
        _build(cls, field, raw)
