"""Rewrite stored spec units to what today's models would write (2026-12-15).

Rows ingested before a field gained its canonical type keep the unit the
datasheet printed: actuator strokes in inches beside strokes in mm, speeds in
``mm/sec`` beside ``mm/s``, acceleration in ``G``. The frontend filters
compare bare numbers, so "3 in" filtered as 3 mm.

For each row of the selected product types, every top-level attribute that
is a field of the row's model and carries a ``unit`` is re-validated through
that field's own type. A changed result is SET; a ``None`` result (a value of
the wrong quantity, such as a linear speed in rpm) is REMOVEd. Nothing else
on the row is touched: one conditional ``UpdateItem`` per row pins the old
value of each touched attribute, so a concurrent edit is skipped and counted,
never clobbered. Idempotent: a second run plans zero updates.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import (
    Annotated,
    Any,
    Dict,
    Iterable,
    List,
    Optional,
    Tuple,
    get_args,
    get_origin,
)

from botocore.exceptions import ClientError
from pydantic import BaseModel, TypeAdapter, ValidationError

from specodex.admin.envelope_migration import _from_dynamo, to_dynamo
from specodex.config import SCHEMA_CHOICES
from specodex.models.common import MinMaxUnit, ValueUnit

DEFAULT_TYPES: Tuple[str, ...] = ("linear_actuator", "electric_cylinder")
# The envelope attributes have their own migration (admin normalize-envelope,
# envelope_migration.py) and their own stored shape; never plan them here.
_ENVELOPE_ATTRS = frozenset({"dimensions", "weight", "max_dimension"})


def _contains_list(annotation: Any) -> bool:
    """True when a list appears anywhere in the annotation (Optional[List[X]])."""
    if get_origin(annotation) in (list, List):
        return True
    return any(_contains_list(arg) for arg in get_args(annotation))


def _is_unit_type(annotation: Any) -> bool:
    """True for ValueUnit / MinMaxUnit, bare or inside Optional/Union."""
    if isinstance(annotation, type) and issubclass(annotation, (ValueUnit, MinMaxUnit)):
        return True
    return any(_is_unit_type(arg) for arg in get_args(annotation))


@lru_cache(maxsize=None)
def _field_adapter(product_type: str, name: str) -> Optional[TypeAdapter]:
    """The field's own validator, for unit-bearing scalar fields only.

    Any other field (an int ``ip_rating``, a str, a list) returns None and is
    never planned: re-validating a stray dict there would yield a non-unit
    value or None, and None means REMOVE.
    """
    model = SCHEMA_CHOICES.get(product_type)
    if model is None:
        return None
    info = model.model_fields.get(name)
    if info is None or _contains_list(info.annotation):
        return None
    if not _is_unit_type(info.annotation):
        return None
    if not info.metadata:
        return TypeAdapter(info.annotation)
    return TypeAdapter(Annotated[(info.annotation, *info.metadata)])


def _strip_none(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


def _canonical(adapter: TypeAdapter, raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        out = adapter.validate_python(raw)
    except ValidationError:
        return None
    if out is None:
        return None
    if not isinstance(out, BaseModel):  # _field_adapter admits unit fields only
        raise TypeError(f"unit field validated to {type(out).__name__}")
    return out.model_dump(mode="json", exclude_none=True)


def plan_unit_update(item: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Return ``(set_attrs, remove_attrs)`` to bring one raw row's units current.

    Both empty means the row is already canonical. Pure: no I/O.
    """
    product_type = item.get("product_type")
    if not isinstance(product_type, str) or product_type not in SCHEMA_CHOICES:
        return {}, []
    to_set: Dict[str, Any] = {}
    to_remove: List[str] = []
    for name, stored in item.items():
        if name in _ENVELOPE_ATTRS:
            continue
        if not isinstance(stored, dict) or "unit" not in stored:
            continue
        adapter = _field_adapter(product_type, name)
        if adapter is None:
            continue
        current = _strip_none(_from_dynamo(stored))
        want = _canonical(adapter, current)
        if want is None:
            to_remove.append(name)
        elif ("value" in want) != ("value" in current):
            # A {min, max} stored on a scalar field (or the reverse) would be
            # collapsed, not re-unitted. That's a shape fix this migration
            # doesn't make; leave the attribute as stored.
            continue
        elif want != current:
            to_set[name] = want
    return to_set, to_remove


@dataclass
class UnitMigrationResult:
    scanned: int = 0
    already_canonical: int = 0
    planned: int = 0
    written: int = 0
    conflicts: int = 0
    dropped: Dict[str, int] = field(default_factory=dict)
    converted: Dict[str, int] = field(default_factory=dict)
    applied: bool = False
    samples: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


def _update_kwargs(
    item: Dict[str, Any], to_set: Dict[str, Any], to_remove: List[str]
) -> Dict[str, Any]:
    names: Dict[str, str] = {}
    values: Dict[str, Any] = {}
    conds = ["attribute_exists(PK)"]
    sets = []
    for i, attr in enumerate([*to_set, *to_remove]):
        names[f"#a{i}"] = attr
        values[f":old{i}"] = item[attr]
        conds.append(f"#a{i} = :old{i}")
        if attr in to_set:
            values[f":new{i}"] = to_dynamo(to_set[attr])
            sets.append(f"#a{i} = :new{i}")
    removes = [f"#a{i}" for i, a in enumerate([*to_set, *to_remove]) if a in to_remove]
    expr = " ".join(
        part
        for part in (
            "SET " + ", ".join(sets) if sets else "",
            "REMOVE " + ", ".join(removes) if removes else "",
        )
        if part
    )
    return {
        "Key": {"PK": item["PK"], "SK": item["SK"]},
        "UpdateExpression": expr,
        "ConditionExpression": " AND ".join(conds),
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
    }


def migrate_units(
    table: Any,
    *,
    product_types: Iterable[str] = DEFAULT_TYPES,
    apply: bool = False,
) -> UnitMigrationResult:
    """Scan ``table`` (a boto3 Table) and canonicalise unit-bearing attributes.

    Read-only unless ``apply`` is True.
    """
    types = set(product_types)
    result = UnitMigrationResult(applied=apply)
    dropped: Counter[str] = Counter()
    converted: Counter[str] = Counter()
    kwargs: Dict[str, Any] = {}
    while True:
        page = table.scan(**kwargs)
        for item in page.get("Items", []):
            if not str(item.get("PK", "")).startswith("PRODUCT#"):
                continue
            if item.get("product_type") not in types:
                continue
            result.scanned += 1
            to_set, to_remove = plan_unit_update(item)
            if not to_set and not to_remove:
                result.already_canonical += 1
                continue
            result.planned += 1
            dropped.update(to_remove)
            converted.update(to_set.keys())
            if len(result.samples) < 10:
                result.samples.append(
                    {
                        "SK": item["SK"],
                        "manufacturer": item.get("manufacturer"),
                        "before": {
                            a: _from_dynamo(item[a]) for a in [*to_set, *to_remove]
                        },
                        "set": to_set,
                        "remove": to_remove,
                    }
                )
            if not apply:
                continue
            try:
                table.update_item(**_update_kwargs(item, to_set, to_remove))
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == (
                    "ConditionalCheckFailedException"
                ):
                    result.conflicts += 1
                    continue
                raise
            result.written += 1
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    result.dropped = dict(dropped)
    result.converted = dict(converted)
    return result
