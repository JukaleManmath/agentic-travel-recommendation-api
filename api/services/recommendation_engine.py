from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone

from api.exceptions import MemberNotFoundError, PartnerNotFoundError, ServiceUnavailableError
from api.models import (
    CatalogItem,
    MemberProfile,
    PartnerConfig,
    Recommendation,
    RecommendationResponse,
    RulesApplied,
    TIER_ORDER,
)
from api.services.member_service import MemberServiceClient
from api.services.partner_service import PartnerServiceClient


class RecommendationEngine:
    def __init__(
        self,
        member_client: MemberServiceClient,
        partner_client: PartnerServiceClient,
        data_dir: str = "./data",
        timeout_seconds: float = 2.0,
    ) -> None:
        self._member_client = member_client
        self._partner_client = partner_client
        self._timeout = timeout_seconds
        # Catalog is static — load once at init, never per-call.
        path = os.path.join(data_dir, "catalog.json")
        with open(path) as f:
            self._catalog: list[CatalogItem] = [
                CatalogItem.model_validate(item) for item in json.load(f)
            ]

    async def get_recommendations(
        self, member_id: str, partner_id: str
    ) -> RecommendationResponse:
        member, rules = await self._fetch(member_id, partner_id)
        return self._build_response(member, rules)

    async def get_member(self, member_id: str) -> MemberProfile:
        try:
            return await asyncio.wait_for(
                self._member_client.get_member(member_id),
                timeout=self._timeout,
            )
        except MemberNotFoundError:
            raise
        except asyncio.TimeoutError:
            raise ServiceUnavailableError("member", "timeout")
        except Exception as exc:
            raise ServiceUnavailableError("member", str(exc)) from exc

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _fetch(
        self, member_id: str, partner_id: str
    ) -> tuple[MemberProfile, PartnerConfig]:
        """Fetch member + partner config concurrently with a single shared timeout."""
        try:
            member, rules = await asyncio.wait_for(
                asyncio.gather(
                    self._member_client.get_member(member_id),
                    self._partner_client.get_partner_config(partner_id),
                ),
                timeout=self._timeout,
            )
        except (MemberNotFoundError, PartnerNotFoundError):
            raise
        except asyncio.TimeoutError:
            raise ServiceUnavailableError("member|partner", "timeout")
        except Exception as exc:
            raise ServiceUnavailableError("member|partner", str(exc)) from exc
        return member, rules  # type: ignore[return-value]

    def _build_response(
        self, member: MemberProfile, rules: PartnerConfig
    ) -> RecommendationResponse:
        catalog = self._catalog
        total = len(catalog)

        # Step 2+3 — filter by loyalty tier
        member_level = TIER_ORDER[member.loyalty_tier]
        tier_filtered = [
            item for item in catalog
            if TIER_ORDER[item.min_tier] <= member_level
        ]
        after_tier = len(tier_filtered)

        # Step 4 — filter by partner exclusions (READ-ONLY, never hardcoded)
        excluded = {e.lower() for e in rules.excluded_categories}
        exclusion_filtered = [
            item for item in tier_filtered
            if item.category.lower() not in excluded
        ]
        after_exclusion = len(exclusion_filtered)

        # Step 5 — stable sort: member's past categories first
        past_categories = {b.category.lower() for b in member.travel_history}
        sorted_items = sorted(
            exclusion_filtered,
            key=lambda item: 0 if item.category.lower() in past_categories else 1,
        )

        # Step 6 — apply partner cap
        if rules.recommendation_cap is not None:
            capped = sorted_items[: rules.recommendation_cap]
        else:
            capped = sorted_items
        final_count = len(capped)

        # Step 7 — build recommendations with reason string
        recommendations = [
            Recommendation(
                id=item.id,
                destination=item.destination,
                booking_type=item.booking_type,
                category=item.category,
                reason=(
                    "Based on your travel history"
                    if item.category.lower() in past_categories
                    else f"Popular with {member.loyalty_tier.value} tier members"
                ),
            )
            for item in capped
        ]

        return RecommendationResponse(
            member_id=member.member_id,
            partner_id=rules.partner_id,
            recommendations=recommendations,
            rules_applied=RulesApplied(
                cap=rules.recommendation_cap,
                excluded_categories=rules.excluded_categories,
                total_in_catalog=total,
                after_tier_filter=after_tier,
                after_exclusion_filter=after_exclusion,
                final_count=final_count,
            ),
            generated_at=datetime.now(timezone.utc),
        )
