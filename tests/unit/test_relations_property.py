"""Property tests for ``specodex.relations`` compatibility predicates.

The example-based companion (``test_relations.py``) pins specific
mount/voltage/encoder shapes against happy-path fixtures. This file
generates *adversarial* inputs — arbitrary ``ValueUnit`` / ``MinMaxUnit``
pairs fed to the internal predicates, plus randomised motor/drive/
gearhead/actuator records fed to the public ``compatible_*`` queries —
and asserts the documented contracts hold for every case the strategy
can produce.

**Contracts under test:**

1. Every internal predicate (``_value_in_range``, ``_range_within``,
   ``_value_gte``, ``_shaft_compatible``, ``_meets_floor``,
   ``_encoder_protocol_intersect``) is total: it returns ``bool`` and
   never raises, even on adversarial inputs. These are called from the
   public queries with no surrounding ``try`` block, so any leak crashes
   the whole compatibility list.
2. **Missing-data exclusion** (the module's central design rule):
   any ``None`` input to the internal predicates returns ``False``.
   A mismatched unit returns ``False``. Recall loss is preferred over
   wrong-hardware-in-BOM precision loss.
3. **Reflexivity** of the symmetric predicates on finite, well-formed
   inputs: ``_value_gte(v, v)`` is ``True``; ``_shaft_compatible(v, v)``
   is ``True``; ``_range_within(r, r)`` is ``True`` when ``r`` has both
   bounds set.
4. **Monotonicity** of ``_value_gte`` — when units agree, the result
   matches the numeric ``>=`` comparison. A sign flip here would silently
   pair every motor with every drive (or none of them).
5. **Public queries** are subset-preserving: every returned product is
   a member of the input db. Passing ``None`` for every optional floor
   to ``compatible_actuators`` returns the full input list (vacuous
   filter). Adding constraints can only shrink the candidate set —
   never grow it.
6. **Mount-precision rule**: ``compatible_motors`` never returns a motor
   whose ``motor_mount_pattern`` is absent from the actuator's mount
   set; missing mount data yields an empty list. For
   ``compatible_gearheads`` mount is contradiction-only (2026-07-25
   relaxation — vendors sell adapter plates instead of publishing
   patterns): a returned gearhead never carries a mount list that
   excludes the motor's published pattern, but missing mount data on
   either side falls through to the hard physical checks
   (bore / torque / speed).
"""

from __future__ import annotations

import math
from typing import Any, List, Optional, Tuple

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from specodex.models.common import FlangeMountingDimensions, MinMaxUnit, ValueUnit
from specodex.models.drive import Drive
from specodex.models.encoder import EncoderFeedback
from specodex.models.gearhead import Gearhead
from specodex.models.linear_actuator import LinearActuator
from specodex.models.motor import Motor
from specodex.relations import (
    _encoder_protocol_intersect,
    _length_mismatch,
    _meets_floor,
    _stroke_bucket,
    _range_within,
    _shaft_compatible,
    _value_gte,
    _value_in_range,
    compatible_actuators,
    compatible_drives,
    compatible_gearheads,
    compatible_motors,
    mounting_conflicts,
    stroke_distribution_positions,
)


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------


# Stick to canonical units so the ValueUnit / MinMaxUnit after-validator
# normalisation doesn't reshape inputs underneath the property. The
# properties pin relations.py's predicate behaviour, not the unit
# normaliser's.
_CANONICAL_UNITS = st.sampled_from(["V", "A", "mm", "Nm", "rpm", "N", "mm/s"])


# Reasonable scalar magnitudes — NaN/inf is excluded from the *semantic*
# properties (NaN >= anything is False, which breaks reflexivity) and
# surfaces only via the adversarial "anything else" branch where the
# contract under test is just "doesn't raise".
_FINITE_SCALARS = st.floats(
    min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False
)
_POSITIVE_FINITE = st.floats(
    min_value=0.001, max_value=1e6, allow_nan=False, allow_infinity=False
)


@st.composite
def _value_unit(draw: st.DrawFn) -> ValueUnit:
    return ValueUnit(value=draw(_FINITE_SCALARS), unit=draw(_CANONICAL_UNITS))


@st.composite
def _bounded_min_max_unit(draw: st.DrawFn) -> MinMaxUnit:
    """A MinMaxUnit with both bounds populated and ``min <= max``.

    Constrained to the bounded shape so the ``_range_within`` and
    ``_value_in_range`` reflexivity properties hold. One-sided ranges
    are exercised by the model-validator behaviour elsewhere; here we
    pin the algebra.
    """
    unit = draw(_CANONICAL_UNITS)
    lo = draw(_FINITE_SCALARS)
    hi = draw(_FINITE_SCALARS.filter(lambda x: x >= lo))
    return MinMaxUnit(min=lo, max=hi, unit=unit)


@st.composite
def _any_min_max_unit(draw: st.DrawFn) -> MinMaxUnit:
    """A MinMaxUnit with at least one bound populated (the validator
    rejects the all-None case). One-sided ranges included so the
    never-raise / missing-data properties cover the full Pydantic-
    accepted shape.
    """
    shape = draw(st.sampled_from(["both", "min_only", "max_only"]))
    unit = draw(_CANONICAL_UNITS)
    if shape == "both":
        lo = draw(_FINITE_SCALARS)
        hi = draw(_FINITE_SCALARS.filter(lambda x: x >= lo))
        return MinMaxUnit(min=lo, max=hi, unit=unit)
    if shape == "min_only":
        return MinMaxUnit(min=draw(_FINITE_SCALARS), max=None, unit=unit)
    return MinMaxUnit(min=None, max=draw(_FINITE_SCALARS), unit=unit)


# Test-only mount vocabulary kept small so collisions across motor /
# actuator / gearhead are common enough to exercise the matching paths.
_MOUNTS = st.sampled_from(["NEMA 17", "NEMA 23", "NEMA 34", "IEC 80", "IEC 90"])
# Canonical EncoderProtocol literal values (see specodex/models/encoder.py).
# Drive `encoder_feedback_support` is typed `List[EncoderProtocol]`, so the
# protocols on both sides must come from the literal. Using a raw free-text
# string (e.g. "biss_c") on the motor side would round-trip through
# `EncoderFeedback`'s coercion and the protocol field would land as `None`
# unless the string matched a known synonym — see the encoder.py parser.
_PROTOCOLS = st.sampled_from(["endat_2_2", "biss_c", "hiperface", "tamagawa_t_format"])


# ---------------------------------------------------------------------------
# Internal predicate contracts
# ---------------------------------------------------------------------------


class TestValueInRangeContract:
    """``_value_in_range`` is the workhorse for "rated voltage falls
    inside drive input envelope" checks. The contract: total function,
    ``False`` on None / unit mismatch, matches arithmetic otherwise.
    """

    @given(
        value=st.one_of(st.none(), _value_unit()),
        rng=st.one_of(st.none(), _any_min_max_unit()),
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_never_raises_returns_bool(
        self, value: Optional[ValueUnit], rng: Optional[MinMaxUnit]
    ) -> None:
        try:
            result = _value_in_range(value, rng)
        except Exception as exc:  # pragma: no cover — regression
            pytest.fail(
                f"_value_in_range raised {type(exc).__name__}: {exc!r}\n"
                f"value={value!r}, rng={rng!r}"
            )
        assert isinstance(result, bool)

    @given(rng=_any_min_max_unit())
    @settings(max_examples=100, deadline=None)
    def test_none_value_is_false(self, rng: MinMaxUnit) -> None:
        assert _value_in_range(None, rng) is False

    @given(value=_value_unit())
    @settings(max_examples=100, deadline=None)
    def test_none_range_is_false(self, value: ValueUnit) -> None:
        assert _value_in_range(value, None) is False

    @given(value=_value_unit(), rng=_bounded_min_max_unit())
    @settings(max_examples=200, deadline=None)
    def test_unit_mismatch_is_false(self, value: ValueUnit, rng: MinMaxUnit) -> None:
        if value.unit == rng.unit:
            return
        assert _value_in_range(value, rng) is False, (
            f"unit mismatch ({value.unit} vs {rng.unit}) should be False"
        )

    @given(point=_FINITE_SCALARS, unit=_CANONICAL_UNITS)
    @settings(max_examples=100, deadline=None)
    def test_point_inside_collapsed_range_is_true(
        self, point: float, unit: str
    ) -> None:
        """A value sitting exactly at the (min == max) collapse-point of
        a range must be in range — the inclusive boundary is the whole
        reason the predicate uses ``<`` and ``>`` not ``<=`` and ``>=``.
        """
        v = ValueUnit(value=point, unit=unit)
        r = MinMaxUnit(min=point, max=point, unit=unit)
        assert _value_in_range(v, r) is True

    @given(value=_value_unit(), rng=_bounded_min_max_unit())
    @settings(max_examples=200, deadline=None)
    def test_matches_arithmetic_when_units_agree(
        self, value: ValueUnit, rng: MinMaxUnit
    ) -> None:
        if value.unit != rng.unit:
            return
        # rng built via _bounded_min_max_unit has both bounds set.
        assert rng.min is not None and rng.max is not None
        expected = rng.min <= value.value <= rng.max
        assert _value_in_range(value, rng) is expected


class TestRangeWithinContract:
    @given(
        inner=st.one_of(st.none(), _any_min_max_unit()),
        outer=st.one_of(st.none(), _any_min_max_unit()),
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_never_raises_returns_bool(
        self, inner: Optional[MinMaxUnit], outer: Optional[MinMaxUnit]
    ) -> None:
        try:
            result = _range_within(inner, outer)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_range_within raised {type(exc).__name__}: {exc!r}\n"
                f"inner={inner!r}, outer={outer!r}"
            )
        assert isinstance(result, bool)

    @given(outer=_any_min_max_unit())
    @settings(max_examples=100, deadline=None)
    def test_none_inner_is_false(self, outer: MinMaxUnit) -> None:
        assert _range_within(None, outer) is False

    @given(inner=_any_min_max_unit())
    @settings(max_examples=100, deadline=None)
    def test_none_outer_is_false(self, inner: MinMaxUnit) -> None:
        assert _range_within(inner, None) is False

    @given(inner=_bounded_min_max_unit(), outer=_bounded_min_max_unit())
    @settings(max_examples=200, deadline=None)
    def test_unit_mismatch_is_false(self, inner: MinMaxUnit, outer: MinMaxUnit) -> None:
        if inner.unit == outer.unit:
            return
        assert _range_within(inner, outer) is False

    @given(r=_bounded_min_max_unit())
    @settings(max_examples=100, deadline=None)
    def test_reflexive_on_bounded_range(self, r: MinMaxUnit) -> None:
        """A fully-bounded range fits inside itself. This is the floor
        of every voltage compat check (the same drive is compatible
        with the same motor)."""
        assert _range_within(r, r) is True

    @given(inner=_bounded_min_max_unit(), outer=_bounded_min_max_unit())
    @settings(max_examples=200, deadline=None)
    def test_matches_arithmetic_on_bounded_inputs(
        self, inner: MinMaxUnit, outer: MinMaxUnit
    ) -> None:
        if inner.unit != outer.unit:
            return
        assert inner.min is not None and inner.max is not None
        assert outer.min is not None and outer.max is not None
        expected = inner.min >= outer.min and inner.max <= outer.max
        assert _range_within(inner, outer) is expected


class TestValueGteContract:
    @given(
        a=st.one_of(st.none(), _value_unit()),
        b=st.one_of(st.none(), _value_unit()),
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_never_raises_returns_bool(
        self, a: Optional[ValueUnit], b: Optional[ValueUnit]
    ) -> None:
        try:
            result = _value_gte(a, b)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_value_gte raised {type(exc).__name__}: {exc!r}\na={a!r}, b={b!r}"
            )
        assert isinstance(result, bool)

    @given(v=_value_unit())
    @settings(max_examples=100, deadline=None)
    def test_none_inputs_are_false(self, v: ValueUnit) -> None:
        assert _value_gte(None, v) is False
        assert _value_gte(v, None) is False
        assert _value_gte(None, None) is False

    @given(a=_value_unit(), b=_value_unit())
    @settings(max_examples=200, deadline=None)
    def test_unit_mismatch_is_false(self, a: ValueUnit, b: ValueUnit) -> None:
        if a.unit == b.unit:
            return
        assert _value_gte(a, b) is False

    @given(v=_value_unit())
    @settings(max_examples=100, deadline=None)
    def test_reflexive_on_finite_values(self, v: ValueUnit) -> None:
        # Hypothesis strategy excludes NaN, so reflexivity holds.
        assert _value_gte(v, v) is True

    @given(
        a_val=_FINITE_SCALARS,
        b_val=_FINITE_SCALARS,
        unit=_CANONICAL_UNITS,
    )
    @settings(max_examples=200, deadline=None)
    def test_matches_arithmetic_when_units_agree(
        self, a_val: float, b_val: float, unit: str
    ) -> None:
        a = ValueUnit(value=a_val, unit=unit)
        b = ValueUnit(value=b_val, unit=unit)
        assert _value_gte(a, b) is (a_val >= b_val)


class TestShaftCompatibleContract:
    @given(
        motor=st.one_of(st.none(), _value_unit()),
        gearhead=st.one_of(st.none(), _value_unit()),
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_never_raises_returns_bool(
        self, motor: Optional[ValueUnit], gearhead: Optional[ValueUnit]
    ) -> None:
        try:
            result = _shaft_compatible(motor, gearhead)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_shaft_compatible raised {type(exc).__name__}: {exc!r}\n"
                f"motor={motor!r}, gearhead={gearhead!r}"
            )
        assert isinstance(result, bool)

    @given(v=_value_unit())
    @settings(max_examples=100, deadline=None)
    def test_none_inputs_are_false(self, v: ValueUnit) -> None:
        assert _shaft_compatible(None, v) is False
        assert _shaft_compatible(v, None) is False

    @given(a=_value_unit(), b=_value_unit())
    @settings(max_examples=200, deadline=None)
    def test_unit_mismatch_is_false(self, a: ValueUnit, b: ValueUnit) -> None:
        if a.unit == b.unit:
            return
        assert _shaft_compatible(a, b) is False

    @given(v=_value_unit())
    @settings(max_examples=100, deadline=None)
    def test_reflexive_on_finite(self, v: ValueUnit) -> None:
        assert _shaft_compatible(v, v) is True

    @given(a=_value_unit(), b=_value_unit())
    @settings(max_examples=200, deadline=None)
    def test_verdict_is_max_bore_rule(self, a: ValueUnit, b: ValueUnit) -> None:
        """Max-bore semantics: for same-unit finite inputs the verdict
        is exactly `motor ≤ bore + 0.1` (2026-07-25 — the predicate was
        symmetric equality-within-tolerance before the input-matching
        change; the bore is an upper bound, not a target)."""
        if a.unit != b.unit:
            return
        assert _shaft_compatible(a, b) is (a.value <= b.value + 0.1)

    @given(a=_value_unit(), b=_value_unit(), shrink=_FINITE_SCALARS)
    @settings(max_examples=200, deadline=None)
    def test_smaller_shaft_never_flips_to_incompatible(
        self, a: ValueUnit, b: ValueUnit, shrink: float
    ) -> None:
        """Monotonicity: if a shaft fits a bore, every thinner shaft
        (same unit) fits it too."""
        if a.unit != b.unit or not _shaft_compatible(a, b):
            return
        thinner = ValueUnit(value=a.value - abs(shrink), unit=a.unit)
        assert _shaft_compatible(thinner, b) is True


class TestMeetsFloorContract:
    @given(
        value=st.one_of(st.none(), _value_unit()),
        floor=_FINITE_SCALARS,
        unit=_CANONICAL_UNITS,
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_never_raises_returns_bool(
        self, value: Optional[ValueUnit], floor: float, unit: str
    ) -> None:
        try:
            result = _meets_floor(value, floor, unit)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_meets_floor raised {type(exc).__name__}: {exc!r}\n"
                f"value={value!r}, floor={floor!r}, unit={unit!r}"
            )
        assert isinstance(result, bool)

    @given(floor=_FINITE_SCALARS, unit=_CANONICAL_UNITS)
    @settings(max_examples=100, deadline=None)
    def test_none_value_is_false(self, floor: float, unit: str) -> None:
        assert _meets_floor(None, floor, unit) is False

    @given(value=_value_unit(), floor=_FINITE_SCALARS, unit=_CANONICAL_UNITS)
    @settings(max_examples=200, deadline=None)
    def test_unit_mismatch_is_false(
        self, value: ValueUnit, floor: float, unit: str
    ) -> None:
        if value.unit == unit:
            return
        assert _meets_floor(value, floor, unit) is False

    @given(v=_value_unit())
    @settings(max_examples=100, deadline=None)
    def test_reflexive_at_own_value(self, v: ValueUnit) -> None:
        # A value clears its own value-as-floor, by inclusive >=.
        assert _meets_floor(v, v.value, v.unit) is True

    @given(
        v_val=_FINITE_SCALARS,
        floor=_FINITE_SCALARS,
        unit=_CANONICAL_UNITS,
    )
    @settings(max_examples=200, deadline=None)
    def test_matches_arithmetic_when_units_agree(
        self, v_val: float, floor: float, unit: str
    ) -> None:
        v = ValueUnit(value=v_val, unit=unit)
        assert _meets_floor(v, floor, unit) is (v_val >= floor)


# ---------------------------------------------------------------------------
# _encoder_protocol_intersect — narrow predicate, motor/drive composition
# ---------------------------------------------------------------------------


def _motor(
    *,
    mount: Optional[str] = "NEMA 23",
    rated_voltage: Optional[MinMaxUnit] = None,
    rated_current: Optional[ValueUnit] = None,
    rated_torque: Optional[ValueUnit] = None,
    rated_speed: Optional[ValueUnit] = None,
    shaft_dia: Optional[ValueUnit] = None,
    encoder_protocol: Optional[str] = "endat_2_2",
) -> Motor:
    # Build the EncoderFeedback explicitly so the resulting motor's
    # ``encoder_feedback_support.protocol`` is exactly the literal we
    # asked for. Passing a raw string would route through the encoder.py
    # synonym parser, which round-trips ``"biss_c"`` to ``None`` because
    # the canonical synonym is hyphenated (``"biss-c"`` → ``"biss_c"``).
    encoder: Optional[EncoderFeedback]
    if encoder_protocol is None:
        encoder = None
    else:
        encoder = EncoderFeedback(device="unknown", protocol=encoder_protocol)
    return Motor(
        product_name="m",
        product_type="motor",
        manufacturer="TestVendor",
        part_number="m-pn",
        motor_mount_pattern=mount,
        rated_voltage=rated_voltage,
        rated_current=rated_current,
        rated_torque=rated_torque,
        rated_speed=rated_speed,
        shaft_diameter=shaft_dia,
        encoder_feedback_support=encoder,
    )


def _drive(
    *,
    input_voltage: MinMaxUnit,
    rated_current: ValueUnit,
    encoder_protocols: Optional[List[str]] = None,
) -> Drive:
    return Drive(
        product_name="d",
        product_type="drive",
        manufacturer="TestVendor",
        part_number="d-pn",
        input_voltage=input_voltage,
        rated_current=rated_current,
        encoder_feedback_support=encoder_protocols,
    )


def _gearhead(
    *,
    input_mounts: List[str],
    input_shaft_dia: ValueUnit,
    gear_ratio: Optional[float] = None,
    max_continuous_torque: Optional[ValueUnit] = None,
    max_input_speed: Optional[ValueUnit] = None,
) -> Gearhead:
    return Gearhead(
        product_name="g",
        product_type="gearhead",
        manufacturer="TestVendor",
        part_number="g-pn",
        input_motor_mount=input_mounts,
        input_shaft_diameter=input_shaft_dia,
        gear_ratio=gear_ratio,
        max_continuous_torque=max_continuous_torque,
        max_input_speed=max_input_speed,
    )


def _linear_actuator(
    *,
    mounts: List[str],
    stroke: Optional[ValueUnit] = None,
    push_force: Optional[ValueUnit] = None,
    linear_speed: Optional[ValueUnit] = None,
) -> LinearActuator:
    return LinearActuator(
        product_name="la",
        product_type="linear_actuator",
        manufacturer="TestVendor",
        part_number="la-pn",
        compatible_motor_mounts=mounts,
        stroke=stroke,
        max_push_force=push_force,
        max_linear_speed=linear_speed,
    )


_PROTOCOL_OR_NONE = st.one_of(st.none(), _PROTOCOLS)


class TestEncoderProtocolIntersectContract:
    @given(
        motor_proto=_PROTOCOL_OR_NONE,
        drive_protos=st.one_of(
            st.none(), st.lists(_PROTOCOLS, max_size=4, unique=True)
        ),
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_never_raises_returns_bool(
        self, motor_proto: Optional[str], drive_protos: Optional[List[str]]
    ) -> None:
        motor = _motor(encoder_protocol=motor_proto)
        # Drive needs voltage+current to construct; encoder list may be None.
        drive = _drive(
            input_voltage=MinMaxUnit(min=200, max=240, unit="V"),
            rated_current=ValueUnit(value=5.0, unit="A"),
            encoder_protocols=drive_protos,
        )
        try:
            result = _encoder_protocol_intersect(motor, drive)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_encoder_protocol_intersect raised {type(exc).__name__}: {exc!r}\n"
                f"motor_proto={motor_proto!r}, drive_protos={drive_protos!r}"
            )
        assert isinstance(result, bool)

    @given(drive_protos=st.lists(_PROTOCOLS, min_size=1, max_size=4, unique=True))
    @settings(max_examples=100, deadline=None)
    def test_none_motor_protocol_is_false(self, drive_protos: List[str]) -> None:
        motor = _motor(encoder_protocol=None)
        drive = _drive(
            input_voltage=MinMaxUnit(min=200, max=240, unit="V"),
            rated_current=ValueUnit(value=5.0, unit="A"),
            encoder_protocols=drive_protos,
        )
        assert _encoder_protocol_intersect(motor, drive) is False

    @given(motor_proto=_PROTOCOLS)
    @settings(max_examples=100, deadline=None)
    def test_none_drive_protocols_is_false(self, motor_proto: str) -> None:
        motor = _motor(encoder_protocol=motor_proto)
        drive = _drive(
            input_voltage=MinMaxUnit(min=200, max=240, unit="V"),
            rated_current=ValueUnit(value=5.0, unit="A"),
            encoder_protocols=None,
        )
        assert _encoder_protocol_intersect(motor, drive) is False

    @given(
        motor_proto=_PROTOCOLS,
        drive_protos=st.lists(_PROTOCOLS, min_size=1, max_size=4, unique=True),
    )
    @settings(max_examples=200, deadline=None)
    def test_matches_membership(
        self, motor_proto: str, drive_protos: List[str]
    ) -> None:
        motor = _motor(encoder_protocol=motor_proto)
        drive = _drive(
            input_voltage=MinMaxUnit(min=200, max=240, unit="V"),
            rated_current=ValueUnit(value=5.0, unit="A"),
            encoder_protocols=drive_protos,
        )
        assert _encoder_protocol_intersect(motor, drive) is (
            motor_proto in drive_protos
        )


# ---------------------------------------------------------------------------
# Public query contracts
# ---------------------------------------------------------------------------


@st.composite
def _actuator_strategy(draw: st.DrawFn) -> LinearActuator:
    """Random LinearActuator with possibly-missing fields. Each spec
    field is independently present or None, modelling real catalogue
    sparsity."""
    n_mounts = draw(st.integers(min_value=0, max_value=3))
    if n_mounts == 0:
        mounts: List[str] = []
    else:
        mounts = draw(
            st.lists(_MOUNTS, min_size=n_mounts, max_size=n_mounts, unique=True)
        )
    stroke = draw(
        st.one_of(
            st.none(),
            st.builds(lambda v: ValueUnit(value=v, unit="mm"), _POSITIVE_FINITE),
        )
    )
    push_force = draw(
        st.one_of(
            st.none(),
            st.builds(lambda v: ValueUnit(value=v, unit="N"), _POSITIVE_FINITE),
        )
    )
    speed = draw(
        st.one_of(
            st.none(),
            st.builds(lambda v: ValueUnit(value=v, unit="mm/s"), _POSITIVE_FINITE),
        )
    )
    return _linear_actuator(
        mounts=mounts,
        stroke=stroke,
        push_force=push_force,
        linear_speed=speed,
    )


@st.composite
def _motor_strategy(draw: st.DrawFn) -> Motor:
    return _motor(
        mount=draw(st.one_of(st.none(), _MOUNTS)),
        rated_voltage=draw(
            st.one_of(st.none(), st.just(MinMaxUnit(min=200, max=240, unit="V")))
        ),
        rated_current=draw(
            st.one_of(
                st.none(),
                st.builds(lambda v: ValueUnit(value=v, unit="A"), _POSITIVE_FINITE),
            )
        ),
        rated_torque=draw(
            st.one_of(
                st.none(),
                st.builds(lambda v: ValueUnit(value=v, unit="Nm"), _POSITIVE_FINITE),
            )
        ),
        rated_speed=draw(
            st.one_of(
                st.none(),
                st.builds(lambda v: ValueUnit(value=v, unit="rpm"), _POSITIVE_FINITE),
            )
        ),
        shaft_dia=draw(
            st.one_of(
                st.none(),
                st.builds(lambda v: ValueUnit(value=v, unit="mm"), _POSITIVE_FINITE),
            )
        ),
        encoder_protocol=draw(_PROTOCOL_OR_NONE),
    )


@st.composite
def _drive_strategy(draw: st.DrawFn) -> Drive:
    # Drive requires input_voltage and rated_current per schema.
    lo = draw(_POSITIVE_FINITE)
    hi = draw(_POSITIVE_FINITE.filter(lambda x: x >= lo))
    return _drive(
        input_voltage=MinMaxUnit(min=lo, max=hi, unit="V"),
        rated_current=ValueUnit(value=draw(_POSITIVE_FINITE), unit="A"),
        encoder_protocols=draw(
            st.one_of(
                st.none(),
                st.lists(_PROTOCOLS, max_size=3, unique=True),
            )
        ),
    )


@st.composite
def _gearhead_strategy(draw: st.DrawFn) -> Gearhead:
    n_mounts = draw(st.integers(min_value=0, max_value=3))
    mounts = (
        []
        if n_mounts == 0
        else draw(st.lists(_MOUNTS, min_size=n_mounts, max_size=n_mounts, unique=True))
    )
    return _gearhead(
        input_mounts=mounts,
        input_shaft_dia=ValueUnit(value=draw(_POSITIVE_FINITE), unit="mm"),
        gear_ratio=draw(st.one_of(st.none(), _POSITIVE_FINITE)),
        max_continuous_torque=draw(
            st.one_of(
                st.none(),
                st.builds(lambda v: ValueUnit(value=v, unit="Nm"), _POSITIVE_FINITE),
            )
        ),
        max_input_speed=draw(
            st.one_of(
                st.none(),
                st.builds(lambda v: ValueUnit(value=v, unit="rpm"), _POSITIVE_FINITE),
            )
        ),
    )


class TestCompatibleActuatorsContract:
    @given(
        db=st.lists(_actuator_strategy(), max_size=8),
        min_stroke=st.one_of(st.none(), _POSITIVE_FINITE),
        min_force=st.one_of(st.none(), _POSITIVE_FINITE),
        min_velocity=st.one_of(st.none(), _POSITIVE_FINITE),
    )
    @settings(
        max_examples=100,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_output_is_subset_of_input(
        self,
        db: List[LinearActuator],
        min_stroke: Optional[float],
        min_force: Optional[float],
        min_velocity: Optional[float],
    ) -> None:
        result = compatible_actuators(
            db,
            min_stroke_mm=min_stroke,
            min_peak_force_n=min_force,
            min_peak_velocity_mm_s=min_velocity,
        )
        assert isinstance(result, list)
        # Identity-preserving subset: every returned actuator is in the
        # input by object identity (not just equality), and the relative
        # order is preserved.
        input_ids = [id(a) for a in db]
        for actuator in result:
            assert id(actuator) in input_ids, (
                "compatible_actuators returned an object not in the input db"
            )
        result_positions = [input_ids.index(id(a)) for a in result]
        assert result_positions == sorted(result_positions), (
            "compatible_actuators reordered input — should be filter, not sort"
        )

    @given(db=st.lists(_actuator_strategy(), max_size=8))
    @settings(
        max_examples=50,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_no_floors_returns_full_input(self, db: List[LinearActuator]) -> None:
        """Empty filter ≡ identity. Build's "blank = no constraint
        applied" rule depends on this — every form field starts None,
        and the unconstrained query must surface every catalogue row."""
        result = compatible_actuators(db)
        assert result == db

    @given(
        db=st.lists(_actuator_strategy(), max_size=6),
        min_stroke_a=_POSITIVE_FINITE,
        min_stroke_b=_POSITIVE_FINITE,
    )
    @settings(
        max_examples=100,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_tighter_floor_is_subset_of_looser(
        self,
        db: List[LinearActuator],
        min_stroke_a: float,
        min_stroke_b: float,
    ) -> None:
        """Monotonicity: raising any floor can only shrink the result.
        If a candidate clears the higher bar, it cleared the lower one
        too. Catches sign flips in the floor comparator."""
        lo, hi = sorted([min_stroke_a, min_stroke_b])
        loose = compatible_actuators(db, min_stroke_mm=lo)
        tight = compatible_actuators(db, min_stroke_mm=hi)
        loose_ids = {id(a) for a in loose}
        for actuator in tight:
            assert id(actuator) in loose_ids, (
                f"tighter floor surfaced an actuator that the looser floor "
                f"({lo} vs {hi}) excluded — monotonicity violated"
            )

    @given(
        db=st.lists(_actuator_strategy(), max_size=6),
        min_stroke=st.one_of(st.none(), _POSITIVE_FINITE),
        min_force=st.one_of(st.none(), _POSITIVE_FINITE),
    )
    @settings(
        max_examples=50,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_idempotent(
        self,
        db: List[LinearActuator],
        min_stroke: Optional[float],
        min_force: Optional[float],
    ) -> None:
        """Filtering the filtered list gives the same list — every
        candidate already cleared the floors, so re-running the same
        floors against the result is a no-op."""
        first = compatible_actuators(
            db, min_stroke_mm=min_stroke, min_peak_force_n=min_force
        )
        second = compatible_actuators(
            first, min_stroke_mm=min_stroke, min_peak_force_n=min_force
        )
        assert second == first


# ---------------------------------------------------------------------------
# Configurable stroke range (min_stroke .. stroke) — 2026-12-14.
#
# Rule: a required stroke N is satisfied when stroke (canonical mm) >= N
# AND (min_stroke is absent / unusable OR min_stroke (mm) <= N). An
# unusable min_stroke — non-length unit, non-finite value — is treated like
# an absent one; an unusable max stroke still excludes (precision over
# recall). stroke_increment is informational and never enforced.
#
# Since the canonical-units change (2026-12-15) the model converts any
# length unit (in, m, cm, ft, µm, ...) to mm at construction, so a
# min_stroke drawn in inches participates in the rule like an mm one; a
# non-length unit validates to None (= absent).
# ---------------------------------------------------------------------------


_RANGE_FINITE = st.floats(
    min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False
)
_NON_MM_LENGTH_UNITS = st.sampled_from(["in", "m", "cm", "ft", "µm"])
_MM_PER_UNIT = {
    "mm": 1.0,
    "in": 25.4,
    "m": 1000.0,
    "cm": 10.0,
    "ft": 304.8,
    "µm": 0.001,  # U+00B5 micro sign
    "μm": 0.001,  # U+03BC Greek mu (ValueUnit normalises µ to this)
}
_NON_LENGTH_UNITS = st.sampled_from(["N", "kg"])
# A small shared value pool makes min == N and stroke == N boundary
# collisions common; the wide float range covers everything else.
_BOUNDARY_POOL = st.sampled_from([-1.0, 0.0, 0.5, 50.0, 100.0, 450.0, 800.0])
_RANGE_VALUE = st.one_of(_BOUNDARY_POOL, _RANGE_FINITE)


def _length_or_none(draw: st.DrawFn, *, finite_only: bool) -> Optional[ValueUnit]:
    values = (
        _RANGE_VALUE
        if finite_only
        else st.one_of(_RANGE_VALUE, st.sampled_from([math.nan, math.inf, -math.inf]))
    )
    shape = draw(st.sampled_from(["none", "mm", "mm", "other_unit", "non_length"]))
    if shape == "none":
        return None
    if shape == "non_length":
        unit = draw(_NON_LENGTH_UNITS)
    else:
        unit = "mm" if shape == "mm" else draw(_NON_MM_LENGTH_UNITS)
    return ValueUnit(value=draw(values), unit=unit)


@st.composite
def _ranged_actuator_strategy(
    draw: st.DrawFn, finite_only: bool = True
) -> Tuple[LinearActuator, Optional[ValueUnit]]:
    """(actuator, the min_stroke drawn for it).

    The oracle reads the drawn ``min_stroke`` rather than the model
    attribute, so a model that silently drops the key cannot make the
    property vacuously true."""
    stroke = _length_or_none(draw, finite_only=finite_only)
    min_stroke = _length_or_none(draw, finite_only=finite_only)
    increment = _length_or_none(draw, finite_only=finite_only)
    fields: dict = {}
    # Only pass the new keys when set, so None rows have exactly the
    # pre-change shape.
    if min_stroke is not None:
        fields["min_stroke"] = min_stroke
    if increment is not None:
        fields["stroke_increment"] = increment
    actuator = LinearActuator(
        product_name="la-range",
        product_type="linear_actuator",
        manufacturer="TestVendor",
        part_number="la-range-pn",
        compatible_motor_mounts=["NEMA 23"],
        stroke=stroke,
        **fields,
    )
    return actuator, min_stroke


def _usable_mm(v: Optional[ValueUnit]) -> bool:
    return (
        v is not None
        and v.unit == "mm"
        and v.value is not None
        and math.isfinite(v.value)
    )


def _drawn_min_in_mm(drawn: Optional[ValueUnit]) -> Optional[float]:
    """The drawn min_stroke in mm per the contract factors, or None when
    the contract makes it absent (no value, non-length unit, non-finite)."""
    if drawn is None or drawn.value is None or drawn.unit not in _MM_PER_UNIT:
        return None
    mm = drawn.value * _MM_PER_UNIT[drawn.unit]
    return mm if math.isfinite(mm) else None


def _oracle_fits(
    stroke: Optional[ValueUnit],
    drawn_min: Optional[ValueUnit],
    model_min: Optional[ValueUnit],
    n: float,
) -> bool:
    """The stroke-range rule, written straight from the contract.

    The expected min is computed from the *drawn* value, so a model that
    silently drops or mis-converts min_stroke cannot make the property
    vacuously true; the exact boundary comparison then uses the model's
    rounded value, which must agree with the drawn one to rounding."""
    expected_min = _drawn_min_in_mm(drawn_min)
    if expected_min is None:
        assert not _usable_mm(model_min), (drawn_min, model_min)
    else:
        assert _usable_mm(model_min), (drawn_min, model_min)
        assert model_min.value == pytest.approx(expected_min, rel=1e-5, abs=1e-9), (
            drawn_min,
            model_min,
        )
    if not _usable_mm(stroke):
        return False
    if not stroke.value >= n:
        return False
    if expected_min is not None:
        return model_min.value <= n
    return True


class TestCompatibleActuatorsStrokeRangeContract:
    @given(
        rows=st.lists(_ranged_actuator_strategy(), max_size=8),
        n=_RANGE_VALUE,
    )
    @settings(
        max_examples=300,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_membership_iff_stroke_range_rule(
        self, rows: List[Tuple[LinearActuator, Optional[ValueUnit]]], n: float
    ) -> None:
        """For every actuator and every finite N: in the result <=> the rule.
        Covers both directions: a row the rule keeps must not be dropped,
        and a row it rejects must not leak through."""
        db = [a for a, _ in rows]
        result = compatible_actuators(db, min_stroke_mm=n)
        result_ids = {id(a) for a in result}
        for a, drawn_min in rows:
            expected = _oracle_fits(a.stroke, drawn_min, a.min_stroke, n)
            got = id(a) in result_ids
            assert got == expected, (
                f"N={n!r} stroke={a.stroke!r} min_stroke={drawn_min!r}: "
                f"returned={got} expected={expected}"
            )
        # Still a filter: order preserved, nothing invented.
        assert result == [a for a in db if id(a) in result_ids]

    @given(
        rows=st.lists(_ranged_actuator_strategy(), max_size=6),
        n=_RANGE_VALUE,
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_increment_never_changes_the_result(
        self, rows: List[Tuple[LinearActuator, Optional[ValueUnit]]], n: float
    ) -> None:
        db = [a for a, _ in rows]
        stripped = [a.model_copy(update={"stroke_increment": None}) for a in db]
        with_inc = [id(a) for a in compatible_actuators(db, min_stroke_mm=n)]
        without = [id(a) for a in compatible_actuators(stripped, min_stroke_mm=n)]
        pos_with = [[id(a) for a in db].index(i) for i in with_inc]
        pos_without = [[id(a) for a in stripped].index(i) for i in without]
        assert pos_with == pos_without

    @given(
        rows=st.lists(_ranged_actuator_strategy(finite_only=False), max_size=8),
        n=st.one_of(
            st.none(),
            _RANGE_VALUE,
            st.sampled_from([math.nan, math.inf, -math.inf]),
        ),
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_total_on_non_finite_values(
        self,
        rows: List[Tuple[LinearActuator, Optional[ValueUnit]]],
        n: Optional[float],
    ) -> None:
        """NaN / +-inf in stroke, min_stroke, increment or the floor never
        raise, and the result is still an order-preserving subset. A NaN
        min_stroke is unusable, so it never excludes a row whose max
        stroke clears a finite N."""
        db = [a for a, _ in rows]
        result = compatible_actuators(db, min_stroke_mm=n)
        input_ids = [id(a) for a in db]
        positions = [input_ids.index(id(a)) for a in result]
        assert positions == sorted(positions)
        if n is not None and math.isfinite(n):
            kept = {id(a) for a in result}
            for a, ms in rows:
                if (
                    _usable_mm(a.stroke)
                    and a.stroke.value >= n
                    and ms is not None
                    and ms.value is not None
                    and math.isnan(ms.value)
                ):
                    assert id(a) in kept, (
                        f"NaN min_stroke dropped a row: stroke={a.stroke!r} N={n}"
                    )


class TestCompatibleMotorsContract:
    @given(
        actuator=_actuator_strategy(),
        motor_db=st.lists(_motor_strategy(), max_size=8),
    )
    @settings(
        max_examples=100,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_output_is_subset_of_motor_db(
        self, actuator: LinearActuator, motor_db: List[Motor]
    ) -> None:
        result = compatible_motors(actuator, motor_db)
        assert isinstance(result, list)
        input_ids = [id(m) for m in motor_db]
        for motor in result:
            assert id(motor) in input_ids

    @given(motor_db=st.lists(_motor_strategy(), max_size=8))
    @settings(
        max_examples=50,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_actuator_with_no_mounts_returns_empty(self, motor_db: List[Motor]) -> None:
        """The "exclude on missing data" rule applied to the actuator
        side: an actuator with empty `compatible_motor_mounts` returns
        no candidates, never the full motor_db."""
        actuator = _linear_actuator(mounts=[])
        assert compatible_motors(actuator, motor_db) == []

    @given(
        actuator=_actuator_strategy(),
        motor_db=st.lists(_motor_strategy(), max_size=8),
    )
    @settings(
        max_examples=100,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_every_returned_motor_mount_is_compatible(
        self, actuator: LinearActuator, motor_db: List[Motor]
    ) -> None:
        """The core mount-precision rule: a returned motor must have a
        non-None mount that appears in the actuator's mount set. A
        permissive fallback here would silently mis-pair hardware."""
        actuator_mounts = set(actuator.compatible_motor_mounts or [])
        result = compatible_motors(actuator, motor_db)
        for motor in result:
            assert motor.motor_mount_pattern is not None
            assert motor.motor_mount_pattern in actuator_mounts


class TestCompatibleDrivesContract:
    @given(
        motor=_motor_strategy(),
        drive_db=st.lists(_drive_strategy(), max_size=8),
    )
    @settings(
        max_examples=100,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_output_is_subset_of_drive_db(
        self, motor: Motor, drive_db: List[Drive]
    ) -> None:
        result = compatible_drives(motor, drive_db)
        assert isinstance(result, list)
        input_ids = [id(d) for d in drive_db]
        for drive in result:
            assert id(drive) in input_ids

    @given(drive_db=st.lists(_drive_strategy(), max_size=8))
    @settings(
        max_examples=50,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_motor_missing_voltage_returns_empty(self, drive_db: List[Drive]) -> None:
        motor = _motor(
            rated_voltage=None,
            rated_current=ValueUnit(value=3.0, unit="A"),
        )
        assert compatible_drives(motor, drive_db) == []

    @given(drive_db=st.lists(_drive_strategy(), max_size=8))
    @settings(
        max_examples=50,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_motor_missing_current_returns_empty(self, drive_db: List[Drive]) -> None:
        motor = _motor(
            rated_voltage=MinMaxUnit(min=200, max=240, unit="V"),
            rated_current=None,
        )
        assert compatible_drives(motor, drive_db) == []


class TestCompatibleGearheadsContract:
    @given(
        motor=_motor_strategy(),
        gearhead_db=st.lists(_gearhead_strategy(), max_size=8),
    )
    @settings(
        max_examples=100,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_output_is_subset_of_gearhead_db(
        self, motor: Motor, gearhead_db: List[Gearhead]
    ) -> None:
        result = compatible_gearheads(motor, gearhead_db)
        assert isinstance(result, list)
        input_ids = [id(g) for g in gearhead_db]
        for gearhead in result:
            assert id(gearhead) in input_ids

    @given(gearhead_db=st.lists(_gearhead_strategy(), max_size=8))
    @settings(
        max_examples=50,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_motor_missing_physical_fields_returns_empty(
        self, gearhead_db: List[Gearhead]
    ) -> None:
        """The physical motor fields stay hard requirements: missing
        shaft, rated torque, or rated speed each empties the result.
        (Mount is deliberately NOT in this list since the 2026-07-25
        relaxation — vendors rarely publish mount patterns.)"""
        full = dict(
            shaft_dia=ValueUnit(value=14.0, unit="mm"),
            rated_torque=ValueUnit(value=1.0, unit="Nm"),
            rated_speed=ValueUnit(value=3000, unit="rpm"),
        )
        for hole in ("shaft_dia", "rated_torque", "rated_speed"):
            kwargs = {**full, hole: None}
            assert compatible_gearheads(_motor(**kwargs), gearhead_db) == []

    @given(
        motor=_motor_strategy(),
        gearhead_db=st.lists(_gearhead_strategy(), max_size=8),
    )
    @settings(
        max_examples=100,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )
    def test_no_returned_gearhead_contradicts_motor_mount(
        self, motor: Motor, gearhead_db: List[Gearhead]
    ) -> None:
        """Mount is contradiction-only (2026-07-25 relaxation): a
        returned gearhead either has no mount list, or the motor has
        no pattern, or the pattern is in the list. A published
        mismatch must never be returned."""
        result = compatible_gearheads(motor, gearhead_db)
        for gearhead in result:
            if motor.motor_mount_pattern is None or not gearhead.input_motor_mount:
                continue
            assert motor.motor_mount_pattern in gearhead.input_motor_mount


# ---------------------------------------------------------------------------
# Internal predicates — None-path contract tests.
# ---------------------------------------------------------------------------


class TestInternalPredicatesNeverRaiseOnNoneInputs:
    """The internal predicates are typed as ``Optional[...]`` and the
    public queries call them without try/except. The contract is
    narrower than ``_scalar``'s — they take only ``None`` or
    well-typed Pydantic instances — but the ``None`` path must be
    routinely tested for the documented missing-data rule.
    """

    def test_value_in_range_none_none(self) -> None:
        assert _value_in_range(None, None) is False

    def test_range_within_none_none(self) -> None:
        assert _range_within(None, None) is False

    def test_value_gte_none_none(self) -> None:
        assert _value_gte(None, None) is False

    def test_shaft_compatible_none_none(self) -> None:
        assert _shaft_compatible(None, None) is False

    @given(floor=_FINITE_SCALARS, unit=_CANONICAL_UNITS)
    @settings(max_examples=50, deadline=None)
    def test_meets_floor_none_value(self, floor: float, unit: str) -> None:
        assert _meets_floor(None, floor, unit) is False


class TestLengthMismatchContract:
    """`_length_mismatch` — the predicate behind `mounting_conflicts`'
    bolt-circle/bolt-hole/pilot-diameter checks. Same shape as
    `_shaft_compatible`'s contract tests above: total, missing-data-safe,
    unit-aware.
    """

    @given(
        a=st.one_of(st.none(), _value_unit()),
        b=st.one_of(st.none(), _value_unit()),
    )
    @settings(
        max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow]
    )
    def test_never_raises_returns_bool(
        self, a: Optional[ValueUnit], b: Optional[ValueUnit]
    ) -> None:
        try:
            result = _length_mismatch(a, b)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"_length_mismatch raised {type(exc).__name__}: {exc!r}\n"
                f"a={a!r}, b={b!r}"
            )
        assert isinstance(result, bool)

    @given(v=_value_unit())
    @settings(max_examples=100, deadline=None)
    def test_none_inputs_are_never_a_mismatch(self, v: ValueUnit) -> None:
        assert _length_mismatch(None, v) is False
        assert _length_mismatch(v, None) is False
        assert _length_mismatch(None, None) is False

    @given(a=_value_unit(), b=_value_unit())
    @settings(max_examples=200, deadline=None)
    def test_unit_mismatch_is_never_a_mismatch(
        self, a: ValueUnit, b: ValueUnit
    ) -> None:
        if a.unit == b.unit:
            return
        assert _length_mismatch(a, b) is False

    @given(v=_value_unit())
    @settings(max_examples=100, deadline=None)
    def test_reflexive_on_finite(self, v: ValueUnit) -> None:
        assert _length_mismatch(v, v) is False

    @given(v=_value_unit(), tolerance=st.floats(min_value=0.11, max_value=1e6))
    @settings(max_examples=200, deadline=None)
    def test_beyond_default_tolerance_is_flagged(
        self, v: ValueUnit, tolerance: float
    ) -> None:
        shifted = ValueUnit(value=v.value + tolerance, unit=v.unit)
        assert _length_mismatch(v, shifted) is True


@st.composite
def _flange_strategy(draw: st.DrawFn) -> FlangeMountingDimensions:
    """Adversarial-ish FlangeMountingDimensions: every field independently
    present or absent, so `mounting_conflicts` sees every combination of
    known/missing sub-fields on both sides of the comparison."""
    return FlangeMountingDimensions(
        bolt_circle_diameter=draw(st.one_of(st.none(), _value_unit())),
        bolt_hole_diameter=draw(st.one_of(st.none(), _value_unit())),
        bolt_hole_count=draw(
            st.one_of(st.none(), st.integers(min_value=0, max_value=20))
        ),
        pilot_diameter=draw(st.one_of(st.none(), _value_unit())),
        pilot_depth=draw(st.one_of(st.none(), _value_unit())),
        mounting_standard=draw(
            st.one_of(
                st.none(), st.sampled_from(["NEMA", "IEC", "JIS", "DIN", "proprietary"])
            )
        ),
    )


class TestMountingConflictsContract:
    """`mounting_conflicts` — every input combination must be total
    (never raise) and every reported conflict must name a real
    difference, never a coincidence of missing data on either side.
    """

    @given(
        motor_shaft=st.one_of(st.none(), _value_unit()),
        gearhead_shaft=st.one_of(st.none(), _value_unit()),
        motor_mount=st.one_of(
            st.none(), st.sampled_from(["NEMA 23", "NEMA 34", "IEC 80"])
        ),
        gearhead_mounts=st.one_of(
            st.none(),
            st.lists(st.sampled_from(["NEMA 23", "NEMA 34", "IEC 80"]), max_size=3),
        ),
        motor_flange=st.one_of(st.none(), _flange_strategy()),
        gearhead_flange=st.one_of(st.none(), _flange_strategy()),
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_never_raises_returns_list_of_str(
        self,
        motor_shaft: Optional[ValueUnit],
        gearhead_shaft: Optional[ValueUnit],
        motor_mount: Optional[str],
        gearhead_mounts: Optional[list],
        motor_flange: Optional[FlangeMountingDimensions],
        gearhead_flange: Optional[FlangeMountingDimensions],
    ) -> None:
        motor = Motor(
            product_name="M",
            manufacturer="TestVendor",
            shaft_diameter=motor_shaft,
            motor_mount_pattern=motor_mount,
            mounting_flange=motor_flange,
        )
        gear = Gearhead(
            product_name="G",
            manufacturer="TestVendor",
            input_shaft_diameter=gearhead_shaft,
            input_motor_mount=gearhead_mounts,
            input_mounting_flange=gearhead_flange,
        )
        try:
            result = mounting_conflicts(motor, gear)
        except Exception as exc:  # pragma: no cover
            pytest.fail(f"mounting_conflicts raised {type(exc).__name__}: {exc!r}")
        assert isinstance(result, list)
        assert all(isinstance(c, str) for c in result)

    def test_both_sides_empty_reports_nothing(self) -> None:
        motor = Motor(product_name="M", manufacturer="TestVendor")
        gear = Gearhead(product_name="G", manufacturer="TestVendor")
        assert mounting_conflicts(motor, gear) == []


# ---------------------------------------------------------------------------
# stroke_distribution_positions — the BUILD.md badge ranker.
#
# Its own strategies rather than `_actuator_strategy`: the contract that
# matters here is about *co-occurrence* (several actuators sharing a
# bucket, mixed alongside unbadgeable ones), and a strategy that draws
# each spec field independently across a wide float range almost never
# produces two equal buckets in one example.
# ---------------------------------------------------------------------------


_BUCKETABLE_STROKE = st.builds(
    lambda v: ValueUnit(value=v, unit="mm"),
    # A small value pool so distinct actuators land in shared buckets
    # often enough for the ranking contract to actually be exercised.
    st.sampled_from([50.0, 100.0, 100.4, 200.0, 200.5, 201.0, 500.0, 1000.0]),
)

# A unitless or non-finite stroke can't reach the ranker through a
# validated LinearActuator — the Length BeforeValidator rejects both —
# so those shapes are exercised against `_stroke_bucket` directly below
# rather than smuggled in through a model the field guard already
# forbids.
_UNBUCKETABLE_STROKE = st.one_of(
    st.none(),
    st.builds(lambda v: ValueUnit(value=v, unit="in"), st.floats(1, 100)),
)


@st.composite
def _badge_actuator_strategy(draw: st.DrawFn) -> LinearActuator:
    stroke = draw(st.one_of(_BUCKETABLE_STROKE, _UNBUCKETABLE_STROKE))
    return _linear_actuator(mounts=["NEMA 23"], stroke=stroke)


def _bucketable(a: LinearActuator) -> bool:
    return (
        a.stroke is not None
        and a.stroke.value is not None
        and a.stroke.unit == "mm"
        and math.isfinite(a.stroke.value)
    )


class TestStrokeDistributionPositionsContract:
    """Contract: total, positionally aligned, internally consistent,
    deterministic. The badge is user-facing text ("3rd most common
    stroke"), so an off-by-one or a drifting rank is a visible lie about
    the catalogue rather than a silent filter miss."""

    @given(candidates=st.lists(_badge_actuator_strategy(), max_size=12))
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_never_raises_and_is_positionally_aligned(
        self, candidates: List[LinearActuator]
    ) -> None:
        try:
            positions = stroke_distribution_positions(candidates)
        except Exception as exc:  # pragma: no cover
            pytest.fail(
                f"stroke_distribution_positions raised {type(exc).__name__}: {exc!r}"
            )

        assert len(positions) == len(candidates)
        for actuator, position in zip(candidates, positions):
            # A badge appears exactly when the row carries a bucketable
            # stroke — never on a row the UI has nothing to say about.
            assert (position is not None) == _bucketable(actuator)
            if position is None:
                continue
            assert position["spec"] == "stroke"
            assert isinstance(position["rank"], int)
            assert isinstance(position["cluster_count"], int)
            assert position["rank"] >= 1
            assert 1 <= position["cluster_count"] <= len(candidates)

    @given(candidates=st.lists(_badge_actuator_strategy(), max_size=12))
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_cluster_count_matches_the_candidate_set(
        self, candidates: List[LinearActuator]
    ) -> None:
        positions = stroke_distribution_positions(candidates)

        badged = [(a, p) for a, p in zip(candidates, positions) if p is not None]
        by_bucket: dict[int, list[Any]] = {}
        for actuator, position in badged:
            assert actuator.stroke is not None and actuator.stroke.value is not None
            bucket = math.floor(actuator.stroke.value + 0.5)
            by_bucket.setdefault(bucket, []).append(position)

        for bucket, members in by_bucket.items():
            # Every row in a bucket reports the same rank and the same
            # size, and that size is the bucket's real membership.
            assert len({m["rank"] for m in members}) == 1
            assert len({m["cluster_count"] for m in members}) == 1
            assert members[0]["cluster_count"] == len(members)

        # Ranks are a contiguous 1..K over the distinct buckets — no
        # gaps, no duplicates across different clusters.
        ranks = sorted(members[0]["rank"] for members in by_bucket.values())
        assert ranks == list(range(1, len(by_bucket) + 1))

    @given(candidates=st.lists(_badge_actuator_strategy(), max_size=12))
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_bigger_clusters_never_rank_worse(
        self, candidates: List[LinearActuator]
    ) -> None:
        positions = [p for p in stroke_distribution_positions(candidates) if p]

        for a in positions:
            for b in positions:
                if a["cluster_count"] > b["cluster_count"]:
                    assert a["rank"] < b["rank"]

    @given(candidates=st.lists(_badge_actuator_strategy(), max_size=12))
    @settings(
        max_examples=100,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_deterministic_across_calls(self, candidates: List[LinearActuator]) -> None:
        # Equal-size clusters tie-break on the stroke value, so repeated
        # calls with the same candidate set must agree exactly.
        assert stroke_distribution_positions(
            candidates
        ) == stroke_distribution_positions(candidates)

    def test_empty_candidate_set(self) -> None:
        assert stroke_distribution_positions([]) == []


class TestStrokeBucketGuard:
    """`_stroke_bucket` is the ranker's only input guard. The model's
    Length validator happens to reject unitless and non-finite strokes
    today, so these shapes can't arrive through a validated actuator —
    but the guard is what makes the ranker total if that ever changes,
    and an unguarded `math.floor(nan)` raises."""

    @given(
        value=st.one_of(
            st.none(),
            st.floats(allow_nan=True, allow_infinity=True),
        ),
        unit=st.one_of(st.none(), st.sampled_from(["mm", "in", "m", "", "MM"])),
    )
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    def test_never_raises_returns_int_or_none(
        self, value: Optional[float], unit: Optional[str]
    ) -> None:
        raw = ValueUnit.model_construct(value=value, unit=unit)
        try:
            result = _stroke_bucket(raw)
        except Exception as exc:  # pragma: no cover
            pytest.fail(f"_stroke_bucket raised {type(exc).__name__}: {exc!r}")

        assert result is None or isinstance(result, int)
        if unit != "mm" or value is None or not math.isfinite(value):
            assert result is None

    def test_none_input(self) -> None:
        assert _stroke_bucket(None) is None

    @pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
    def test_non_finite_gets_no_bucket(self, value: float) -> None:
        # Regression pin: `math.floor(float('nan'))` raises ValueError
        # and `math.floor(float('inf'))` raises OverflowError — either
        # would take down the whole actuators response.
        raw = ValueUnit.model_construct(value=value, unit="mm")
        assert _stroke_bucket(raw) is None
