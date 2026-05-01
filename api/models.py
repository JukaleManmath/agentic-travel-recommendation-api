from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, field_validator


class LoyaltyTier(str, Enum):
    SILVER = "silver"
    GOLD = "gold"
    PLATINUM = "platinum"


TIER_ORDER: dict[LoyaltyTier, int] = {
    LoyaltyTier.SILVER: 1,
    LoyaltyTier.GOLD: 2,
    LoyaltyTier.PLATINUM: 3,
}


class BookingRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    destination: str
    booking_type: str
    category: str
    booked_at: str


class MemberProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    member_id: str
    name: str
    loyalty_tier: LoyaltyTier
    partner_id: str
    travel_history: list[BookingRecord]

    @field_validator("loyalty_tier", mode="before")
    @classmethod
    def normalise_tier(cls, v: object) -> object:
        # Real member data services may return "Silver", "GOLD", etc.
        # Normalise to lowercase before enum validation.
        if isinstance(v, str):
            return v.lower()
        return v


class PartnerConfig(BaseModel):
    # extra="ignore" ensures new fields added by the partner config service
    # never crash this service — we only enforce rules we know about.
    model_config = ConfigDict(extra="ignore")

    partner_id: str
    partner_name: str
    recommendation_cap: int | None  # None = unlimited
    excluded_categories: list[str]


class CatalogItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    destination: str
    booking_type: str
    category: str
    min_tier: LoyaltyTier


class Recommendation(BaseModel):
    id: str
    destination: str
    booking_type: str
    category: str
    reason: str  # human-readable rationale surfaced to the AI agent


class RulesApplied(BaseModel):
    cap: int | None
    excluded_categories: list[str]
    total_in_catalog: int
    after_tier_filter: int
    after_exclusion_filter: int
    final_count: int


class RecommendationResponse(BaseModel):
    member_id: str
    partner_id: str
    recommendations: list[Recommendation]
    rules_applied: RulesApplied
    generated_at: datetime
