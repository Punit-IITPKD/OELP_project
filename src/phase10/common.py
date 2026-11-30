"""Shared vocabulary for Phase 10 wire and Python contracts."""

from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


Token = Annotated[str, StringConstraints(min_length=1, pattern=r"^\S(?:.*\S)?$")]
Version = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
PositiveInt = Annotated[int, Field(gt=0)]
NonnegativeInt = Annotated[int, Field(ge=0)]
Days = PositiveInt
Probability = Annotated[float, Field(ge=0, le=1)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
Amount = Annotated[str, StringConstraints(pattern=r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")]
State = Literal["READY", "READY_WITH_LIMITATIONS", "NEEDS_CONFIRMATION", "NEEDS_DATA", "UNAVAILABLE"]
ModuleId = Literal[
    "segmentation", "stochastic_retention", "purchase_clock", "next_purchase_date",
    "next_purchase_amount", "revenue_at_risk", "behavior_change", "trajectory_fda",
    "explainability", "reliability", "retention_optimization",
]


def _utc(value: AwareDatetime) -> AwareDatetime:
    if value.utcoffset().total_seconds() != 0:
        raise ValueError("canonical timestamps require a zero UTC offset")
    return value


UtcTime = Annotated[AwareDatetime, AfterValidator(_utc), Field(json_schema_extra={"pattern": r"(Z|\+00:00)$"})]


class TimeRange(Contract):
    start: UtcTime
    end_exclusive: UtcTime

    @model_validator(mode="after")
    def ordered(self):
        if self.start >= self.end_exclusive:
            raise ValueError("range must have positive duration")
        return self


class Money(Contract):
    amount: Amount
    currency: Currency
    basis: Literal["gross_purchase", "net_after_adjustments", "refund", "unit_price", "intervention_cost"]


class Artifact(Contract):
    artifact_id: Token
    media_type: Token
    sha256: Digest
    schema_id: Token | None = None
    schema_version: Version | None = None
    row_count: NonnegativeInt | None = None

    @model_validator(mode="after")
    def schema_pair(self):
        if (self.schema_id is None) != (self.schema_version is None):
            raise ValueError("artifact schema identifier and version must be paired")
        return self


class Limitation(Contract):
    code: Token
    detail: Token
    affected_outputs: list[Token]


class Population(Contract):
    definition: Token
    denominator: NonnegativeInt
    included: NonnegativeInt
    exclusion_reason: Token | None = None

    @model_validator(mode="after")
    def valid_counts(self):
        if self.included > self.denominator:
            raise ValueError("included count exceeds denominator")
        if self.included < self.denominator and not self.exclusion_reason:
            raise ValueError("excluded population requires a reason")
        return self


class ForecastWindow(Contract):
    as_of: UtcTime
    horizon_days: Days
    target_definition: Token
