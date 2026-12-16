"""Unit normalization for datasheet specifications.

Converts common unit variants to canonical forms so that all products
store specs in consistent, comparable units. Unknown units pass through
unchanged.

Focused on the most common LLM extraction inconsistencies:
- Torque prefix/imperial variants → Nm
- Power prefix variants → W
- Current prefix variants → A
- Inertia prefix/imperial variants → kg·cm²
- Resistance text aliases → Ω
- Inductance prefix variants → mH
- Force prefix/imperial variants → N
- Temperature °F → °C

Intentionally excluded (too context-dependent):
- Length (m/in/cm/ft) — cable length in m vs shaft diameter in mm
- Frequency (kHz/MHz) — kHz is idiomatic for switching frequency
- Mass (lb/oz) — ambiguous without field context
- Voltage (mV/kV) — rare in practice, kV implies different equipment class
"""

from __future__ import annotations

import logging
import math

logger: logging.Logger = logging.getLogger(__name__)


# Each entry: (canonical_unit, {alias: multiplier_to_canonical})
# multiplier means: canonical_value = raw_value * multiplier
UNIT_CONVERSIONS: dict[str, dict[str, float]] = {
    # --- Torque → Nm ---
    "Nm": {
        "N·m": 1.0,
        "N-m": 1.0,
        "N.m": 1.0,
        "mNm": 1e-3,
        "mnm": 1e-3,
        "mN·m": 1e-3,
        "mN-m": 1e-3,
        "mN.m": 1e-3,
        "μNm": 1e-6,
        "oz-in": 7.0615518e-3,
        "oz·in": 7.0615518e-3,
        "ozin": 7.0615518e-3,
        "lb-ft": 1.3558179,
        "lb·ft": 1.3558179,
        "lbft": 1.3558179,
        "lb-in": 0.1129848,
        "lb·in": 0.1129848,
        "lbin": 0.1129848,
        # In-first spellings — what US gear-unit catalogs actually print
        # (Stober MGS "in. lbs.", Sumitomo Cyclo "in•lbs").
        "in-lb": 0.1129848,
        "in·lb": 0.1129848,
        "in.lb": 0.1129848,
        "inlb": 0.1129848,
        "in-lbs": 0.1129848,
        "in·lbs": 0.1129848,
        "in.lbs": 0.1129848,
        "in lbs": 0.1129848,
        "in. lbs.": 0.1129848,
        "in•lbs": 0.1129848,
        "in-lbs.": 0.1129848,
        "inch-pounds": 0.1129848,
        "kgf·cm": 0.0980665,
        "kgf.cm": 0.0980665,
        "kgfcm": 0.0980665,
        "kNm": 1e3,
    },
    # --- Power → W ---
    "W": {
        "mW": 1e-3,
        "kW": 1e3,
        "hp": 745.69987,
        "HP": 745.69987,
    },
    # --- Current → A ---
    "A": {
        "mA": 1e-3,
        "μA": 1e-6,
        "uA": 1e-6,
    },
    # --- Force → N ---
    "N": {
        "mN": 1e-3,
        "kN": 1e3,
        "lbf": 4.4482216,
        "kgf": 9.80665,
    },
    # --- Rotational speed → rpm ---
    "rpm": {
        "RPM": 1.0,
        "r/min": 1.0,
        "rev/min": 1.0,
        "rad/s": 60.0 / (2.0 * math.pi),
        "rps": 60.0,
    },
    # --- Inertia → kg·cm² ---
    # Separator (·, -, ., none) and superscript (², 2, ^2) variants are
    # expanded programmatically below — see _INERTIA_BASES.
    "kg·cm²": {
        # 1 oz·in² = 0.028349523125 kg × 6.4516 cm² = 0.18289978 kg·cm².
        # (The previous 0.0720078 was exactly this ÷ 2.54 — one inch→cm
        # factor applied linearly instead of squared.)
        "oz-in²": 0.18289978,
        "oz·in²": 0.18289978,
        "oz-in2": 0.18289978,
        "oz·in2": 0.18289978,
    },
    # --- Inductance → mH ---
    "mH": {
        "H": 1e3,
        "μH": 1e-3,
        "uH": 1e-3,
        "nH": 1e-6,
    },
    # --- Resistance → Ω ---
    "Ω": {
        "mΩ": 1e-3,
        "kΩ": 1e3,
        "ohm": 1.0,
        "ohms": 1.0,
        "Ohm": 1.0,
        "Ohms": 1.0,
    },
    # --- Temperature → °C ---
    # None marks an affine special case handled by _convert_temperature.
    "°C": {
        "C": 1.0,
        "°F": None,
        "F": None,
        "K": None,
    },
}

# Inertia glyph variants: (mass, length, multiplier) expanded over every
# separator × superscript spelling the LLM has been observed to emit
# ("kg·m^2" appears verbatim in the benchmark caches).
_INERTIA_BASES: tuple[tuple[str, str, float], ...] = (
    ("kg", "cm", 1.0),
    ("g", "cm", 1e-3),
    ("kg", "m", 1e4),
)
for _mass, _length, _mult in _INERTIA_BASES:
    for _sep in ("·", "-", ".", ""):
        for _sup in ("²", "2", "^2"):
            _variant = f"{_mass}{_sep}{_length}{_sup}"
            if _variant != "kg·cm²":  # never alias the canonical to itself
                UNIT_CONVERSIONS["kg·cm²"].setdefault(_variant, _mult)
for _sep in ("-", "·", ""):
    for _sup in ("²", "2", "^2"):
        UNIT_CONVERSIONS["kg·cm²"].setdefault(f"oz{_sep}in{_sup}", 0.18289978)

# The full inertia vocabulary (canonical + every alias) — common.py derives
# the INERTIA family's accepted set from this so the two never drift.
INERTIA_UNIT_STRINGS: frozenset[str] = frozenset(UNIT_CONVERSIONS["kg·cm²"]) | {
    "kg·cm²"
}

# Build reverse lookup: alias → (canonical_unit, multiplier)
_ALIAS_MAP: dict[str, tuple[str, float | None]] = {}
for _canonical, _aliases in UNIT_CONVERSIONS.items():
    for _alias, _multiplier in _aliases.items():
        _ALIAS_MAP[_alias] = (_canonical, _multiplier)


def _convert_temperature(value: float, from_unit: str) -> float:
    """Convert Fahrenheit or Kelvin to Celsius."""
    if from_unit == "K":
        return value - 273.15
    return (value - 32.0) * 5.0 / 9.0


def _round_converted(value: float) -> float:
    """Round converted values to avoid floating point noise.

    Keeps up to 6 significant figures. Non-finite inputs (NaN, ±inf) are
    returned unchanged — ``math.floor(math.log10(...))`` raises on them
    and rounding has no meaning. Surfaces if the multiplication step
    overflows on a finite input (e.g. ``1e306 * 1e3``).
    """
    if value == 0:
        return 0.0
    if not math.isfinite(value):
        return value
    magnitude = math.floor(math.log10(abs(value)))
    precision = max(0, 5 - magnitude)
    return round(value, precision)


# --- Field-scoped conversions ---------------------------------------------
#
# Applied only by model fields that opt in (common.py's converting aliases),
# never by normalize_unit_value: "m" is idiomatic for a cable length and "g"
# is grams in a weight field, but on an actuator's stroke or acceleration
# there is one sensible canonical unit and every spelling maps onto it.
# Each table: alias → multiplier to the canonical unit (itself included).
LENGTH_TO_MM: dict[str, float] = {
    "mm": 1.0,
    "m": 1000.0,
    "cm": 10.0,
    "in": 25.4,
    "inch": 25.4,
    "ft": 304.8,
    "μm": 1e-3,
    "um": 1e-3,
}
SCREW_LEAD_TO_MM: dict[str, float] = {
    "mm": 1.0,
    "mm/rev": 1.0,
    "in": 25.4,
    "in/rev": 25.4,
}
LINEAR_SPEED_TO_MM_S: dict[str, float] = {
    "mm/s": 1.0,
    "mm/sec": 1.0,
    "cm/s": 10.0,
    "m/s": 1000.0,
    "m/sec": 1000.0,
    "m/min": 1000.0 / 60.0,
    "in/s": 25.4,
    "in/sec": 25.4,
    "ips": 25.4,
    "mm/min": 1.0 / 60.0,
    "in/min": 25.4 / 60.0,
    "ft/min": 304.8 / 60.0,
    "fpm": 304.8 / 60.0,
}
LINEAR_ACCEL_TO_M_S2: dict[str, float] = {
    "m/s²": 1.0,
    "m/s2": 1.0,
    "m/s^2": 1.0,
    "mm/s²": 1e-3,
    "mm/s2": 1e-3,
    "mm/s^2": 1e-3,
    "m/sec²": 1.0,
    "m/sec2": 1.0,
    "mm/sec²": 1e-3,
    "mm/sec2": 1e-3,
    "in/s²": 0.0254,
    "in/s2": 0.0254,
    "in/sec²": 0.0254,
    # Standard gravity; "g" is gravity here, not grams — field-scoped.
    "G": 9.80665,
    "g": 9.80665,
}


def convert_field_unit(
    value: float, unit: str, table: dict[str, float], canonical: str
) -> tuple[float, str] | None:
    """Convert ``value`` in ``unit`` to ``canonical`` via ``table``.

    Returns None when ``unit`` isn't in the table, so the caller can drop
    a value of the wrong quantity (a linear speed printed in rpm).
    """
    multiplier = table.get(unit.strip())
    if multiplier is None:
        return None
    if multiplier == 1.0:
        return value, canonical
    return _round_converted(value * multiplier), canonical


def normalize_unit_value(value: float, unit: str) -> tuple[float, str]:
    """Normalize a numeric value + unit pair to canonical form.

    Args:
        value: The numeric value as a float.
        unit: The unit string from the datasheet.

    Returns:
        Tuple of (possibly converted numeric value, canonical unit string).
        If the unit is unknown or already canonical, returns inputs unchanged.
    """
    unit_clean = unit.strip()

    if unit_clean not in _ALIAS_MAP:
        return value, unit_clean

    canonical, multiplier = _ALIAS_MAP[unit_clean]

    if multiplier is None:
        converted = _convert_temperature(value, unit_clean)
    else:
        converted = value * multiplier

    converted = _round_converted(converted)

    logger.info(
        "Unit conversion: %s %s → %s %s",
        value,
        unit_clean,
        converted,
        canonical,
    )
    return converted, canonical
