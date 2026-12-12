"""Pass B live extraction — focused Gemini call against the page subset.

This is the LLM-spending side of pass B. Given:
  * a list of products forming a family,
  * a list of fields the products are still null on after pass A,
  * the source PDF,

it picks pages via ``field_recovery.find_recovery_pages``, slices the PDF
down to just those pages (PyMuPDF), builds a partial response schema
covering only the missing fields, and asks Gemini for the family-level
shared values. The recovered values are then propagated to every
family member that was null on that field.

Design choices:

* Single object response, not array. Pass B is hunting *family-shared*
  values (one IP rating that applies to all 13 omron variants, one
  encoder type, etc.). We don't want per-variant emission.
* Strict prompt: "extract only if the page explicitly says so; null
  otherwise; no inference." This is the user's "high confidence" rule.
* No write to DynamoDB, no side effects beyond the in-memory
  ``products`` list. Caller decides whether to persist.
* Bypasses the standard ``llm.generate_content`` because that helper
  hardwires the array-shaped product schema and the catalog-level
  prompt. Pass B has different semantics so it gets its own call.
"""

from __future__ import annotations

import io
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from google import genai
from pydantic import BaseModel, ValidationError, create_model

from specodex.config import GEMINI_HTTP_OPTIONS, MODEL
from specodex.field_recovery import find_recovery_pages
from specodex.placeholders import is_placeholder
from specodex.models.llm_schema import to_gemini_schema
from specodex.models.product import ProductBase

logger = logging.getLogger(__name__)


@dataclass
class RecoveryResult:
    """Per-family recovery telemetry for one ``recover_fields_for_family`` call."""

    family_key: Tuple[str, str, str]
    fields_attempted: List[str] = field(default_factory=list)
    fields_recovered: Dict[str, Any] = field(default_factory=dict)
    fields_returned_null: List[str] = field(default_factory=list)
    products_touched: int = 0
    pages_used: List[int] = field(default_factory=list)  # 1-indexed for display
    input_tokens: int = 0
    output_tokens: int = 0
    error: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "family_key": list(self.family_key),
            "fields_attempted": list(self.fields_attempted),
            "fields_recovered": {
                k: (v.model_dump(mode="json") if hasattr(v, "model_dump") else v)
                for k, v in self.fields_recovered.items()
            },
            "fields_returned_null": list(self.fields_returned_null),
            "products_touched": self.products_touched,
            "pages_used": list(self.pages_used),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "error": self.error,
        }


def _is_empty_object(value: Any) -> bool:
    """True if ``value`` is a structured object whose every leaf is null /
    empty / a placeholder string.

    Catches the case where Gemini, faced with a schema-required nested
    object, fills it with all-null sub-fields plus the descriptor
    ``"unknown"``. Such an object passes Pydantic validation (every
    sub-field is Optional) but contributes zero information when written
    to a record.

    Plain scalars and BaseModel-less containers fall through to ``False``;
    those go to ``is_placeholder``.
    """
    if not hasattr(value, "model_dump"):
        return False
    try:
        dumped = value.model_dump(mode="python")
    except Exception:
        return False
    if not isinstance(dumped, dict):
        return False
    for v in dumped.values():
        if v is None:
            continue
        if isinstance(v, str) and (is_placeholder(v) or v.lower() == "unknown"):
            continue
        if isinstance(v, (list, dict)) and not v:
            continue
        if isinstance(v, bool) and v is False:
            # A lone `False` (e.g. multiturn_battery_backed=False) doesn't
            # by itself constitute information about the field — it's the
            # default of "no, that flag isn't set." Real recovery has at
            # least one truthy or numeric or non-trivial-string field.
            continue
        if isinstance(v, (int, float)) and v == 0:
            continue
        return False
    return True


def _slice_pdf(pdf_bytes: bytes, page_indices: Iterable[int]) -> bytes:
    """Return a new PDF containing only the given 0-indexed pages.

    Keeping the call small (4 pages out of a 50-page catalog) is the
    main cost discipline of pass B — Gemini bills on input bytes.
    """
    import fitz

    src = fitz.open(stream=pdf_bytes, filetype="pdf")
    dst = fitz.open()
    for p in sorted(set(page_indices)):
        if 0 <= p < len(src):
            dst.insert_pdf(src, from_page=p, to_page=p)
    out = io.BytesIO()
    dst.save(out)
    dst.close()
    src.close()
    return out.getvalue()


def _build_partial_model(
    base: type[ProductBase], fields: Iterable[str]
) -> type[BaseModel]:
    """Build a tiny Pydantic model with just the requested fields.

    Annotations are copied from the source model so Pydantic's
    BeforeValidators (the IpRating coercer, EncoderFeedback's free-text
    parser, etc.) are preserved on the partial — we want the same input
    forgiveness as the main extraction path.
    """
    field_defs: Dict[str, Any] = {}
    for name in fields:
        info = base.model_fields.get(name)
        if info is None:
            continue
        # (annotation, default) tuple is the create_model convention.
        # Defaulting to None makes every field genuinely optional in
        # the partial — pass B is allowed to come back empty-handed.
        field_defs[name] = (info.annotation, None)
    if not field_defs:
        raise ValueError("no recognized fields requested for partial model")
    return create_model("PartialRecovery", **field_defs, __base__=BaseModel)


def _build_prompt(
    fields: List[str], context: Dict[str, Any], page_hits: Dict[str, List[int]]
) -> str:
    """Compose the focused, conservative prompt sent to Gemini.

    Includes per-field hints listing the page(s) where each field's
    keyword appeared — Gemini benefits from "look here for IP rating"
    over a generic "find these fields somewhere."
    """
    family = context.get("product_family", "?")
    manufacturer = context.get("manufacturer", "?")
    product_name = context.get("product_name", "?")

    field_hints: List[str] = []
    for f in fields:
        hits = page_hits.get(f, [])
        if hits:
            page_list = ", ".join(str(p + 1) for p in hits)
            field_hints.append(f"  - {f}: look on page(s) {page_list}")
        else:
            field_hints.append(f"  - {f}: searched, no obvious page hit")

    return (
        "You are extracting SHARED specifications that apply to every variant\n"
        f"of the {manufacturer} {product_name} (family: {family}) product family.\n\n"
        "These pages are excerpted from the catalog because they contain text\n"
        "matches for the fields listed below.\n\n"
        "Return ONE object with the requested fields. Each field must be the\n"
        "FAMILY-WIDE value — the value that applies to all variants in this\n"
        "family. Examples:\n"
        "  - ip_rating: 65   (the family is rated IP65 across all variants)\n"
        "  - encoder_feedback_support: {...}   (the encoder option common to all)\n\n"
        "Fields requested and where the keyword appeared:\n"
        + "\n".join(field_hints)
        + "\n\n"
        "RULES — read carefully, this is the high-confidence pass:\n"
        "  1. Return a value ONLY if the page text explicitly states it for\n"
        "     this family. Do not infer from images, drawings, or partial mentions.\n"
        "  2. If the page lists DIFFERENT values for different variants in the\n"
        "     family (e.g. some IP54, some IP65), set the field to null —\n"
        "     this is a per-variant spec, not a family-shared one.\n"
        "  3. If you cannot find the field on the provided pages, set it to null.\n"
        "  4. Do NOT emit placeholders ('N/A', 'TBD', 'see catalog', etc.).\n"
        "     Use null instead.\n"
        "  5. Numeric+unit fields use the standard structured shape:\n"
        '     {"value": <number>, "unit": <string>}\n'
        '     {"min": <number>, "max": <number>, "unit": <string>}\n'
    )


def recover_fields_for_family(
    pdf_bytes: bytes,
    products: List[ProductBase],
    missing_fields: List[str],
    api_key: str,
    *,
    max_pages: int = 10,
    dry_run: bool = False,
) -> RecoveryResult:
    """Run pass B on a single family of products.

    Args:
        pdf_bytes: Raw PDF bytes for the catalog.
        products: All products in the family. Mutated in place when
            ``dry_run`` is False — null fields get filled with the
            recovered family value.
        missing_fields: Field names to attempt recovery on. Should be
            a subset of the pass-A allowlist for the product type.
        api_key: Gemini API key.
        max_pages: Hard cap on the page subset sent to the LLM.
        dry_run: If True, do everything except the Gemini call. Returns
            a result with ``pages_used`` populated; ``fields_recovered``
            stays empty. Useful for cost estimation.

    Returns:
        ``RecoveryResult`` describing what was found, attempted, and
        skipped. Token counts are always populated when a real call
        was made.
    """
    if not products:
        raise ValueError("products is empty")
    head = products[0]
    family_key: Tuple[str, str, str] = (
        (head.manufacturer or "?").lower(),
        (getattr(head, "product_family", None) or "?").lower(),
        str(head.product_type),
    )
    result = RecoveryResult(
        family_key=family_key, fields_attempted=list(missing_fields)
    )

    per_field, page_union = find_recovery_pages(
        pdf_bytes,
        missing_fields,
        max_total_pages=max_pages,
    )
    if not page_union:
        result.error = "no keyword hits anywhere in the PDF"
        logger.info(
            "pass-B: no recovery pages for family %s; skipping LLM call",
            family_key,
        )
        return result

    selected_pages = sorted(page_union)
    result.pages_used = [p + 1 for p in selected_pages]  # 1-indexed for humans

    # Restrict the LLM request to fields that actually had keyword hits;
    # asking for a field with no candidate page is just wasted tokens.
    fields_to_ask = sorted(per_field.keys())
    if not fields_to_ask:
        result.error = "every requested field had zero keyword hits"
        return result

    if dry_run:
        logger.info(
            "pass-B (dry-run): would extract %s from pages %s for family %s",
            fields_to_ask,
            result.pages_used,
            family_key,
        )
        return result

    # Build the partial schema and prompt.
    partial_cls = _build_partial_model(type(head), fields_to_ask)
    response_schema = to_gemini_schema(partial_cls, as_array=False)
    page_hits_for_prompt = {
        f: [h.page_index for h in hits] for f, hits in per_field.items()
    }
    prompt = _build_prompt(
        fields_to_ask,
        {
            "manufacturer": head.manufacturer,
            "product_name": head.product_name,
            "product_family": getattr(head, "product_family", None),
        },
        page_hits_for_prompt,
    )

    sub_pdf = _slice_pdf(pdf_bytes, selected_pages)
    logger.info(
        "pass-B: sliced PDF to %d pages (%d KB → %d KB) for family %s",
        len(selected_pages),
        len(pdf_bytes) // 1024,
        len(sub_pdf) // 1024,
        family_key,
    )

    client = genai.Client(api_key=api_key, http_options=GEMINI_HTTP_OPTIONS)
    try:
        response = client.models.generate_content(
            model=MODEL,
            contents=[
                genai.types.Part.from_bytes(data=sub_pdf, mime_type="application/pdf"),
                prompt,
            ],
            config={
                "response_mime_type": "application/json",
                "response_schema": response_schema,
                "max_output_tokens": 8192,
            },
        )
    except Exception as e:
        result.error = f"gemini call failed: {e}"
        logger.warning("pass-B: Gemini call failed for family %s: %s", family_key, e)
        return result

    usage = getattr(response, "usage_metadata", None)
    if usage is not None:
        result.input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        result.output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)

    raw_text = getattr(response, "text", "") or ""
    if not raw_text.strip():
        result.error = "empty response"
        return result

    try:
        raw_dict = json.loads(raw_text)
    except json.JSONDecodeError as e:
        result.error = f"json parse failed: {e}"
        logger.warning("pass-B: JSON parse failed for family %s: %s", family_key, e)
        return result

    if not isinstance(raw_dict, dict):
        result.error = f"expected object, got {type(raw_dict).__name__}"
        return result

    try:
        partial = partial_cls.model_validate(raw_dict)
    except ValidationError as e:
        result.error = f"pydantic validation failed: {e}"
        logger.warning("pass-B: validation failed for family %s: %s", family_key, e)
        return result

    # Propagate recovered values into the family. Strictly null-fill —
    # never overwrite an existing value.
    #
    # Two filters guard the write:
    #   1. ``is_placeholder`` catches Gemini emitting the *string*
    #      "null" / "n/a" / "tbd" instead of a JSON null. Bypasses the
    #      partial model's Optional[str] acceptance (omron 2026-05-10).
    #   2. ``_is_empty_object`` catches the structured-but-empty case
    #      where Gemini fills a schema-required object with all-null
    #      sub-fields (e.g. EncoderFeedback with every attribute None
    #      and the descriptor "unknown"). Without this, the partial
    #      passes Pydantic validation and we write a content-free stub
    #      across the whole family. Caught live on omron 2026-05-10:
    #      first call recovered a useful encoder spec; second call
    #      filled the same schema with every leaf null/"unknown".
    products_touched: set[int] = set()
    for f in fields_to_ask:
        v = getattr(partial, f, None)
        if v is None or is_placeholder(v) or _is_empty_object(v):
            result.fields_returned_null.append(f)
            continue
        result.fields_recovered[f] = v
        for i, p in enumerate(products):
            if getattr(p, f, None) is None:
                setattr(p, f, v)
                products_touched.add(i)

    result.products_touched = len(products_touched)
    logger.info(
        "pass-B: recovered %d field(s) for %d product(s) in family %s; tokens=(%d, %d)",
        len(result.fields_recovered),
        result.products_touched,
        family_key,
        result.input_tokens,
        result.output_tokens,
    )
    return result


__all__ = [
    "RecoveryResult",
    "recover_fields_for_family",
]
