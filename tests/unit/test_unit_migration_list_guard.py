"""normalize-units never plans a list-typed field.

Contract: plan_unit_update only plans attributes whose model field is a
ValueUnit / MinMaxUnit. A field whose annotation is a list at any level
(``List[...]``, ``Optional[List[...]]``) is never in to_set or to_remove,
even when a stray ``{"value", "unit"}`` dict is stored there, and planning
does not raise. The CLI restricts ``--type``, but plan_unit_update and
migrate_units(product_types=...) reach every product type, so the guard
must hold for all of them (e.g. Drive.input_voltage_frequency and
Drive.switching_frequency, both Optional[List[...]]).

migrate_units runs against moto DynamoDB (real boto3 request path).
"""

from __future__ import annotations

import typing
from decimal import Decimal

import pytest

from specodex.admin.unit_migration import migrate_units, plan_unit_update
from specodex.config import SCHEMA_CHOICES

D = Decimal
STRAY = {"value": D("50"), "unit": "Hz"}


def _has_list(annotation) -> bool:
    if typing.get_origin(annotation) in (list, typing.List):
        return True
    return any(_has_list(a) for a in typing.get_args(annotation))


LIST_FIELDS = sorted(
    (ptype, name)
    for ptype, model in SCHEMA_CHOICES.items()
    for name, info in model.model_fields.items()
    if _has_list(info.annotation)
)


def _row(ptype: str, sk: str = "x", **attrs) -> dict:
    return {
        "PK": f"PRODUCT#{ptype.upper()}",
        "SK": f"PRODUCT#{sk}",
        "product_type": ptype,
        "product_name": "X",
        "manufacturer": "Acme",
        **attrs,
    }


@pytest.mark.unit
class TestPlanSkipsListFields:
    def test_registry_has_the_drive_list_fields(self) -> None:
        # Guard against the parametrisation going vacuous.
        assert ("drive", "input_voltage_frequency") in LIST_FIELDS
        assert ("drive", "switching_frequency") in LIST_FIELDS

    @pytest.mark.parametrize("attr", ["input_voltage_frequency", "switching_frequency"])
    def test_drive_stray_unit_dict_on_list_field(self, attr) -> None:
        to_set, to_remove = plan_unit_update(_row("drive", **{attr: dict(STRAY)}))
        assert attr not in to_set and attr not in to_remove, (to_set, to_remove)

    @pytest.mark.parametrize(
        "ptype,attr", LIST_FIELDS, ids=[f"{p}.{a}" for p, a in LIST_FIELDS]
    )
    def test_any_list_field_never_planned(self, ptype, attr) -> None:
        to_set, to_remove = plan_unit_update(_row(ptype, **{attr: dict(STRAY)}))
        assert attr not in to_set and attr not in to_remove, (to_set, to_remove)

    @pytest.mark.parametrize(
        "ptype,attr", LIST_FIELDS, ids=[f"{p}.{a}" for p, a in LIST_FIELDS]
    )
    def test_any_list_field_min_max_shape_never_planned(self, ptype, attr) -> None:
        stray = {"min": D("50"), "max": D("60"), "unit": "Hz"}
        to_set, to_remove = plan_unit_update(_row(ptype, **{attr: stray}))
        assert attr not in to_set and attr not in to_remove, (to_set, to_remove)


@pytest.mark.unit
class TestMigrateSkipsListFields:
    def test_drive_row_left_untouched(self, dynamodb_table) -> None:
        row = _row(
            "drive",
            "d1",
            input_voltage_frequency=dict(STRAY),
            switching_frequency=dict(STRAY),
        )
        dynamodb_table.put_item(Item=row)

        r = migrate_units(dynamodb_table, product_types=("drive",), apply=True)

        d = r.to_dict()
        assert (r.planned, r.written, r.conflicts) == (0, 0, 0), d
        for attr in ("input_voltage_frequency", "switching_frequency"):
            assert r.dropped.get(attr, 0) == 0, d
        got = dynamodb_table.get_item(Key={"PK": row["PK"], "SK": row["SK"]})["Item"]
        assert got == row
