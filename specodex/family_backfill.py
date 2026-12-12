"""Family-level shared-field backfill — pass A of the cross-page recovery layer.

After ``merge.merge_per_page_products`` consolidates per-page records into
one row per product, many catalogs still leave some variants with nulls in
fields that are uniform across the entire product family (IP rating,
frame size, motor type, release year, warranty). Those fields are usually
printed once at the front of the catalog and not repeated on every
variant's detail page — so a per-page extraction never saw them for the
variants whose page didn't include the shared spec.

This module fills those nulls *deterministically* from sibling records in
the same family, with no extra LLM calls. The rule is intentionally
strict: a null is filled only when **every non-null sibling agrees on a
single value**. Any disagreement leaves the null in place and logs the
conflict — better to admit a gap than to write a confidently-wrong
value.

Pass B (a targeted LLM call on pages the first pass skipped) is a
separate concern; this module never reaches for the network.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

from specodex.models.product import ProductBase

logger = logging.getLogger(__name__)


# Per-product-type allowlists. Only fields that are reliably uniform across
# a product family belong here. Anything that varies per-variant (weight,
# dimensions, torque, current, ...) MUST NOT be added — it would propagate
# one variant's value to the others and corrupt the dataset.
SHARED_FIELDS_BY_TYPE: Mapping[str, FrozenSet[str]] = {
    "motor": frozenset(
        {
            "type",
            "series",
            "ip_rating",
            "frame_size",
            "motor_mount_pattern",
            "encoder_feedback_support",
            "release_year",
            "warranty",
            "product_family",
        }
    ),
    "drive": frozenset(
        {
            "series",
            "ip_rating",
            "release_year",
            "warranty",
            "product_family",
        }
    ),
    "gearhead": frozenset(
        {
            "series",
            "release_year",
            "warranty",
            "product_family",
        }
    ),
}

# Fields that always pass through unchanged, regardless of type.
_NEVER_BACKFILL: FrozenSet[str] = frozenset(
    {
        "product_id",
        "PK",
        "SK",
        "product_type",
        "product_name",
        "part_number",
        "manufacturer",
        "pages",
        "datasheet_url",
        "msrp",
        "msrp_source_url",
        "msrp_fetched_at",
        "lead_time",
    }
)


@dataclass
class BackfillSummary:
    """Aggregate telemetry across one ``backfill_shared_fields`` call."""

    families_seen: int = 0
    products_touched: int = 0
    fields_filled: int = 0
    fills_by_field: Dict[str, int] = field(default_factory=lambda: defaultdict(int))
    conflicts_by_field: Dict[str, int] = field(default_factory=lambda: defaultdict(int))
    skipped_singleton_families: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {
            "families_seen": self.families_seen,
            "products_touched": self.products_touched,
            "fields_filled": self.fields_filled,
            "fills_by_field": dict(self.fills_by_field),
            "conflicts_by_field": dict(self.conflicts_by_field),
            "skipped_singleton_families": self.skipped_singleton_families,
        }


def _family_key(product: ProductBase) -> Optional[Tuple[str, str, str]]:
    """Group key: (manufacturer, product_family, product_type).

    Products missing either manufacturer or product_family are excluded
    from cross-family fills — there's no safe group to draw from.
    """
    manufacturer = (getattr(product, "manufacturer", None) or "").strip()
    family = (getattr(product, "product_family", None) or "").strip()
    ptype = getattr(product, "product_type", None)
    if not manufacturer or not family or not ptype:
        return None
    return (manufacturer.lower(), family.lower(), str(ptype))


def _consensus(values: Iterable[Any]) -> Tuple[Optional[Any], bool]:
    """Return (value, has_conflict).

    Looks at the non-null values: if they all compare equal, returns
    that value with ``has_conflict=False``. If they disagree, returns
    ``(None, True)``. If no non-null values exist, returns ``(None, False)``.
    """
    non_null = [v for v in values if v is not None]
    if not non_null:
        return None, False
    first = non_null[0]
    for other in non_null[1:]:
        if other != first:
            return None, True
    return first, False


def _backfill_one_family(
    group: List[ProductBase],
    allowlist: FrozenSet[str],
    summary: BackfillSummary,
) -> None:
    """Backfill nulls in ``group`` in place using sibling consensus.

    Skips singleton families (nothing to draw from) and records the
    decision in ``summary``.
    """
    if len(group) < 2:
        summary.skipped_singleton_families += 1
        return

    fields_in_model = type(group[0]).model_fields

    for field_name in allowlist:
        if field_name in _NEVER_BACKFILL:
            continue
        if field_name not in fields_in_model:
            # Allowlist references a field this model doesn't have — quietly skip.
            # (Lets one allowlist span subtle model variations.)
            continue

        siblings_with_value = [
            getattr(p, field_name, None)
            for p in group
            if getattr(p, field_name, None) is not None
        ]
        if not siblings_with_value:
            continue

        consensus, has_conflict = _consensus(siblings_with_value)
        if has_conflict:
            summary.conflicts_by_field[field_name] += 1
            logger.info(
                "family-backfill: conflict on %s within family %s "
                "(%d distinct values across %d records); leaving null",
                field_name,
                _family_key(group[0]),
                len({repr(v) for v in siblings_with_value}),
                len(siblings_with_value),
            )
            continue
        if consensus is None:
            continue

        for product in group:
            if getattr(product, field_name, None) is None:
                setattr(product, field_name, consensus)
                summary.products_touched += 1
                summary.fields_filled += 1
                summary.fills_by_field[field_name] += 1


def backfill_shared_fields(
    products: List[ProductBase],
    *,
    allowlist: Optional[FrozenSet[str]] = None,
) -> Tuple[List[ProductBase], BackfillSummary]:
    """Fill nulls in shared fields from sibling records in the same family.

    Args:
        products: The already-merged products (output of
            ``merge.merge_per_page_products``).
        allowlist: Optional explicit per-call override. When omitted,
            ``SHARED_FIELDS_BY_TYPE`` is consulted for each family's
            product_type.

    Returns:
        ``(products, summary)``. ``products`` is the same list, mutated
        in place — Pydantic v2 models allow attribute assignment by
        default. ``summary`` reports families touched, fields filled,
        and conflicts left unresolved.

    Behavior contract:
        * Nulls are filled only when all non-null siblings agree.
        * A field never overwrites an existing non-null value.
        * Singleton families (only one record) are skipped.
        * Products with missing manufacturer or product_family are
          excluded from grouping and pass through unchanged.
    """
    summary = BackfillSummary()
    groups: Dict[Tuple[str, str, str], List[ProductBase]] = defaultdict(list)
    ungrouped: List[ProductBase] = []

    for product in products:
        key = _family_key(product)
        if key is None:
            ungrouped.append(product)
        else:
            groups[key].append(product)

    summary.families_seen = len(groups)

    for key, group in groups.items():
        if allowlist is not None:
            effective = allowlist
        else:
            ptype = key[2]
            effective = SHARED_FIELDS_BY_TYPE.get(ptype, frozenset())
        if not effective:
            continue
        _backfill_one_family(group, effective, summary)

    if summary.fields_filled:
        logger.info(
            "family-backfill: filled %d field(s) across %d product(s) "
            "in %d families (conflicts: %d)",
            summary.fields_filled,
            summary.products_touched,
            summary.families_seen,
            sum(summary.conflicts_by_field.values()),
        )

    return products, summary


__all__ = [
    "BackfillSummary",
    "SHARED_FIELDS_BY_TYPE",
    "backfill_shared_fields",
]
