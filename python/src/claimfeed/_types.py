"""The shapes the API answers with. Field meanings: https://claimfeed.app/api.html"""

from __future__ import annotations

from typing import Literal, TypedDict


class LineItem(TypedDict):
    service_date: str | None
    procedure_code: str | None
    description: str | None
    billed: float | None
    allowed: float | None
    plan_paid: float | None
    patient_responsibility: float | None


class _ClaimBase(TypedDict):
    id: str
    service_date: str | None
    patient: str
    provider: str | None
    insurer: str | None
    status: str | None
    billed: float | None
    allowed: float | None
    plan_paid: float | None
    patient_responsibility: float | None
    sample: bool


class Claim(_ClaimBase):
    line_items: list[LineItem] | None


class ClaimDetail(_ClaimBase):
    service_end_date: str | None
    patient_relationship: str
    connection_id: str | None
    line_items: list[LineItem]
    documents: list[str]


class Connection(TypedDict):
    id: str
    insurer: str
    status: str
    status_label: str
    last_successful_sync: str | None
    sample: bool


class Account(TypedDict):
    plan: str
    connections: int
    key_name: str
    key_expires_at: str | None


class SpendingGroup(TypedDict):
    key: str
    claims: int
    billed: float
    allowed: float
    plan_paid: float
    patient_responsibility: float
    claims_without_amounts: int
    claims_in_process: int
    claims_without_allowed_amount: int
    claims_without_plan_paid: int
    claims_without_patient_responsibility: int


GroupBy = Literal["year", "patient", "provider"]


class Withheld(TypedDict):
    count: int
    reasons: list[str]


class Spending(TypedDict):
    group_by: GroupBy
    from_date: str | None
    to_date: str | None
    groups: list[SpendingGroup]
    totals: SpendingGroup
    withheld: Withheld
    sample: bool
