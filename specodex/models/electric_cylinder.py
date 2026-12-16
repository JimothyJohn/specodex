from __future__ import annotations

from typing import Literal, Optional

from pydantic import Field

from specodex.models.common import (
    Current,
    Force,
    IpRating,
    MotorMountPattern,
    Power,
    TemperatureRange,
    VoltageRange,
    LengthMM,
    LinearSpeed,
    NoiseLevel,
    ScrewLead,
    ServiceLife,
)
from specodex.models.encoder import EncoderFeedback
from specodex.models.product import ProductBase


class ElectricCylinder(ProductBase):
    """Linear actuator with integrated motor — produces force (N), not torque (Nm).

    Covers products like Faulhaber L-series linear actuators that combine
    a motor, gearhead, and lead screw into a single unit producing linear
    motion. Key differentiator from motors: output is force/stroke, not
    torque/speed.
    """

    product_type: Literal["electric_cylinder"] = "electric_cylinder"
    type: Optional[
        Literal[
            "linear actuator",
            "linear servo",
            "micro linear actuator",
            "tubular linear motor",
        ]
    ] = None
    series: Optional[str] = None

    # --- Linear output specs ---
    stroke: LengthMM = Field(None, description="Maximum linear travel (e.g., in mm)")
    min_stroke: LengthMM = Field(
        None,
        description="Shortest orderable stroke of the series (e.g., in mm); the stroke "
        "is configurable anywhere from min_stroke to stroke",
    )
    stroke_increment: LengthMM = Field(
        None,
        description="Step between orderable strokes (e.g., 50 mm), when the vendor "
        "prints one",
    )
    max_push_force: Force = Field(
        None, description="Maximum push/extend force (e.g., in N)"
    )
    max_pull_force: Force = Field(
        None, description="Maximum pull/retract force (e.g., in N)"
    )
    continuous_force: Force = Field(
        None, description="Continuous rated force (e.g., in N)"
    )
    # Canonical mm/s (mm/sec, m/s, in/s … convert; rpm drops) — common.LinearSpeed.
    max_linear_speed: LinearSpeed = Field(
        None, description="Maximum linear speed unloaded (e.g., in mm/s)"
    )
    positioning_repeatability: LengthMM = Field(
        None, description="Repeatability of positioning (e.g., in mm)"
    )

    # --- Integrated motor specs ---
    rated_voltage: VoltageRange = Field(
        None, description="Rated input voltage (e.g., in V)"
    )
    rated_current: Current = Field(None, description="Rated current draw (e.g., in A)")
    peak_current: Current = Field(None, description="Peak current draw (e.g., in A)")
    rated_power: Power = Field(None, description="Rated motor power (e.g., in W)")
    motor_type: Optional[str] = Field(
        None,
        description="Type of integrated motor (e.g., 'brushless dc', 'brushed dc')",
    )
    # Motor mount pattern (typically just one — electric cylinders are
    # usually a single integrated package). Bridges to
    # Motor.motor_mount_pattern for cross-product queries.
    motor_mount_pattern: Optional[MotorMountPattern] = Field(
        None,
        description="Motor frame designator the cylinder mounts to (e.g. 'NEMA 23').",
    )

    # --- Mechanical ---
    # Canonical mm per revolution (mm/rev, in, in/rev convert).
    lead_screw_pitch: ScrewLead = Field(
        None, description="Lead screw pitch (e.g., in mm/rev)"
    )
    backlash: LengthMM = Field(None, description="Mechanical backlash (e.g., in mm)")
    max_radial_load: Force = Field(
        None, description="Maximum radial load on output shaft (e.g., in N)"
    )
    max_axial_load: Force = Field(
        None, description="Maximum static axial load (e.g., in N)"
    )

    # --- Feedback & control ---
    # Cylinders bundle motor + screw + feedback into one part — single
    # EncoderFeedback (not a list) like Motor.
    encoder_feedback_support: Optional[EncoderFeedback] = Field(
        None, description="Encoder or position feedback type (structured)"
    )
    fieldbus: Optional[str] = Field(
        None, description="Communication interface (e.g., 'CANopen', 'RS-232')"
    )

    # --- Environmental ---
    ip_rating: IpRating = Field(None, description="Ingress Protection rating")
    operating_temp: TemperatureRange = Field(
        None, description="Operating temperature range"
    )
    # Hours/cycles/km stay as published; a mass/force/torque unit drops.
    service_life: ServiceLife = Field(
        None, description="Expected service life (e.g., in hours or cycles)"
    )
    noise_level: NoiseLevel = Field(None, description="Noise level (e.g., in dBA)")
