"""Unit migration: rewrite stored linear_actuator / electric_cylinder spec
attributes into the canonical units the models now produce.

Runs against moto DynamoDB (real boto3 request path, condition
expressions included), not a mocked client.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from botocore.exceptions import ClientError

from cli.admin import build_parser
from specodex.admin.unit_migration import migrate_units, plan_unit_update
from specodex.models.linear_actuator import LinearActuator

D = Decimal


def _la(sk: str, **attrs) -> dict:
    return {
        "PK": "PRODUCT#LINEAR_ACTUATOR",
        "SK": f"PRODUCT#{sk}",
        "product_type": "linear_actuator",
        "product_name": f"LA-{sk}",
        "manufacturer": "Acme",
        **attrs,
    }


def _ec(sk: str, **attrs) -> dict:
    return {
        "PK": "PRODUCT#ELECTRIC_CYLINDER",
        "SK": f"PRODUCT#{sk}",
        "product_type": "electric_cylinder",
        "product_name": f"EC-{sk}",
        "manufacturer": "Acme",
        **attrs,
    }


LA_INCH = _la(
    "inch",
    stroke={"value": D("3"), "unit": "in"},
    max_linear_speed={"value": D("100"), "unit": "mm/sec"},
    max_acceleration={"value": D("1"), "unit": "G"},
    positioning_repeatability={"value": D("0.02"), "unit": "mm"},  # canonical
)
LA_RPM = _la(
    "rpm",
    stroke={"value": D("100"), "unit": "mm"},
    max_linear_speed={"value": D("3000"), "unit": "RPM"},
)
LA_CANONICAL = _la(
    "canon",
    stroke={"value": D("76.2"), "unit": "mm"},
    max_linear_speed={"value": D("500"), "unit": "mm/s"},
    max_acceleration={"value": D("9.80665"), "unit": "m/s²"},
    operating_temp={"min": D("0"), "max": D("40"), "unit": "°C"},
)
EC_MIXED = _ec(
    "mixed",
    stroke={"value": D("12"), "unit": "in"},
    lead_screw_pitch={"value": D("0.2"), "unit": "in/rev"},
    noise_level={"value": D("60"), "unit": "Nm"},
    service_life={"value": D("5000"), "unit": "km"},
)
MOTOR = {
    "PK": "PRODUCT#MOTOR",
    "SK": "PRODUCT#m1",
    "product_type": "motor",
    "product_name": "M",
    "manufacturer": "Acme",
    "rated_torque": {"value": D("5"), "unit": "N-m"},
}
DATASHEET = {
    "PK": "DATASHEET#LINEAR_ACTUATOR",
    "SK": "DATASHEET#x",
    "product_type": "linear_actuator",
    "stroke": {"value": D("3"), "unit": "in"},
}


def _is_jsonable_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, (bool, Decimal))


def _assert_no_decimal(obj) -> None:
    if isinstance(obj, dict):
        for v in obj.values():
            _assert_no_decimal(v)
    elif isinstance(obj, list):
        for v in obj:
            _assert_no_decimal(v)
    else:
        assert not isinstance(obj, Decimal), f"Decimal leaked into plan: {obj!r}"


# ------------------------------------------------------------------ plan


@pytest.mark.unit
class TestPlan:
    def test_inch_row(self) -> None:
        to_set, to_remove = plan_unit_update(LA_INCH)
        assert to_remove == []
        assert set(to_set) == {"stroke", "max_linear_speed", "max_acceleration"}
        assert to_set["stroke"] == {"value": 76.2, "unit": "mm"}
        assert to_set["max_linear_speed"] == {"value": 100.0, "unit": "mm/s"}
        assert to_set["max_acceleration"] == {"value": 9.80665, "unit": "m/s²"}
        _assert_no_decimal(to_set)
        json.dumps(to_set)

    def test_rpm_speed_removed(self) -> None:
        assert plan_unit_update(LA_RPM) == ({}, ["max_linear_speed"])

    def test_canonical_row_is_noop(self) -> None:
        assert plan_unit_update(LA_CANONICAL) == ({}, [])

    def test_decimal_equal_to_planned_float_is_not_an_update(self) -> None:
        row = _la("dec", stroke={"value": D("76.2"), "unit": "mm"})
        assert plan_unit_update(row) == ({}, [])

    def test_electric_cylinder_row(self) -> None:
        to_set, to_remove = plan_unit_update(EC_MIXED)
        assert to_remove == ["noise_level"]
        assert to_set["stroke"] == {"value": 304.8, "unit": "mm"}
        assert to_set["lead_screw_pitch"] == {"value": 5.08, "unit": "mm"}
        assert "service_life" not in to_set  # km passes unchanged
        assert set(to_set) == {"stroke", "lead_screw_pitch"}

    def test_fahrenheit_range(self) -> None:
        row = _la("f", operating_temp={"min": D("32"), "max": D("104"), "unit": "F"})
        to_set, to_remove = plan_unit_update(row)
        assert to_remove == []
        out = to_set["operating_temp"]
        assert out["unit"] == "°C"
        assert out["min"] == pytest.approx(0.0, abs=1e-9)
        assert out["max"] == pytest.approx(40.0)
        _assert_no_decimal(out)

    def test_multiple_removals(self) -> None:
        row = _la(
            "garbage",
            max_linear_speed={"value": D("3000"), "unit": "rpm"},
            operating_humidity_range={"value": D("85"), "unit": "N"},
            stroke={"value": D("5"), "unit": "N"},
        )
        to_set, to_remove = plan_unit_update(row)
        assert to_set == {}
        assert sorted(to_remove) == [
            "max_linear_speed",
            "operating_humidity_range",
            "stroke",
        ]

    def test_non_spec_attributes_never_planned(self) -> None:
        row = _la(
            "extras",
            stroke={"value": D("3"), "unit": "in"},
            dimensions={"length": D("3"), "unit": "in"},
            weight={"value": D("10"), "unit": "lb"},
            mystery_speed={"value": D("3"), "unit": "in"},
            notes="3 in",
        )
        to_set, to_remove = plan_unit_update(row)
        touched = set(to_set) | set(to_remove)
        assert "stroke" in to_set
        for attr in (
            "dimensions",
            "weight",
            "mystery_speed",
            "notes",
            "product_name",
            "PK",
            "SK",
        ):
            assert attr not in touched, (attr, to_set, to_remove)

    def test_legacy_dimensions_left_to_envelope_migration(self) -> None:
        # dimensions belongs to normalize-envelope, never to this migration.
        row = _la("dims", dimensions={"length": D("3"), "unit": "in"})
        assert plan_unit_update(row) == ({}, [])

    def test_weight_and_max_dimension_left_to_envelope_migration(self) -> None:
        # normalize-envelope owns weight and max_dimension too.
        row = _la(
            "wt",
            weight={"value": D("10"), "unit": "lb"},
            max_dimension={"value": D("3"), "unit": "in"},
        )
        assert plan_unit_update(row) == ({}, [])

    @pytest.mark.parametrize(
        "ptype,attr",
        [
            ("linear_actuator", "ip_rating"),
            ("electric_cylinder", "ip_rating"),
            ("linear_actuator", "series"),
            ("electric_cylinder", "series"),
            ("linear_actuator", "cleanroom_class"),
            ("linear_actuator", "encoder_feedback_support"),
            ("electric_cylinder", "encoder_feedback_support"),
            ("linear_actuator", "compatible_motor_mounts"),
            ("linear_actuator", "motor_type"),
            ("electric_cylinder", "motor_type"),
            ("electric_cylinder", "fieldbus"),
            ("linear_actuator", "type"),
            ("linear_actuator", "actuation_mechanism"),
        ],
    )
    def test_unit_dict_on_non_measurement_field_never_planned(
        self, ptype, attr
    ) -> None:
        # Only ValueUnit / MinMaxUnit fields are planned. A stray
        # {"value", "unit"} on an int / str / list field is left alone and
        # planning must not raise.
        make = _la if ptype == "linear_actuator" else _ec
        row = make(
            "stray",
            stroke={"value": D("3"), "unit": "in"},
            **{attr: {"value": D("65"), "unit": "IP"}},
        )
        to_set, to_remove = plan_unit_update(row)
        assert attr not in to_set and attr not in to_remove, (to_set, to_remove)
        # The real measurement on the same row is still planned.
        assert to_set.get("stroke") == {"value": 76.2, "unit": "mm"}

    def test_unknown_product_type(self) -> None:
        row = {**LA_INCH, "product_type": "not_a_type"}
        assert plan_unit_update(row) == ({}, [])

    def test_missing_product_type(self) -> None:
        row = {k: v for k, v in LA_INCH.items() if k != "product_type"}
        assert plan_unit_update(row) == ({}, [])

    def test_input_not_mutated(self) -> None:
        import copy

        before = copy.deepcopy(LA_INCH)
        plan_unit_update(LA_INCH)
        assert LA_INCH == before

    def test_plan_matches_what_the_model_writes(self) -> None:
        # The migration must produce exactly what a fresh ingest would.
        to_set, _ = plan_unit_update(LA_INCH)
        fields = {k: v for k, v in LA_INCH.items() if k in LinearActuator.model_fields}
        dumped = LinearActuator.model_validate(fields).model_dump(
            mode="json", exclude_none=True
        )
        for attr, val in to_set.items():
            assert dumped[attr] == val, (attr, dumped[attr], val)
            assert all(_is_jsonable_number(v) for k, v in val.items() if k != "unit"), (
                val
            )


# ------------------------------------------------------------- migrate


@pytest.mark.unit
class TestMigrateAgainstDynamo:
    ROWS = (LA_INCH, LA_RPM, LA_CANONICAL, EC_MIXED, MOTOR, DATASHEET)
    TARGET_ROWS = 4  # LA_INCH, LA_RPM, LA_CANONICAL, EC_MIXED

    @pytest.fixture
    def table(self, dynamodb_table):
        for item in self.ROWS:
            dynamodb_table.put_item(Item=item)
        return dynamodb_table

    def _get(self, table, item):
        return table.get_item(Key={"PK": item["PK"], "SK": item["SK"]})["Item"]

    def test_dry_run_writes_nothing(self, table, monkeypatch) -> None:
        calls = []
        monkeypatch.setattr(table, "update_item", lambda **kw: calls.append(kw))
        r = migrate_units(table, apply=False)
        d = r.to_dict()
        assert calls == [], d
        assert r.applied is False, d
        assert (r.planned, r.written, r.conflicts) == (3, 0, 0), d
        assert r.already_canonical == 1, d
        assert r.planned + r.already_canonical == self.TARGET_ROWS, d
        assert r.scanned >= self.TARGET_ROWS, d
        assert self._get(table, LA_INCH) == LA_INCH

    def test_result_shape(self, table) -> None:
        r = migrate_units(table, apply=False)
        for name in ("scanned", "already_canonical", "planned", "written", "conflicts"):
            assert isinstance(getattr(r, name), int), name
        assert isinstance(r.dropped, dict)
        assert isinstance(r.samples, list)
        assert isinstance(r.applied, bool)
        d = r.to_dict()
        assert isinstance(d, dict)
        json.dumps(d)

    def test_apply_then_idempotent(self, table) -> None:
        r = migrate_units(table, apply=True)
        d = r.to_dict()
        assert r.applied is True, d
        assert (r.planned, r.written, r.conflicts) == (3, 3, 0), d
        assert r.dropped == {"max_linear_speed": 1, "noise_level": 1}, d

        inch = self._get(table, LA_INCH)
        # Stored as Decimal from the decimal string, not Decimal(float).
        assert inch["stroke"] == {"value": D("76.2"), "unit": "mm"}
        assert inch["max_linear_speed"] == {"value": D("100"), "unit": "mm/s"}
        assert inch["max_acceleration"] == {"value": D("9.80665"), "unit": "m/s²"}
        # Untouched attributes survive byte-for-byte.
        assert inch["positioning_repeatability"] == LA_INCH["positioning_repeatability"]
        assert inch["product_name"] == LA_INCH["product_name"]

        rpm = self._get(table, LA_RPM)
        assert "max_linear_speed" not in rpm
        assert rpm["stroke"] == LA_RPM["stroke"]

        ec = self._get(table, EC_MIXED)
        assert ec["stroke"] == {"value": D("304.8"), "unit": "mm"}
        assert ec["lead_screw_pitch"] == {"value": D("5.08"), "unit": "mm"}
        assert "noise_level" not in ec
        assert ec["service_life"] == EC_MIXED["service_life"]

        assert self._get(table, LA_CANONICAL) == LA_CANONICAL
        # Other product types and non-product rows are never touched.
        assert self._get(table, MOTOR) == MOTOR
        assert self._get(table, DATASHEET) == DATASHEET

        # Migrated rows load through the model.
        LinearActuator.model_validate(inch)

        again = migrate_units(table, apply=True)
        assert (again.planned, again.written) == (0, 0), again.to_dict()
        assert again.already_canonical == self.TARGET_ROWS, again.to_dict()

    def test_product_types_filter(self, table) -> None:
        r = migrate_units(table, product_types=("electric_cylinder",), apply=True)
        assert (r.planned, r.written) == (1, 1), r.to_dict()
        assert self._get(table, LA_INCH) == LA_INCH
        assert self._get(table, LA_RPM) == LA_RPM
        assert self._get(table, EC_MIXED)["stroke"]["unit"] == "mm"

    def test_paginated_scan_sees_every_row(self, table, monkeypatch) -> None:
        real_scan = table.scan
        pages = []

        def one_row_pages(**kw):
            resp = real_scan(**{**kw, "Limit": 1})
            pages.append(resp)
            return resp

        monkeypatch.setattr(table, "scan", one_row_pages)
        r = migrate_units(table, apply=True)
        assert len(pages) > 1, "scan was never paged"
        assert (r.planned, r.written) == (3, 3), r.to_dict()
        assert self._get(table, EC_MIXED)["stroke"]["unit"] == "mm"

    def test_concurrent_edit_is_skipped_not_clobbered(self, table, monkeypatch) -> None:
        # Another writer changes stroke between scan and update.
        real_update = table.update_item

        def racing_update(**kw):
            if kw["Key"]["SK"] == LA_INCH["SK"]:
                table.put_item(
                    Item={**LA_INCH, "stroke": {"value": D("2"), "unit": "in"}}
                )
            return real_update(**kw)

        monkeypatch.setattr(table, "update_item", racing_update)
        r = migrate_units(table, apply=True)
        d = r.to_dict()
        assert r.conflicts == 1, d
        assert r.written == 2, d
        # The concurrent write survives; nothing from the stale plan landed.
        got = self._get(table, LA_INCH)
        assert got["stroke"] == {"value": D("2"), "unit": "in"}
        assert got["max_linear_speed"] == LA_INCH["max_linear_speed"]
        # The run continued past the conflict.
        assert self._get(table, EC_MIXED)["stroke"]["unit"] == "mm"

    def test_concurrent_removal_target_is_skipped(self, table, monkeypatch) -> None:
        # The attribute planned for REMOVE is rewritten concurrently.
        real_update = table.update_item

        def racing_update(**kw):
            if kw["Key"]["SK"] == LA_RPM["SK"]:
                table.put_item(
                    Item={
                        **LA_RPM,
                        "max_linear_speed": {"value": D("400"), "unit": "mm/s"},
                    }
                )
            return real_update(**kw)

        monkeypatch.setattr(table, "update_item", racing_update)
        r = migrate_units(table, apply=True)
        assert r.conflicts == 1, r.to_dict()
        assert self._get(table, LA_RPM)["max_linear_speed"] == {
            "value": D("400"),
            "unit": "mm/s",
        }

    def test_update_carries_condition_and_key(self, table, monkeypatch) -> None:
        real_update = table.update_item
        seen = []

        def spy(**kw):
            seen.append(kw)
            return real_update(**kw)

        monkeypatch.setattr(table, "update_item", spy)
        migrate_units(table, apply=True)
        assert len(seen) == 3
        for kw in seen:
            assert set(kw["Key"]) == {"PK", "SK"}, kw
            assert kw.get("ConditionExpression"), kw

    def test_other_client_errors_propagate(self, table, monkeypatch) -> None:
        def boom(**kw):
            raise ClientError(
                {
                    "Error": {
                        "Code": "ProvisionedThroughputExceededException",
                        "Message": "x",
                    }
                },
                "UpdateItem",
            )

        monkeypatch.setattr(table, "update_item", boom)
        with pytest.raises(ClientError):
            migrate_units(table, apply=True)


# ------------------------------------------------------------------- cli


@pytest.mark.unit
class TestCli:
    def test_defaults(self) -> None:
        args = build_parser().parse_args(["normalize-units", "--stage", "dev"])
        assert args.command == "normalize-units"
        assert args.stage == "dev"
        assert args.apply is False
        assert args.json is False

    def test_staging_apply_json_type(self) -> None:
        args = build_parser().parse_args(
            [
                "normalize-units",
                "--stage",
                "staging",
                "--type",
                "linear_actuator",
                "--apply",
                "--json",
            ]
        )
        assert args.stage == "staging"
        assert args.apply is True
        assert args.json is True
        assert "linear_actuator" in json.dumps(vars(args), default=str)

    def test_prod_rejected(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["normalize-units", "--stage", "prod"])

    def test_stage_required(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["normalize-units"])

    def test_type_outside_migration_scope_rejected(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(
                ["normalize-units", "--stage", "dev", "--type", "motor"]
            )

    def test_unknown_type_rejected(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(
                ["normalize-units", "--stage", "dev", "--type", "not_a_type"]
            )

    def test_repeated_type_parses_to_both(self) -> None:
        args = build_parser().parse_args(
            [
                "normalize-units",
                "--stage",
                "dev",
                "--type",
                "linear_actuator",
                "--type",
                "electric_cylinder",
            ]
        )
        lists = [v for v in vars(args).values() if isinstance(v, list)]
        assert ["linear_actuator", "electric_cylinder"] in lists, vars(args)
