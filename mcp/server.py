from __future__ import annotations

import os

import httpx
from mcp.server.fastmcp import FastMCP

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000")
MCP_PORT = int(os.getenv("MCP_PORT", "8001"))

# host/port are constructor args in this version of the mcp SDK
mcp = FastMCP("arrivia-travel-recommendations", host="0.0.0.0", port=MCP_PORT)


@mcp.tool()
async def get_member_profile(member_id: str, partner_id: str) -> str:
    """Get a travel member's profile, loyalty tier, and last 5 bookings.

    Args:
        member_id: The member's unique ID (e.g. M001)
        partner_id: The partner's unique ID (e.g. BANK_OF_AMERICA)
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            response = await client.get(
                f"{API_BASE_URL}/members/{member_id}",
                params={"partner_id": partner_id},
            )
            if response.status_code == 404:
                return str({"error": "member_not_found", "member_id": member_id})
            response.raise_for_status()
            return response.text
        except httpx.TimeoutException:
            return str({"error": "upstream_timeout"})
        except httpx.HTTPError as exc:
            return str({"error": "upstream_unavailable", "detail": str(exc)})


@mcp.tool()
async def get_recommendations(member_id: str, partner_id: str) -> str:
    """Get personalized travel recommendations filtered and capped by the
    partner's business rules (category exclusions, recommendation cap).
    Response includes rules_applied showing exactly what filtering ran.

    Args:
        member_id: The member's unique ID (e.g. M001)
        partner_id: The partner's unique ID (e.g. BANK_OF_AMERICA)
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            response = await client.get(
                f"{API_BASE_URL}/recommendations",
                params={"member_id": member_id, "partner_id": partner_id},
            )
            if response.status_code == 404:
                return response.text  # structured error JSON from API
            if response.status_code == 503:
                return response.text
            response.raise_for_status()
            return response.text
        except httpx.TimeoutException:
            return str({"error": "upstream_timeout", "timeout_seconds": 10})
        except httpx.HTTPError as exc:
            return str({"error": "upstream_unavailable", "detail": str(exc)})


if __name__ == "__main__":
    mcp.run(transport="sse")
