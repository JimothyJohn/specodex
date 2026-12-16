"""A dropped wrong-unit value is logged, a kept or converted one is not.

Contract: when a converting or allow-listed field on LinearActuator /
ElectricCylinder drops a value because its unit is wrong for the field, a
WARNING is logged on the ``specodex.models.common`` logger naming the dropped
unit. A value that converts or is kept logs no such warning.

Kept in its own module: the sibling unit tests silence logging with an
autouse fixture, which would hide exactly what this file asserts.
"""

from __future__ import annotations

import logging
import re

import pytest

from specodex.models.electric_cylinder import ElectricCylinder
from specodex.models.linear_actuator import LinearActuator

LOGGER = "specodex.models.common"

DROPPED = [
    # (model, field, raw value whose unit is wrong for the field, unit)
    (LinearActuator, "stroke", {"value": 5, "unit": "N"}, "N"),
    (ElectricCylinder, "backlash", {"value": 3, "unit": "arcmin"}, "arcmin"),
    (LinearActuator, "max_linear_speed", {"value": 3000, "unit": "rpm"}, "rpm"),
    (ElectricCylinder, "max_linear_speed", {"value": 3000, "unit": "RPM"}, "rpm"),
    (LinearActuator, "lead_screw_pitch", {"value": 5, "unit": "rpm"}, "rpm"),
    (ElectricCylinder, "lead_screw_pitch", {"value": 5, "unit": "Nm"}, "Nm"),
    (LinearActuator, "max_acceleration", {"value": 3, "unit": "Nm"}, "Nm"),
    (ElectricCylinder, "noise_level", {"value": 60, "unit": "Nm"}, "Nm"),
    (
        LinearActuator,
        "operating_humidity_range",
        {"value": 85, "unit": "kPa"},
        "kPa",
    ),
    (ElectricCylinder, "service_life", {"value": 5000, "unit": "kg"}, "kg"),
]

KEPT = [
    (LinearActuator, "stroke", {"value": 3, "unit": "in"}),
    (ElectricCylinder, "stroke", {"value": 100, "unit": "mm"}),
    (LinearActuator, "backlash", {"value": 3, "unit": "arcmin"}),
    (LinearActuator, "max_linear_speed", {"value": 3, "unit": "m/s"}),
    (ElectricCylinder, "max_linear_speed", {"value": 600, "unit": "mm/min"}),
    (LinearActuator, "lead_screw_pitch", {"value": 0.2, "unit": "in/rev"}),
    (LinearActuator, "max_acceleration", {"value": 1, "unit": "G"}),
    (ElectricCylinder, "noise_level", {"value": 60, "unit": "dB(A)"}),
    (LinearActuator, "operating_humidity_range", {"value": 85, "unit": "%RH"}),
    (ElectricCylinder, "service_life", {"value": 5000, "unit": "km"}),
]


def _ids(cases):
    return [f"{c[0].__name__}.{c[1]}={c[2]['unit']}" for c in cases]


def _warnings(caplog) -> list[logging.LogRecord]:
    return [
        r for r in caplog.records if r.name == LOGGER and r.levelno == logging.WARNING
    ]


@pytest.fixture(autouse=True)
def _logging_enabled():
    # Another module may have left logging disabled; this file needs it on.
    logging.disable(logging.NOTSET)
    yield


@pytest.mark.unit
class TestDroppedUnitIsLogged:
    @pytest.mark.parametrize("cls,field,raw,unit", DROPPED, ids=_ids(DROPPED))
    def test_warning_names_the_unit(self, caplog, cls, field, raw, unit) -> None:
        caplog.set_level(logging.WARNING, logger=LOGGER)
        m = cls(product_name="X", manufacturer="Acme", **{field: raw})
        assert getattr(m, field) is None, "precondition: value is dropped"
        warned = _warnings(caplog)
        assert warned, f"no WARNING on {LOGGER} when {field} dropped {raw!r}"
        # Unit spelling is compared case-insensitively: the shared unit
        # normaliser lower-cases RPM before the field sees it.
        token = re.compile(rf"(?<!\w){re.escape(unit)}(?!\w)", re.IGNORECASE)
        assert any(token.search(r.getMessage()) for r in warned), [
            r.getMessage() for r in warned
        ]


@pytest.mark.unit
class TestKeptOrConvertedIsSilent:
    @pytest.mark.parametrize("cls,field,raw", KEPT, ids=_ids(KEPT))
    def test_no_warning(self, caplog, cls, field, raw) -> None:
        caplog.set_level(logging.WARNING, logger=LOGGER)
        m = cls(product_name="X", manufacturer="Acme", **{field: raw})
        assert getattr(m, field) is not None, "precondition: value is kept"
        assert _warnings(caplog) == [], [r.getMessage() for r in _warnings(caplog)]
