"""Tests for specodex.field_recovery + field_recovery_live.

The page selector (find_recovery_pages) is exercised offline against
synthetic PDFs built with PyMuPDF. The live extraction is mocked to
keep the unit suite hermetic — there's a separate manual integration
script (scripts/recover_motor_fields_live.py) for real Gemini round
trips.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from pydantic import BaseModel

from specodex.field_recovery import FIELD_KEYWORDS, find_recovery_pages
from specodex.field_recovery_live import _is_empty_object, recover_fields_for_family
from specodex.models.motor import Motor


class _Stub(BaseModel):
    """Synthetic Pydantic model for ``_is_empty_object`` exercise."""

    a: object = None
    b: object = None
    c: object = None


def _make_pdf(pages_text: list[str]) -> bytes:
    """Build a tiny PDF with one text block per requested page."""
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    for txt in pages_text:
        page = doc.new_page()
        page.insert_text((50, 100), txt, fontsize=11)
    out = doc.tobytes()
    doc.close()
    return out


def _make_motor(**kwargs) -> Motor:
    defaults = {
        "product_type": "motor",
        "product_name": "Test Motor",
        "manufacturer": "TestCorp",
        "product_family": "T-Series",
    }
    defaults.update(kwargs)
    return Motor(**defaults)


class TestPageSelector:
    def test_finds_ip_rating_page(self):
        pdf = _make_pdf(
            [
                "Cover page — TestCorp T-Series brushless servo motors",
                "Specifications: rated voltage 48V, IP65 as standard, encoder feedback",
                "Ordering information page",
            ]
        )
        per_field, union = find_recovery_pages(pdf, ["ip_rating"])
        assert "ip_rating" in per_field
        # 0-indexed — page 1 is the spec page (the second one)
        assert per_field["ip_rating"][0].page_index == 1
        assert "ip65" in per_field["ip_rating"][0].matched_keyword
        assert union == frozenset({1})

    def test_no_hits_returns_empty(self):
        pdf = _make_pdf(["Generic marketing text", "More marketing", "Footer"])
        per_field, union = find_recovery_pages(pdf, ["ip_rating", "warranty"])
        assert per_field == {}
        assert union == frozenset()

    def test_multiple_fields_share_page_dedupe(self):
        # One page mentions both ip_rating and warranty — the union
        # should only have that one page.
        pdf = _make_pdf(
            [
                "Spec page: IP65 rating, one-year limited warranty",
                "Other content",
            ]
        )
        per_field, union = find_recovery_pages(pdf, ["ip_rating", "warranty"])
        assert "ip_rating" in per_field
        assert "warranty" in per_field
        assert union == frozenset({0})

    def test_hits_capped_per_field(self):
        # Same keyword on 5 pages — should cap at max_pages_per_field=3.
        pdf = _make_pdf(["IP65 spec page"] * 5)
        per_field, _ = find_recovery_pages(pdf, ["ip_rating"], max_pages_per_field=3)
        assert len(per_field["ip_rating"]) == 3

    def test_total_cap_enforced(self):
        # 4 fields each with 3 pages → 12 candidate pages; cap at 5 total.
        pdf = _make_pdf(
            [
                "IP65 IP65 IP65",
                "warranty warranty warranty",
                "frame size 60 frame size 60 frame size 60",
                "encoder encoder encoder",
                "filler",
                "filler",
            ]
        )
        _, union = find_recovery_pages(
            pdf,
            ["ip_rating", "warranty", "frame_size", "encoder_feedback_support"],
            max_pages_per_field=3,
            max_total_pages=2,
        )
        assert len(union) <= 2


class TestPlaceholderFilter:
    """Gemini sometimes emits the *string* 'null' / 'n/a' / 'tbd' instead
    of an actual JSON null. The recovery layer must filter those out
    before writing to records — otherwise we corrupt the dataset with
    placeholder strings. Caught live on the orientalmotor fixture
    2026-05-10 (frame_size returned as the literal 'null')."""

    def _patch_call(self, raw_json: str):
        """Monkey-patch the Gemini client to return ``raw_json``."""
        import specodex.field_recovery_live as fr

        class _FakeUsage:
            prompt_token_count = 100
            candidates_token_count = 5

        class _FakeResponse:
            text = raw_json
            usage_metadata = _FakeUsage()

        class _FakeModels:
            def generate_content(self, *args, **kwargs):
                return _FakeResponse()

        class _FakeClient:
            def __init__(self, *args, **kwargs):
                self.models = _FakeModels()

        return patch.object(fr.genai, "Client", _FakeClient)

    def test_string_null_is_filtered(self):
        pdf = _make_pdf(["spec page mentioning frame size 42mm"])
        products = [
            _make_motor(part_number=f"T-{i}", frame_size=None) for i in range(3)
        ]
        with self._patch_call('{"frame_size": "null"}'):
            result = recover_fields_for_family(
                pdf, products, ["frame_size"], api_key="fake"
            )
        # No field should be recorded as recovered, no record should
        # have its frame_size mutated.
        assert "frame_size" in result.fields_returned_null
        assert "frame_size" not in result.fields_recovered
        assert all(p.frame_size is None for p in products)
        assert result.products_touched == 0

    def test_string_na_is_filtered(self):
        pdf = _make_pdf(["frame size mention"])
        products = [_make_motor(part_number="T-1", frame_size=None)]
        with self._patch_call('{"frame_size": "N/A"}'):
            result = recover_fields_for_family(
                pdf, products, ["frame_size"], api_key="fake"
            )
        assert products[0].frame_size is None
        assert "frame_size" in result.fields_returned_null

    def test_real_value_passes_through(self):
        pdf = _make_pdf(["frame size 60mm IEC flange"])
        products = [
            _make_motor(part_number=f"T-{i}", frame_size=None) for i in range(3)
        ]
        with self._patch_call('{"frame_size": "60"}'):
            result = recover_fields_for_family(
                pdf, products, ["frame_size"], api_key="fake"
            )
        assert result.fields_recovered.get("frame_size") == "60"
        assert all(p.frame_size == "60" for p in products)
        assert result.products_touched == 3


class TestEmptyObjectFilter:
    """Caught live on omron 2026-05-10: Gemini's second call filled the
    EncoderFeedback schema with every leaf null/"unknown", which passed
    Pydantic validation. Without a "is this object meaningful?" check,
    we'd write the empty stub across all 13 family records."""

    def test_all_null_object_is_empty(self):
        assert _is_empty_object(_Stub()) is True

    def test_all_unknown_strings_is_empty(self):
        assert _is_empty_object(_Stub(a="unknown", b="UNKNOWN", c="unknown")) is True

    def test_mix_of_null_and_unknown_is_empty(self):
        assert _is_empty_object(_Stub(a=None, b="unknown", c=None)) is True

    def test_all_placeholder_strings_is_empty(self):
        assert _is_empty_object(_Stub(a="N/A", b="tbd", c=None)) is True

    def test_one_real_string_is_not_empty(self):
        assert _is_empty_object(_Stub(a="incremental_optical", b=None, c=None)) is False

    def test_one_nonzero_int_is_not_empty(self):
        assert _is_empty_object(_Stub(a=None, b=10000, c=None)) is False

    def test_zero_int_alone_is_empty(self):
        # A lone 0 doesn't meaningfully populate the field; keep the
        # filter strict so partial garbage doesn't slip through.
        assert _is_empty_object(_Stub(a=0, b=None, c=None)) is True

    def test_false_bool_alone_is_empty(self):
        # Same reasoning — `multiturn_battery_backed=False` by itself is
        # not information about what the encoder IS.
        assert _is_empty_object(_Stub(a=False, b=None, c=None)) is True

    def test_scalar_passes_through_as_not_empty(self):
        # Bare scalars are not the responsibility of this filter — the
        # ``is_placeholder`` filter handles them.
        assert _is_empty_object(65) is False
        assert _is_empty_object("incremental") is False
        assert _is_empty_object(None) is False


class TestKeywordCoverage:
    def test_every_motor_allowlist_field_has_keywords_or_known_gap(self):
        """Sanity check: every motor allowlist field either has keywords
        OR is documented in the source as "no useful keywords." This
        catches a future contributor adding to SHARED_FIELDS_BY_TYPE
        without thinking about whether pass B can find it textually."""
        from specodex.family_backfill import SHARED_FIELDS_BY_TYPE

        for f in SHARED_FIELDS_BY_TYPE["motor"]:
            assert f in FIELD_KEYWORDS, (
                f"motor allowlist field {f!r} has no entry in FIELD_KEYWORDS — "
                "add keywords or an empty tuple with a comment if pass B can't help."
            )
