"""Property tests for unit canonicalisation on LinearActuator / ElectricCylinder.

These fields eat Gemini output and legacy DynamoDB rows. Contract, for ANY
input to a canonicalised field:

1. Constructing the product never raises because of the field.
2. The field is None or carries exactly the field's canonical unit
   (length/lead → mm, speed → mm/s, LinearActuator acceleration → m/s²).
3. For a finite value in an accepted alias, the result is value × factor
   (to 6 significant figures).
4. Re-validating the canonical output is a fixed point (rows written by
   this code reload unchanged — the migration depends on this).
5. For a fixed alias the conversion is monotonic (non-decreasing) in value.
"""

from __future__ import annotations

import logging
import math

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from specodex.models.electric_cylinder import ElectricCylinder
from specodex.models.linear_actuator import LinearActuator

LENGTH_ALIASES = {
    "mm": 1.0,
    "m": 1000.0,
    "cm": 10.0,
    "in": 25.4,
    "inch": 25.4,
    "ft": 304.8,
    "μm": 0.001,
    "µm": 0.001,
    "um": 0.001,
}
LEAD_ALIASES = {"mm": 1.0, "mm/rev": 1.0, "in": 25.4, "in/rev": 25.4}
SPEED_ALIASES = {
    "mm/s": 1.0,
    "mm/sec": 1.0,
    "cm/s": 10.0,
    "m/s": 1000.0,
    "m/sec": 1000.0,
    "m/min": 1000.0 / 60.0,
    "in/s": 25.4,
    "in/sec": 25.4,
    "ips": 25.4,
    "mm/min": 1.0 / 60.0,
    "in/min": 25.4 / 60.0,
    "ft/min": 304.8 / 60.0,
    "fpm": 304.8 / 60.0,
}
ACCEL_ALIASES = {
    "m/s²": 1.0,
    "m/s2": 1.0,
    "m/s^2": 1.0,
    "mm/s²": 0.001,
    "mm/s2": 0.001,
    "mm/s^2": 0.001,
    "G": 9.80665,
    "g": 9.80665,
    "m/sec²": 1.0,
    "m/sec2": 1.0,
    "mm/sec²": 0.001,
    "mm/sec2": 0.001,
    "in/s²": 0.0254,
    "in/s2": 0.0254,
    "in/sec²": 0.0254,
}

# (model, field, aliases, canonical unit)
SURFACES = (
    [
        (LinearActuator, f, LENGTH_ALIASES, "mm")
        for f in (
            "stroke",
            "min_stroke",
            "stroke_increment",
            "positioning_repeatability",
            "screw_diameter",
        )
    ]
    + [
        (ElectricCylinder, f, LENGTH_ALIASES, "mm")
        for f in (
            "stroke",
            "min_stroke",
            "stroke_increment",
            "positioning_repeatability",
            "backlash",
        )
    ]
    + [
        (LinearActuator, "lead_screw_pitch", LEAD_ALIASES, "mm"),
        (ElectricCylinder, "lead_screw_pitch", LEAD_ALIASES, "mm"),
        (LinearActuator, "max_linear_speed", SPEED_ALIASES, "mm/s"),
        (ElectricCylinder, "max_linear_speed", SPEED_ALIASES, "mm/s"),
        (LinearActuator, "max_acceleration", ACCEL_ALIASES, "m/s²"),
    ]
)
SURFACE_IDS = [f"{c.__name__}.{f}" for c, f, _, _ in SURFACES]

# Finite and bounded so value × factor stays finite; zero and negatives in.
FINITE = st.floats(min_value=-1e9, max_value=1e9, allow_nan=False, allow_infinity=False)

HOSTILE_UNIT = st.one_of(
    st.text(max_size=12),
    st.sampled_from(
        [
            "RPM",
            "rpm",
            "N",
            "kg",
            "Nm",
            "inches",
            "mm/s/s",
            "arcmin",
            "°C",
            "%",
            "\x00",
            "in\n",
            "‮",
            "m/s²²",
            "MM",
        ]
    ),
)
HOSTILE_VALUE = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(10**30), max_value=10**30),
    st.floats(),  # NaN, ±inf, subnormals, huge
    st.text(max_size=12),
)
HOSTILE_RAW = st.one_of(
    st.none(),
    st.text(max_size=24),
    st.builds(lambda v, u: {"value": v, "unit": u}, HOSTILE_VALUE, HOSTILE_UNIT),
    st.builds(
        lambda lo, hi, u: {"min": lo, "max": hi, "unit": u},
        HOSTILE_VALUE,
        HOSTILE_VALUE,
        HOSTILE_UNIT,
    ),
    st.dictionaries(st.text(max_size=5), HOSTILE_VALUE, max_size=3),
    st.lists(HOSTILE_VALUE, max_size=3),
    st.integers(),
    st.floats(),
)


@pytest.fixture(autouse=True)
def _silence_validation_logs():
    logging.disable(logging.WARNING)
    yield
    logging.disable(logging.NOTSET)


def _build(cls, field: str, raw):
    return getattr(cls(product_name="X", manufacturer="Acme", **{field: raw}), field)


def _sig6(x: float) -> float:
    """6 significant figures, never coarser than 1 canonical unit."""
    if x == 0 or not math.isfinite(x):
        return x
    return round(x, max(0, 5 - math.floor(math.log10(abs(x)))))


@pytest.mark.unit
@pytest.mark.parametrize("cls,field,aliases,canon", SURFACES, ids=SURFACE_IDS)
class TestCanonicalUnitProperties:
    @settings(max_examples=200, suppress_health_check=[HealthCheck.too_slow])
    @given(raw=HOSTILE_RAW)
    def test_never_raises_and_unit_is_canonical(
        self, cls, field, aliases, canon, raw
    ) -> None:
        out = _build(cls, field, raw)
        assert out is None or out.unit == canon, f"{raw!r} -> {out!r}"

    @settings(max_examples=200)
    @given(data=st.data(), value=FINITE)
    def test_conversion_factor(self, cls, field, aliases, canon, data, value) -> None:
        alias = data.draw(st.sampled_from(sorted(aliases)))
        out = _build(cls, field, {"value": value, "unit": alias})
        assert out is not None, f"{value} {alias} -> None"
        assert out.unit == canon
        expected = value * aliases[alias]
        assert out.value == pytest.approx(expected, rel=1e-5, abs=1e-9), (
            f"{value} {alias} -> {out.value} {out.unit}, expected ~{expected}"
        )

    @settings(max_examples=200)
    @given(data=st.data(), value=FINITE)
    def test_revalidation_is_fixed_point(
        self, cls, field, aliases, canon, data, value
    ) -> None:
        alias = data.draw(st.sampled_from(sorted(aliases)))
        out = _build(cls, field, {"value": value, "unit": alias})
        assert out is not None
        again = _build(cls, field, {"value": out.value, "unit": canon})
        assert again is not None
        assert (again.value, again.unit) == (out.value, out.unit), (
            f"{value} {alias} -> {out!r} -> {again!r}"
        )

    @settings(max_examples=200)
    @given(data=st.data(), a=FINITE, b=FINITE)
    def test_monotonic_in_value(self, cls, field, aliases, canon, data, a, b) -> None:
        alias = data.draw(st.sampled_from(sorted(aliases)))
        lo, hi = sorted((a, b))
        out_lo = _build(cls, field, {"value": lo, "unit": alias})
        out_hi = _build(cls, field, {"value": hi, "unit": alias})
        assert out_lo is not None and out_hi is not None
        assert out_lo.value <= out_hi.value, (
            f"{lo} {alias} -> {out_lo.value}, {hi} {alias} -> {out_hi.value}"
        )


@pytest.mark.unit
class TestRoundingProperty:
    @settings(max_examples=200)
    @given(value=st.floats(min_value=1e-6, max_value=1e9))
    def test_inch_to_mm_rounding_rule(self, value) -> None:
        out = _build(LinearActuator, "stroke", {"value": value, "unit": "in"})
        assert out is not None
        assert out.value == pytest.approx(_sig6(value * 25.4), rel=1e-12)


@pytest.mark.unit
class TestLinearActuatorBacklashProperty:
    @settings(max_examples=200)
    @given(raw=HOSTILE_RAW)
    def test_never_raises(self, raw) -> None:
        _build(LinearActuator, "backlash", raw)

    @settings(max_examples=200)
    @given(value=FINITE, alias=st.sampled_from(sorted(LENGTH_ALIASES)))
    def test_length_converts_to_mm(self, value, alias) -> None:
        out = _build(LinearActuator, "backlash", {"value": value, "unit": alias})
        assert out is not None and out.unit == "mm"
        assert out.value == pytest.approx(
            value * LENGTH_ALIASES[alias], rel=1e-5, abs=1e-9
        )


@pytest.mark.unit
class TestWhitelistProperties:
    @settings(max_examples=200)
    @given(raw=HOSTILE_RAW)
    def test_noise_level_is_decibels_or_none(self, raw) -> None:
        out = _build(ElectricCylinder, "noise_level", raw)
        assert out is None or out.unit in {"dB", "dBA", "dB(A)", "dB (A)", "dBa"}, (
            f"{raw!r} -> {out!r}"
        )

    @settings(max_examples=200)
    @given(raw=HOSTILE_RAW)
    def test_humidity_is_percent_or_none(self, raw) -> None:
        out = _build(LinearActuator, "operating_humidity_range", raw)
        assert out is None or out.unit in {"%", "%RH", "% RH", "%rh"}, (
            f"{raw!r} -> {out!r}"
        )

    @settings(max_examples=200)
    @given(raw=HOSTILE_RAW)
    def test_service_life_never_mass_force_torque(self, raw) -> None:
        out = _build(ElectricCylinder, "service_life", raw)
        assert out is None or out.unit not in {
            "kg",
            "lb",
            "N",
            "kN",
            "lbf",
            "Nm",
            "N-m",
            "lb-in",
        }, f"{raw!r} -> {out!r}"
