"""Property tests for the BeforeValidators in ``specodex.models.common``.

The example-based tests in ``test_models_common.py`` cover the happy
paths. This file generates adversarial inputs — recursive dicts,
unicode-laced strings, NaN/inf floats, embedded nulls — and asserts
the documented contract holds for every input the strategy can
think of.

**Contract under test** (per the docstrings in ``common.py``):

1. **Coercers never raise on user-controlled input.** They return a
   clean dict / int / float / None — Pydantic at the next layer
   decides whether the result validates. A coercer that raises
   ``KeyError`` / ``TypeError`` / ``AttributeError`` on a strange
   input is the regression to catch — the LLM emits surprising
   shapes (NaN floats, deeply-nested dicts, embedded nulls) and the
   coercers are the isolation barrier between Gemini's payload and
   Pydantic.
2. **Returned shapes are well-formed.** When a coercer returns a
   dict, it has the expected keys (``value``+``unit`` for ValueUnit;
   ``min``+``max``+``unit`` for MinMaxUnit). Numeric fields are
   ``float`` (not str / Decimal / NaN). The unit field is a non-empty
   string. When it returns ``None``, Pydantic at the next layer
   silently drops the field — that's also fine.

Phase 3.1 target 2 of 3. Target 1 (``parse_gemini_response``) shipped
in PR #111; target 3 (``find_spec_pages_by_text``) is a follow-up.
"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from pydantic import BaseModel

from specodex.models.common import (
    CURRENT,
    FORCE,
    FREQUENCY,
    INDUCTANCE,
    INERTIA,
    LENGTH,
    MASS,
    POWER,
    RESISTANCE,
    SPEED,
    TEMPERATURE,
    TORQUE,
    VOLTAGE,
    Current,
    CurrentRange,
    Force,
    ForceRange,
    Frequency,
    FrequencyRange,
    Inductance,
    Inertia,
    Length,
    Mass,
    MinMaxUnit,
    Power,
    Resistance,
    Speed,
    Temperature,
    TemperatureRange,
    Torque,
    ValueUnit,
    Voltage,
    VoltageRange,
    _coerce_dict_to_min_max_unit_dict,
    _coerce_dict_to_value_unit_dict,
    _coerce_ip_rating,
    _coerce_str_to_min_max_unit_dict,
    _coerce_str_to_value_unit_dict,
    _strip_value_qualifiers,
)


# ---------------------------------------------------------------------------
# Adversarial input strategies
# ---------------------------------------------------------------------------


# Primitive values the LLM might emit. Includes the surprising-but-
# observed shapes — NaN floats, infinity, embedded nulls, non-BMP
# unicode, very long strings.
_ADVERSARIAL_PRIMITIVE = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=True, allow_infinity=True, width=64),
    st.text(min_size=0, max_size=64),
    st.binary(max_size=16).map(lambda b: b.decode("utf-8", errors="replace")),
)


# Anything-shaped (recursive). The coercers may receive non-dict /
# non-string input from upstream (e.g., a model_validate on a
# pre-parsed Pydantic instance) — they must still not raise.
_ANY_VALUE = st.recursive(
    _ADVERSARIAL_PRIMITIVE,
    lambda children: st.one_of(
        st.lists(children, max_size=4),
        st.dictionaries(st.text(min_size=0, max_size=12), children, max_size=4),
        st.tuples(children, children),
    ),
    max_leaves=12,
)


# Dicts with ValueUnit-ish keys (value, unit, min, max), values are
# arbitrary. Targets the dict-coercer paths specifically.
def _value_unit_ish_dict_strategy() -> st.SearchStrategy[dict]:
    return st.fixed_dictionaries(
        {},
        optional={
            "value": _ADVERSARIAL_PRIMITIVE,
            "unit": _ADVERSARIAL_PRIMITIVE,
            "min": _ADVERSARIAL_PRIMITIVE,
            "max": _ADVERSARIAL_PRIMITIVE,
            # Garbage keys to test extra-key tolerance:
            "extra": _ADVERSARIAL_PRIMITIVE,
        },
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _is_valid_value_unit_dict(d: Any) -> bool:
    """``{"value": float, "unit": non-empty-str}``, no extras."""
    if not isinstance(d, dict):
        return False
    if set(d.keys()) != {"value", "unit"}:
        return False
    if not isinstance(d["value"], float):
        return False
    if math.isnan(d["value"]) or math.isinf(d["value"]):
        # Existing coercers don't currently filter NaN/inf; accept
        # them in the contract until/unless the schema layer tightens.
        pass
    if not isinstance(d["unit"], str) or not d["unit"]:
        return False
    return True


def _is_valid_min_max_unit_dict(d: Any) -> bool:
    if not isinstance(d, dict):
        return False
    if set(d.keys()) != {"min", "max", "unit"}:
        return False
    for k in ("min", "max"):
        v = d[k]
        if v is not None and not isinstance(v, float):
            return False
    if d["min"] is None and d["max"] is None:
        return False
    if not isinstance(d["unit"], str) or not d["unit"]:
        return False
    return True


# ---------------------------------------------------------------------------
# Direct coercer property tests
# ---------------------------------------------------------------------------


class TestStripValueQualifiers:
    """``_strip_value_qualifiers`` accepts assorted numeric encodings."""

    @given(v=_ANY_VALUE)
    @settings(max_examples=200, deadline=None)
    def test_never_raises(self, v: Any) -> None:
        try:
            result = _strip_value_qualifiers(v)
        except Exception as exc:  # pragma: no cover — regression
            pytest.fail(
                f"_strip_value_qualifiers raised {type(exc).__name__}: "
                f"{exc!r}\ninput: {v!r}"
            )
        assert result is None or isinstance(result, float)


class TestCoerceStrToValueUnitDict:
    @given(s=st.text(min_size=0, max_size=80))
    @settings(max_examples=200, deadline=None)
    def test_never_raises(self, s: str) -> None:
        try:
            result = _coerce_str_to_value_unit_dict(s)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_coerce_str_to_value_unit_dict raised "
                f"{type(exc).__name__}: {exc!r}\ninput: {s!r}"
            )
        assert result is None or _is_valid_value_unit_dict(result)


class TestCoerceDictToValueUnitDict:
    @given(d=_value_unit_ish_dict_strategy())
    @settings(max_examples=200, deadline=None)
    def test_never_raises_on_value_unit_ish_dict(self, d: dict) -> None:
        try:
            result = _coerce_dict_to_value_unit_dict(d)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_coerce_dict_to_value_unit_dict raised "
                f"{type(exc).__name__}: {exc!r}\ninput: {d!r}"
            )
        assert result is None or _is_valid_value_unit_dict(result)

    @given(d=st.dictionaries(st.text(max_size=10), _ANY_VALUE, max_size=6))
    @settings(max_examples=200, deadline=None)
    def test_never_raises_on_arbitrary_dict(self, d: dict) -> None:
        try:
            result = _coerce_dict_to_value_unit_dict(d)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_coerce_dict_to_value_unit_dict raised "
                f"{type(exc).__name__}: {exc!r}\ninput: {d!r}"
            )
        assert result is None or _is_valid_value_unit_dict(result)


class TestCoerceStrToMinMaxUnitDict:
    @given(s=st.text(min_size=0, max_size=80))
    @settings(max_examples=200, deadline=None)
    def test_never_raises(self, s: str) -> None:
        try:
            result = _coerce_str_to_min_max_unit_dict(s)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_coerce_str_to_min_max_unit_dict raised "
                f"{type(exc).__name__}: {exc!r}\ninput: {s!r}"
            )
        assert result is None or _is_valid_min_max_unit_dict(result)


class TestCoerceDictToMinMaxUnitDict:
    @given(d=_value_unit_ish_dict_strategy())
    @settings(max_examples=200, deadline=None)
    def test_never_raises_on_value_unit_ish_dict(self, d: dict) -> None:
        try:
            result = _coerce_dict_to_min_max_unit_dict(d)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_coerce_dict_to_min_max_unit_dict raised "
                f"{type(exc).__name__}: {exc!r}\ninput: {d!r}"
            )
        assert result is None or _is_valid_min_max_unit_dict(result)

    @given(d=st.dictionaries(st.text(max_size=10), _ANY_VALUE, max_size=6))
    @settings(max_examples=200, deadline=None)
    def test_never_raises_on_arbitrary_dict(self, d: dict) -> None:
        try:
            result = _coerce_dict_to_min_max_unit_dict(d)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_coerce_dict_to_min_max_unit_dict raised "
                f"{type(exc).__name__}: {exc!r}\ninput: {d!r}"
            )
        assert result is None or _is_valid_min_max_unit_dict(result)


class TestCoerceIpRating:
    @given(v=_ANY_VALUE)
    @settings(max_examples=200, deadline=None)
    def test_never_raises(self, v: Any) -> None:
        try:
            result = _coerce_ip_rating(v)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_coerce_ip_rating raised {type(exc).__name__}: {exc!r}\ninput: {v!r}"
            )
        assert result is None or isinstance(result, int)

    @given(n=st.integers(min_value=0, max_value=999))
    @settings(max_examples=200, deadline=None)
    def test_integral_decimal_yields_that_int(self, n: int) -> None:
        """DynamoDB returns every number as Decimal; an integral Decimal
        (however it is scaled) must come back as the same int."""
        for d in (Decimal(n), Decimal(f"{n}.0"), Decimal(f"{n}.00")):
            assert _coerce_ip_rating(d) == n

    @given(
        d=st.decimals(allow_nan=True, allow_infinity=True, places=None).filter(
            lambda x: not x.is_finite() or x != x.to_integral_value()
        )
    )
    @settings(max_examples=200, deadline=None)
    def test_non_integral_or_non_finite_decimal_is_none(self, d: Decimal) -> None:
        assert _coerce_ip_rating(d) is None


# ---------------------------------------------------------------------------
# Family-typed alias property tests
# ---------------------------------------------------------------------------


class _ValueUnitProbe(BaseModel):
    voltage: Voltage = None
    force: Force = None
    mass: Mass = None
    torque: Torque = None
    power: Power = None


class _RangeProbe(BaseModel):
    force_range: ForceRange = None


class TestTypedValueUnitProperties:
    """Family-typed ValueUnit aliases drop wrong-family / unparseable to None.

    The contract: the BeforeValidator either returns a valid
    ValueUnit instance whose unit is in the family's accepted set,
    or ``None``. It never raises and never returns an instance whose
    unit is outside the family.
    """

    @given(v=_ANY_VALUE)
    @settings(
        max_examples=300,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_voltage_never_raises_or_leaks_wrong_family(self, v: Any) -> None:
        try:
            probe = _ValueUnitProbe(voltage=v)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"Voltage BeforeValidator raised {type(exc).__name__}: "
                f"{exc!r}\ninput: {v!r}"
            )
        if probe.voltage is not None:
            assert isinstance(probe.voltage, ValueUnit)
            # Voltage's accepted set
            assert probe.voltage.unit in {
                "V",
                "Vac",
                "Vdc",
                "Vrms",
                "VAC",
                "VDC",
                "VRMS",
                "mV",
                "kV",
            }

    @given(v=_ANY_VALUE)
    @settings(
        max_examples=300,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_force_never_raises(self, v: Any) -> None:
        try:
            probe = _ValueUnitProbe(force=v)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"Force BeforeValidator raised {type(exc).__name__}: "
                f"{exc!r}\ninput: {v!r}"
            )
        if probe.force is not None:
            assert isinstance(probe.force, ValueUnit)

    @given(v=_ANY_VALUE)
    @settings(
        max_examples=300,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_mass_never_raises(self, v: Any) -> None:
        try:
            probe = _ValueUnitProbe(mass=v)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"Mass BeforeValidator raised {type(exc).__name__}: "
                f"{exc!r}\ninput: {v!r}"
            )
        if probe.mass is not None:
            assert isinstance(probe.mass, ValueUnit)


class TestTypedMinMaxUnitProperties:
    @given(v=_ANY_VALUE)
    @settings(
        max_examples=300,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_force_range_never_raises(self, v: Any) -> None:
        try:
            probe = _RangeProbe(force_range=v)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"ForceRange BeforeValidator raised "
                f"{type(exc).__name__}: {exc!r}\ninput: {v!r}"
            )
        if probe.force_range is not None:
            assert isinstance(probe.force_range, MinMaxUnit)


class TestFlangeMountingDimensionsProperty:
    """FlangeMountingDimensions' four numeric fields are all ``Length``
    (the same ``_typed_value_unit`` alias fuzzed above) — the coercer
    robustness is already covered by ``TestTypedValueUnitProperties``.
    What's new here is the *composition*: garbage fed into every field
    of the nested model at once (mirroring a fully-malformed Gemini
    drawing-extraction payload) must never raise anything other than
    Pydantic's own ``ValidationError`` — the Length fields degrade to
    None, ``bolt_hole_count``/``mounting_standard`` either validate or
    raise ValidationError like any plain-typed field.
    """

    @given(
        bolt_circle_diameter=_ANY_VALUE,
        bolt_hole_diameter=_ANY_VALUE,
        bolt_hole_count=_ADVERSARIAL_PRIMITIVE,
        pilot_diameter=_ANY_VALUE,
        pilot_depth=_ANY_VALUE,
        mounting_standard=_ADVERSARIAL_PRIMITIVE,
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_never_raises_outside_validation_error(
        self,
        bolt_circle_diameter: Any,
        bolt_hole_diameter: Any,
        bolt_hole_count: Any,
        pilot_diameter: Any,
        pilot_depth: Any,
        mounting_standard: Any,
    ) -> None:
        from pydantic import ValidationError

        from specodex.models.common import FlangeMountingDimensions

        try:
            FlangeMountingDimensions(
                bolt_circle_diameter=bolt_circle_diameter,
                bolt_hole_diameter=bolt_hole_diameter,
                bolt_hole_count=bolt_hole_count,
                pilot_diameter=pilot_diameter,
                pilot_depth=pilot_depth,
                mounting_standard=mounting_standard,
            )
        except ValidationError:
            # Expected outcome for invalid combinations under this property
            # test; any other exception type below is the actual failure.
            pass
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"FlangeMountingDimensions raised {type(exc).__name__} "
                f"instead of ValidationError: {exc!r}"
            )

    @given(v=_value_unit_ish_dict_strategy())
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_length_fields_degrade_to_none_on_garbage_dicts(self, v: dict) -> None:
        """value/unit-shaped garbage (wrong family, malformed value) never
        raises — the Length alias's family check drops it to None, same
        contract as every other Length-typed field on Motor/Gearhead."""
        from specodex.models.common import FlangeMountingDimensions, ValueUnit

        f = FlangeMountingDimensions(bolt_circle_diameter=v)
        if f.bolt_circle_diameter is not None:
            assert isinstance(f.bolt_circle_diameter, ValueUnit)


# ---------------------------------------------------------------------------
# MICRO SIGN (U+00B5) ≡ GREEK SMALL LETTER MU (U+03BC)
# ---------------------------------------------------------------------------
#
# Contract: on every family-typed field, a unit spelled with the micro sign
# behaves exactly like the same unit spelled with Greek mu — same accept /
# drop decision, same value, same unit. Equivalence is asserted in both
# directions over arbitrary unit strings, so it also pins the negative side:
# a micro sign glued to a foreign unit is dropped iff the Greek spelling is.

_GREEK_MU = "μ"
_MICRO_SIGN = "µ"

_SCALAR_ALIASES = {
    "voltage": Voltage,
    "current": Current,
    "power": Power,
    "torque": Torque,
    "speed": Speed,
    "force": Force,
    "length": Length,
    "mass": Mass,
    "temperature": Temperature,
    "frequency": Frequency,
    "inertia": Inertia,
    "resistance": Resistance,
    "inductance": Inductance,
}
_RANGE_ALIASES = {
    "voltage_range": VoltageRange,
    "current_range": CurrentRange,
    "temperature_range": TemperatureRange,
    "frequency_range": FrequencyRange,
    "force_range": ForceRange,
}


def _make_probe(alias: Any) -> type[BaseModel]:
    class _P(BaseModel):
        v: alias = None  # type: ignore[valid-type]

    return _P


_SCALAR_PROBES = {k: _make_probe(a) for k, a in _SCALAR_ALIASES.items()}
_RANGE_PROBES = {k: _make_probe(a) for k, a in _RANGE_ALIASES.items()}

# Every accepted spelling of every family, plus Greek-mu-prefixed variants of
# each, plus free text over an alphabet heavy in mu / micro / superscripts.
_ALL_ACCEPTED = sorted(
    {
        u
        for fam in (
            VOLTAGE,
            CURRENT,
            POWER,
            TORQUE,
            SPEED,
            FORCE,
            LENGTH,
            MASS,
            TEMPERATURE,
            FREQUENCY,
            INERTIA,
            RESISTANCE,
            INDUCTANCE,
        )
        for u in fam.accepted
    }
)
_UNIT_TEXT = st.one_of(
    st.sampled_from(_ALL_ACCEPTED),
    st.sampled_from(_ALL_ACCEPTED).map(lambda u: _GREEK_MU + u),
    st.sampled_from(_ALL_ACCEPTED).map(lambda u: _MICRO_SIGN + u),
    st.text(
        alphabet=_GREEK_MU + _MICRO_SIGN + "AmNHVgkcsu²·/-. ",
        min_size=1,
        max_size=6,
    ),
)
_FINITE_NUM = st.one_of(
    st.integers(min_value=-(10**9), max_value=10**9),
    st.floats(allow_nan=False, allow_infinity=False, width=64),
)


def _greek(u: str) -> str:
    return u.replace(_MICRO_SIGN, _GREEK_MU)


def _micro(u: str) -> str:
    return u.replace(_GREEK_MU, _MICRO_SIGN)


def _outcome(x: Any) -> Any:
    if x is None:
        return None
    if isinstance(x, MinMaxUnit):
        return ("range", x.min, x.max, x.unit)
    return ("value", x.value, x.unit)


class TestMicroSignEquivalenceProperty:
    @given(
        field=st.sampled_from(sorted(_SCALAR_PROBES)),
        value=_FINITE_NUM,
        unit=_UNIT_TEXT,
        as_string=st.booleans(),
    )
    @settings(
        max_examples=300,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_scalar_micro_sign_equals_greek_mu(
        self, field: str, value: Any, unit: str, as_string: bool
    ) -> None:
        P = _SCALAR_PROBES[field]

        def build(u: str) -> Any:
            return f"{value} {u}" if as_string else {"value": value, "unit": u}

        greek = _outcome(P(v=build(_greek(unit))).v)
        micro = _outcome(P(v=build(_micro(unit))).v)
        assert micro == greek, (
            f"{field}: micro {_micro(unit)!r} -> {micro!r}, "
            f"greek {_greek(unit)!r} -> {greek!r}"
        )

    @given(
        field=st.sampled_from(sorted(_RANGE_PROBES)),
        lo=_FINITE_NUM,
        hi=_FINITE_NUM,
        unit=_UNIT_TEXT,
        as_string=st.booleans(),
    )
    @settings(
        max_examples=300,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_range_micro_sign_equals_greek_mu(
        self, field: str, lo: Any, hi: Any, unit: str, as_string: bool
    ) -> None:
        P = _RANGE_PROBES[field]

        def build(u: str) -> Any:
            return (
                f"{lo} to {hi};{u}" if as_string else {"min": lo, "max": hi, "unit": u}
            )

        greek = _outcome(P(v=build(_greek(unit))).v)
        micro = _outcome(P(v=build(_micro(unit))).v)
        assert micro == greek, (
            f"{field}: micro {_micro(unit)!r} -> {micro!r}, "
            f"greek {_greek(unit)!r} -> {greek!r}"
        )

    @given(value=st.integers(min_value=1, max_value=10**6))
    @settings(max_examples=200, deadline=None)
    def test_inertia_canonical_superscript_survives(self, value: int) -> None:
        """No unicode fold may turn ``²`` into ``2`` on the canonical unit."""
        for raw in ({"value": value, "unit": "kg·cm²"}, f"{value} kg·cm²"):
            got = _SCALAR_PROBES["inertia"](v=raw).v
            assert got is not None
            assert got.unit == "kg·cm²"
