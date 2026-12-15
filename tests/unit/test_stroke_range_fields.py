"""Configurable-stroke fields on LinearActuator and ElectricCylinder.

Contract (stroke-range feature, 2026-12-14): both models gain two optional
``Length`` fields beside ``stroke`` (which still means the maximum):

- ``min_stroke``       — shortest orderable stroke of the series.
- ``stroke_increment`` — step between orderable strokes, when printed.

Both default to ``None`` so rows written before the change still load, and
both go through exactly the same ``Length`` coercion as ``stroke``. The
coercion itself is pinned elsewhere (``test_models_common.py``); here the
contract is *parity with stroke*, checked differentially on the same input.
"""

from __future__ import annotations

import json

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from specodex.models.common import ValueUnit
from specodex.models.electric_cylinder import ElectricCylinder
from specodex.models.linear_actuator import LinearActuator

MFG = "TestMfg"
NEW_FIELDS = ("min_stroke", "stroke_increment")

MODELS = [
    pytest.param(LinearActuator, "linear_actuator", id="linear_actuator"),
    pytest.param(ElectricCylinder, "electric_cylinder", id="electric_cylinder"),
]


def _make(model, ptype: str, **fields):
    return model(
        product_name="Series X",
        manufacturer=MFG,
        product_type=ptype,
        part_number="PN-X",
        **fields,
    )


@pytest.mark.unit
@pytest.mark.parametrize("model,ptype", MODELS)
class TestStrokeRangeFields:
    def test_fields_are_declared_on_the_model(self, model, ptype) -> None:
        for name in NEW_FIELDS:
            assert name in model.model_fields, f"{model.__name__} lacks {name}"

    def test_fields_default_to_none(self, model, ptype) -> None:
        p = _make(model, ptype, stroke={"value": 500, "unit": "mm"})
        assert p.min_stroke is None
        assert p.stroke_increment is None
        # stroke still means the maximum and is untouched.
        assert p.stroke == ValueUnit(value=500, unit="mm")

    @pytest.mark.parametrize(
        "raw",
        [
            {"value": 50, "unit": "mm"},
            "50;mm",
            "50 mm",
        ],
    )
    def test_accepts_mm_in_every_shape_stroke_accepts(self, model, ptype, raw) -> None:
        p = _make(
            model,
            ptype,
            stroke={"value": 1000, "unit": "mm"},
            min_stroke=raw,
            stroke_increment=raw,
        )
        assert p.min_stroke == ValueUnit(value=50, unit="mm")
        assert p.stroke_increment == ValueUnit(value=50, unit="mm")

    def test_full_range_round_trips_through_json(self, model, ptype) -> None:
        p = _make(
            model,
            ptype,
            stroke={"value": 800, "unit": "mm"},
            min_stroke={"value": 100, "unit": "mm"},
            stroke_increment={"value": 50, "unit": "mm"},
        )
        again = model.model_validate(json.loads(p.model_dump_json()))
        assert again.min_stroke == ValueUnit(value=100, unit="mm")
        assert again.stroke_increment == ValueUnit(value=50, unit="mm")
        assert again.stroke == ValueUnit(value=800, unit="mm")

    def test_dump_carries_the_new_keys(self, model, ptype) -> None:
        p = _make(
            model,
            ptype,
            min_stroke={"value": 100, "unit": "mm"},
            stroke_increment={"value": 50, "unit": "mm"},
        )
        dumped = p.model_dump()
        assert dumped["min_stroke"] == {"value": 100.0, "unit": "mm"}
        assert dumped["stroke_increment"] == {"value": 50.0, "unit": "mm"}

    def test_old_row_without_new_fields_still_validates(self, model, ptype) -> None:
        # Shape of a row written before the change: stroke only, no
        # min_stroke / stroke_increment keys at all.
        old_row = {
            "product_name": "Legacy",
            "manufacturer": MFG,
            "product_type": ptype,
            "part_number": "PN-OLD",
            "stroke": {"value": 300, "unit": "mm"},
        }
        p = model.model_validate(old_row)
        assert p.stroke == ValueUnit(value=300, unit="mm")
        assert p.min_stroke is None
        assert p.stroke_increment is None

    def test_explicit_nulls_validate(self, model, ptype) -> None:
        p = model.model_validate(
            {
                "product_name": "Nulls",
                "manufacturer": MFG,
                "product_type": ptype,
                "min_stroke": None,
                "stroke_increment": None,
            }
        )
        assert p.min_stroke is None
        assert p.stroke_increment is None

    @pytest.mark.parametrize(
        "raw",
        [
            "N/A",
            "null",
            "",
            {"value": 5},  # no unit
            {"value": 5, "unit": "kg"},  # wrong family
            "5;kg",
        ],
    )
    def test_garbage_is_handled_like_stroke(self, model, ptype, raw) -> None:
        """Placeholder / wrong-family input lands wherever stroke lands —
        it must not raise for min_stroke when it doesn't raise for stroke."""
        ref = _make(model, ptype, stroke=raw).stroke
        p = _make(model, ptype, min_stroke=raw, stroke_increment=raw)
        assert p.min_stroke == ref
        assert p.stroke_increment == ref


# Inputs a vendor sheet / Gemini plausibly emits for a length. Includes
# non-mm units so the parity check covers whatever unit normalisation the
# Length type does (the brief says "same unit normalisation as stroke").
_LENGTH_INPUTS = st.one_of(
    st.none(),
    st.builds(
        lambda v, u: {"value": v, "unit": u},
        st.floats(min_value=-1e6, max_value=1e6, allow_nan=False),
        st.sampled_from(
            ["mm", "in", "inch", "cm", "m", "µm", "μm", "um", "ft", "kg", ""]
        ),
    ),
    st.builds(
        lambda v, u: f"{v};{u}",
        st.integers(min_value=0, max_value=5000),
        st.sampled_from(["mm", "in", "cm", "m", "N"]),
    ),
    st.sampled_from(["N/A", "null", "-", "TBD", "50-1000 mm", "50 to 1000;mm"]),
)


@pytest.mark.unit
class TestStrokeRangeParityProperty:
    @given(raw=_LENGTH_INPUTS, which=st.sampled_from(NEW_FIELDS))
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    @pytest.mark.parametrize("model,ptype", MODELS)
    def test_new_fields_coerce_exactly_like_stroke(
        self, model, ptype, raw, which
    ) -> None:
        """Differential: for any input, the new field either raises
        exactly when stroke raises, or ends up equal to what stroke ends
        up as. ``stroke_increment`` and ``min_stroke`` are the same Length
        type as ``stroke``."""
        try:
            expected = _make(model, ptype, stroke=raw).stroke
            stroke_err = None
        except Exception as e:  # noqa: BLE001 - parity on the exception type
            expected, stroke_err = None, type(e)

        try:
            got = getattr(_make(model, ptype, **{which: raw}), which)
            field_err = None
        except Exception as e:  # noqa: BLE001
            got, field_err = None, type(e)

        assert field_err == stroke_err, (raw, which, field_err, stroke_err)
        assert got == expected, (raw, which, got, expected)
