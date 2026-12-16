"""Property tests for specodex.admin.unit_migration.plan_unit_update.

``plan_unit_update`` eats raw DynamoDB rows that were written from LLM
output. Contract, for ANY row shaped like DynamoDB returns it:

1. Never raises; returns ``(dict, list)``.
2. ``to_set`` and ``to_remove`` are disjoint, and every attribute in either
   is a top-level dict-with-"unit" attribute of the row AND a field of the
   row's product model. PK/SK/product_name/dimensions/unknown extras never
   appear.
3. ``to_set`` values are JSON-able (no Decimal).
4. Rows of a type outside the model registry plan nothing.
5. Applying the plan (floats stored as Decimal) and re-planning yields
   ``({}, [])`` — the migration is idempotent.
6. Pure: the input row is not mutated.
"""

from __future__ import annotations

import copy
import json
import logging
from decimal import Decimal

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from specodex.admin.unit_migration import plan_unit_update
from specodex.models.electric_cylinder import ElectricCylinder
from specodex.models.linear_actuator import LinearActuator

MODELS = {"linear_actuator": LinearActuator, "electric_cylinder": ElectricCylinder}

# Model fields that are not ValueUnit / MinMaxUnit: a {"value", "unit"} dict
# stored there must never be planned (and must not crash planning).
NON_MEASUREMENT_FIELDS = {
    "ip_rating",
    "series",
    "cleanroom_class",
    "encoder_feedback_support",
    "compatible_motor_mounts",
    "motor_type",
    "fieldbus",
    "type",
    "actuation_mechanism",
}

# Fields this change canonicalises, plus temperature/torque that already were.
IN_SCOPE = {
    "linear_actuator": [
        "stroke",
        "min_stroke",
        "stroke_increment",
        "positioning_repeatability",
        "screw_diameter",
        "backlash",
        "lead_screw_pitch",
        "max_linear_speed",
        "max_acceleration",
        "operating_humidity_range",
        "operating_temp",
        "static_allowable_moment_pitching",
    ],
    "electric_cylinder": [
        "stroke",
        "min_stroke",
        "stroke_increment",
        "positioning_repeatability",
        "backlash",
        "lead_screw_pitch",
        "max_linear_speed",
        "noise_level",
        "service_life",
        "operating_temp",
    ],
}

UNITS = st.one_of(
    st.sampled_from(
        [
            "mm",
            "m",
            "cm",
            "in",
            "inch",
            "ft",
            "μm",
            "µm",
            "um",
            " in ",
            "mm/rev",
            "in/rev",
            "mm/s",
            "mm/sec",
            "cm/s",
            "m/s",
            "m/sec",
            "m/min",
            "in/s",
            "in/sec",
            "ips",
            "m/s²",
            "m/s2",
            "m/s^2",
            "mm/s²",
            "mm/s2",
            "mm/s^2",
            "G",
            "g",
            "RPM",
            "rpm",
            "arcmin",
            "dB",
            "dBA",
            "dB(A)",
            "%",
            "%RH",
            "hours",
            "cycles",
            "km",
            "million welds",
            "kg",
            "lb",
            "N",
            "kN",
            "lbf",
            "Nm",
            "N-m",
            "lb-in",
            "C",
            "F",
            "°C",
            "inches",
            "mm/s/s",
            "",
            "mm/min",
            "in/min",
            "ft/min",
            "fpm",
            "m/sec²",
            "mm/sec2",
            "in/s²",
            "in/sec²",
            "dB (A)",
            "dBa",
            "% RH",
            "%rh",
        ]
    ),
    st.text(max_size=8),
)
# What DynamoDB can hand back: finite Decimals within its precision.
DDB_NUMBER = st.decimals(
    min_value=Decimal("-1e9"),
    max_value=Decimal("1e9"),
    allow_nan=False,
    allow_infinity=False,
    places=4,
)
DDB_SCALAR = st.one_of(DDB_NUMBER, st.text(max_size=8), st.booleans(), st.none())
SPEC_ATTR = st.one_of(
    st.builds(lambda v, u: {"value": v, "unit": u}, DDB_SCALAR, UNITS),
    st.builds(lambda v, u: {"value": v, "unit": u}, DDB_NUMBER, UNITS),
    st.builds(
        lambda lo, hi, u: {"min": lo, "max": hi, "unit": u},
        DDB_NUMBER,
        DDB_NUMBER,
        UNITS,
    ),
    st.builds(lambda u: {"unit": u}, UNITS),
    DDB_SCALAR,
    st.lists(DDB_SCALAR, max_size=2),
)


@st.composite
def ddb_rows(draw, in_scope_only: bool = False):
    ptype = draw(
        st.sampled_from(["linear_actuator", "electric_cylinder"])
        if in_scope_only
        else st.sampled_from(
            ["linear_actuator", "electric_cylinder", "motor", "bogus", None, 7]
        )
    )
    row = {
        "PK": f"PRODUCT#{str(ptype).upper()}",
        "SK": "PRODUCT#x",
        "product_name": "X",
        "manufacturer": "Acme",
    }
    if ptype is not None or draw(st.booleans()):
        row["product_type"] = ptype
    if in_scope_only:
        names = IN_SCOPE[ptype]
    else:
        names = sorted(
            set(IN_SCOPE["linear_actuator"])
            | set(IN_SCOPE["electric_cylinder"])
            | {"dimensions", "weight", "max_dimension", "mystery", "rated_torque"}
            | NON_MEASUREMENT_FIELDS
        )
    attrs = draw(
        st.dictionaries(st.sampled_from(names), SPEC_ATTR, max_size=6)
        if not in_scope_only
        else st.dictionaries(
            st.sampled_from(names),
            st.one_of(
                st.builds(lambda v, u: {"value": v, "unit": u}, DDB_NUMBER, UNITS),
                st.builds(
                    lambda lo, hi, u: {"min": lo, "max": hi, "unit": u},
                    DDB_NUMBER,
                    DDB_NUMBER,
                    UNITS,
                ),
            ),
            max_size=6,
        )
    )
    row.update(attrs)
    return row


def _to_ddb(v):
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        return Decimal(str(v))
    if isinstance(v, dict):
        return {k: _to_ddb(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_to_ddb(x) for x in v]
    return v


def _has_decimal(obj) -> bool:
    if isinstance(obj, Decimal):
        return True
    if isinstance(obj, dict):
        return any(_has_decimal(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_decimal(v) for v in obj)
    return False


@pytest.fixture(autouse=True)
def _silence_validation_logs():
    logging.disable(logging.WARNING)
    yield
    logging.disable(logging.NOTSET)


@pytest.mark.unit
class TestPlanProperties:
    @settings(max_examples=200, suppress_health_check=[HealthCheck.too_slow])
    @given(row=ddb_rows())
    def test_shape_and_scope(self, row) -> None:
        before = copy.deepcopy(row)
        to_set, to_remove = plan_unit_update(row)

        assert row == before, "plan_unit_update mutated its input"
        assert isinstance(to_set, dict) and isinstance(to_remove, list)
        assert not (set(to_set) & set(to_remove)), (to_set, to_remove)
        assert len(to_remove) == len(set(to_remove)), to_remove

        ptype = row.get("product_type")
        model = MODELS.get(ptype) if isinstance(ptype, str) else None
        touched = set(to_set) | set(to_remove)
        if ptype in (None, "bogus", 7):
            assert touched == set(), (row, to_set, to_remove)
        for attr in touched:
            assert attr in row, attr
            assert isinstance(row[attr], dict) and "unit" in row[attr], (
                attr,
                row[attr],
            )
            assert attr not in {
                "PK",
                "SK",
                "product_name",
                "dimensions",
                "weight",
                "max_dimension",
                "mystery",
                *NON_MEASUREMENT_FIELDS,
            }
            if model is not None:
                assert attr in model.model_fields, attr

        assert not _has_decimal(to_set), to_set
        json.dumps(to_set)

    @settings(max_examples=200, suppress_health_check=[HealthCheck.too_slow])
    @given(row=ddb_rows(in_scope_only=True))
    def test_apply_then_replan_is_empty(self, row) -> None:
        to_set, to_remove = plan_unit_update(row)
        applied = {k: v for k, v in row.items() if k not in to_remove}
        applied.update({k: _to_ddb(v) for k, v in to_set.items()})
        again = plan_unit_update(applied)
        assert again == ({}, []), (row, to_set, to_remove, again)
