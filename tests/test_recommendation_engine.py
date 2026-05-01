"""
Integration tests for the recommendation engine.
All tests use real MockMemberServiceClient and MockPartnerServiceClient instances.
No unittest.mock.patch — if it's not tested through the real interface, it's not tested.
"""
from __future__ import annotations

import asyncio

import pytest

from api.exceptions import MemberNotFoundError, PartnerNotFoundError, ServiceUnavailableError
from api.models import MemberProfile, LoyaltyTier
from api.services.member_service import MemberServiceClient, MockMemberServiceClient
from api.services.partner_service import MockPartnerServiceClient
from api.services.recommendation_engine import RecommendationEngine

DATA_DIR = "./data"


def make_engine(
    member_client: MemberServiceClient | None = None,
    partner_client=None,
) -> RecommendationEngine:
    return RecommendationEngine(
        member_client=member_client or MockMemberServiceClient(DATA_DIR),
        partner_client=partner_client or MockPartnerServiceClient(DATA_DIR),
        data_dir=DATA_DIR,
        timeout_seconds=2.0,
    )


# ---------------------------------------------------------------------------
# Rule enforcement
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_cruise_excluded_for_bank_of_america():
    engine = make_engine()
    response = await engine.get_recommendations("M001", "BANK_OF_AMERICA")
    categories = [r.category for r in response.recommendations]
    assert "cruise" not in categories


@pytest.mark.asyncio
async def test_cap_of_3_returns_exactly_3_items():
    engine = make_engine()
    response = await engine.get_recommendations("M001", "BANK_OF_AMERICA")
    assert len(response.recommendations) == 3


@pytest.mark.asyncio
async def test_null_cap_returns_all_eligible_items():
    engine = make_engine()
    response = await engine.get_recommendations("M002", "CHASE_TRAVEL")
    # CHASE_TRAVEL has no exclusions and no cap.
    # M002 is gold tier — gold can see silver+gold items (not platinum).
    # silver+gold items in catalog: R001,R002,R004,R005,R006,R007,R008,R010,R011,R012 = 10
    assert len(response.recommendations) == 10
    assert response.rules_applied.cap is None


@pytest.mark.asyncio
async def test_multiple_exclusions_for_aaa():
    engine = make_engine()
    response = await engine.get_recommendations("M003", "AAA_MEMBERSHIP")
    categories = [r.category for r in response.recommendations]
    assert "cruise" not in categories
    assert "business-class" not in categories


@pytest.mark.asyncio
async def test_rules_applied_counts_are_accurate():
    engine = make_engine()
    response = await engine.get_recommendations("M001", "BANK_OF_AMERICA")
    ra = response.rules_applied
    assert ra.total_in_catalog == 12
    assert ra.after_tier_filter >= ra.after_exclusion_filter
    assert ra.after_exclusion_filter >= ra.final_count
    assert ra.final_count == len(response.recommendations)


# ---------------------------------------------------------------------------
# Tier filtering
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_silver_member_cannot_see_platinum_items():
    engine = make_engine()
    response = await engine.get_recommendations("M001", "BANK_OF_AMERICA")
    destinations = [r.destination for r in response.recommendations]
    # Maldives (platinum) and Dubai (platinum) must not appear
    assert "Maldives" not in destinations
    assert "Dubai" not in destinations


@pytest.mark.asyncio
async def test_gold_member_can_see_gold_items_not_platinum():
    engine = make_engine()
    response = await engine.get_recommendations("M002", "CHASE_TRAVEL")
    destinations = [r.destination for r in response.recommendations]
    assert "Tokyo" in destinations        # gold min_tier
    assert "Maldives" not in destinations  # platinum min_tier
    assert "Dubai" not in destinations     # platinum min_tier


@pytest.mark.asyncio
async def test_platinum_member_can_see_all_tiers():
    engine = make_engine()
    response = await engine.get_recommendations("M003", "AAA_MEMBERSHIP")
    destinations = [r.destination for r in response.recommendations]
    # Maldives is platinum — should appear for M003
    assert "Maldives" in destinations


@pytest.mark.asyncio
async def test_tier_comparison_is_case_insensitive():
    """Loyalty tier values from real data sources may vary in case."""
    member_client = MockMemberServiceClient(DATA_DIR)
    # Patch in-memory dict to use mixed case tier
    member_client._data["M001"] = dict(
        member_client._data["M001"], loyalty_tier="Silver"
    )
    engine = make_engine(member_client=member_client)
    # Should not raise KeyError — Pydantic normalises via LoyaltyTier enum
    response = await engine.get_recommendations("M001", "BANK_OF_AMERICA")
    assert len(response.recommendations) > 0


# ---------------------------------------------------------------------------
# Error and failure modes
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_member_not_found_raises_error():
    engine = make_engine()
    with pytest.raises(MemberNotFoundError) as exc_info:
        await engine.get_recommendations("UNKNOWN", "BANK_OF_AMERICA")
    assert exc_info.value.member_id == "UNKNOWN"


@pytest.mark.asyncio
async def test_partner_not_found_raises_error():
    engine = make_engine()
    with pytest.raises(PartnerNotFoundError) as exc_info:
        await engine.get_recommendations("M001", "UNKNOWN_PARTNER")
    assert exc_info.value.partner_id == "UNKNOWN_PARTNER"


@pytest.mark.asyncio
async def test_member_service_unavailable_raises_service_error():
    class BrokenMemberClient(MemberServiceClient):
        async def get_member(self, member_id: str) -> MemberProfile:
            raise RuntimeError("connection refused")

    engine = make_engine(member_client=BrokenMemberClient())
    with pytest.raises(ServiceUnavailableError) as exc_info:
        await engine.get_recommendations("M001", "BANK_OF_AMERICA")
    assert exc_info.value.service == "member|partner"


@pytest.mark.asyncio
async def test_unknown_category_in_exclusion_list_does_not_crash():
    """Exclusion list contains a category no catalog item has — valid response."""
    partner_client = MockPartnerServiceClient(DATA_DIR)
    partner_client._data["CHASE_TRAVEL"] = dict(
        partner_client._data["CHASE_TRAVEL"],
        excluded_categories=["nonexistent-category"],
    )
    engine = make_engine(partner_client=partner_client)
    response = await engine.get_recommendations("M002", "CHASE_TRAVEL")
    # All gold-eligible items still returned — exclusion matched nothing
    assert len(response.recommendations) == 10


@pytest.mark.asyncio
async def test_cap_zero_returns_empty_list():
    partner_client = MockPartnerServiceClient(DATA_DIR)
    partner_client._data["CHASE_TRAVEL"] = dict(
        partner_client._data["CHASE_TRAVEL"],
        recommendation_cap=0,
    )
    engine = make_engine(partner_client=partner_client)
    response = await engine.get_recommendations("M002", "CHASE_TRAVEL")
    assert response.recommendations == []
    assert response.rules_applied.final_count == 0


@pytest.mark.asyncio
async def test_concurrent_requests_no_cross_contamination():
    """10 concurrent calls must each return data for the correct member."""
    engine = make_engine()
    tasks = [
        engine.get_recommendations("M001", "BANK_OF_AMERICA"),
        engine.get_recommendations("M002", "CHASE_TRAVEL"),
        engine.get_recommendations("M003", "AAA_MEMBERSHIP"),
        engine.get_recommendations("M001", "BANK_OF_AMERICA"),
        engine.get_recommendations("M002", "CHASE_TRAVEL"),
        engine.get_recommendations("M003", "AAA_MEMBERSHIP"),
        engine.get_recommendations("M001", "BANK_OF_AMERICA"),
        engine.get_recommendations("M002", "CHASE_TRAVEL"),
        engine.get_recommendations("M003", "AAA_MEMBERSHIP"),
        engine.get_recommendations("M001", "BANK_OF_AMERICA"),
    ]
    expected_member_ids = ["M001", "M002", "M003", "M001", "M002", "M003", "M001", "M002", "M003", "M001"]
    results = await asyncio.gather(*tasks)
    for result, expected_id in zip(results, expected_member_ids):
        assert result.member_id == expected_id
