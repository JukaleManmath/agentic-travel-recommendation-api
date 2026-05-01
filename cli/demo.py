"""
Arrivia AI Concierge — CLI Demo

Usage:
  python cli/demo.py                                              # interactive
  python cli/demo.py --member-id M001 --partner-id BANK_OF_AMERICA
  python cli/demo.py --member-id M001 --partner-id BANK_OF_AMERICA --via-mcp
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

import httpx

API_BASE = "http://localhost:8000"
MCP_SSE  = "http://localhost:8001/sse"

MEMBERS = [
    ("M001", "John Smith",    "silver",   "BANK_OF_AMERICA"),
    ("M002", "Sarah Lee",     "gold",     "CHASE_TRAVEL"),
    ("M003", "Mike Johnson",  "platinum", "AAA_MEMBERSHIP"),
]


# ---------------------------------------------------------------------------
# REST path
# ---------------------------------------------------------------------------

async def fetch_member_rest(member_id: str, partner_id: str) -> dict:
    async with httpx.AsyncClient(base_url=API_BASE, timeout=10.0) as client:
        r = await client.get(f"/members/{member_id}", params={"partner_id": partner_id})
        r.raise_for_status()
        return r.json()


async def fetch_recommendations_rest(member_id: str, partner_id: str) -> dict:
    async with httpx.AsyncClient(base_url=API_BASE, timeout=10.0) as client:
        r = await client.get("/recommendations", params={"member_id": member_id, "partner_id": partner_id})
        r.raise_for_status()
        return r.json()


# ---------------------------------------------------------------------------
# MCP path
# ---------------------------------------------------------------------------

async def fetch_recommendations_mcp(member_id: str, partner_id: str) -> dict:
    from mcp.client.sse import sse_client
    from mcp import ClientSession

    async with sse_client(MCP_SSE) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(
                "get_recommendations",
                {"member_id": member_id, "partner_id": partner_id},
            )
            return json.loads(result.content[0].text)


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------

def print_member(member: dict) -> None:
    history = ", ".join(b["destination"] for b in member["travel_history"])
    print(f"\n  Name:    {member['name']}")
    print(f"  Tier:    {member['loyalty_tier']}")
    print(f"  Partner: {member['partner_id']}")
    print(f"  History: {history}")


def print_recommendations(data: dict, via_mcp: bool = False) -> None:
    ra = data["rules_applied"]
    transport = "MCP" if via_mcp else "REST"
    excluded = ", ".join(ra["excluded_categories"]) or "none"
    cap = str(ra["cap"]) if ra["cap"] is not None else "unlimited"

    print(f"\n  Partner rules (via {transport}):")
    print(f"    Cap:      {cap}")
    print(f"    Excluded: {excluded}")
    print(
        f"\n  Catalog: {ra['total_in_catalog']}"
        f" → after tier filter: {ra['after_tier_filter']}"
        f" → after exclusion: {ra['after_exclusion_filter']}"
        f" → final: {ra['final_count']}"
    )

    recs = data["recommendations"]
    if not recs:
        print("\n  No recommendations after applying partner rules.")
        return

    print("\n  Recommendations:")
    for i, r in enumerate(recs, 1):
        print(f"    {i}. {r['destination']:<18} {r['booking_type']:<14} {r['category']:<12} — {r['reason']}")

    removed = ra["after_tier_filter"] - ra["after_exclusion_filter"]
    if removed > 0:
        cats = ", ".join(ra["excluded_categories"])
        print(f"\n  [{removed} item(s) removed by {data['partner_id']} exclusion rules: {cats}]")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def run(member_id: str, partner_id: str, via_mcp: bool) -> None:
    print("\n=== Arrivia AI Concierge — Demo ===")

    # Member profile always fetched via REST
    print(f"\nFetching member profile for {member_id}...")
    try:
        member = await fetch_member_rest(member_id, partner_id)
    except httpx.HTTPStatusError as e:
        print(f"  Error: {e.response.json()}")
        sys.exit(1)
    except httpx.ConnectError:
        print(f"  Error: API not reachable at {API_BASE}. Is it running?")
        sys.exit(1)
    print_member(member)

    # Recommendations via REST or MCP
    transport_label = "MCP (http://localhost:8001/sse)" if via_mcp else "REST"
    print(f"\nFetching recommendations via {transport_label}...")
    try:
        if via_mcp:
            data = await fetch_recommendations_mcp(member_id, partner_id)
        else:
            data = await fetch_recommendations_rest(member_id, partner_id)
    except httpx.HTTPStatusError as e:
        print(f"  Error: {e.response.json()}")
        sys.exit(1)
    except httpx.ConnectError as e:
        print(f"  Error: service not reachable. {e}")
        sys.exit(1)

    print_recommendations(data, via_mcp=via_mcp)
    print()


def interactive() -> tuple[str, str]:
    print("\n=== Arrivia AI Concierge — Demo ===\n")
    print("Available members:")
    for mid, name, tier, partner in MEMBERS:
        print(f"  {mid}  {name:<14} {tier:<10} {partner}")

    member_ids = [m[0] for m in MEMBERS]
    while True:
        member_id = input("\nEnter member_id: ").strip()
        if member_id in member_ids:
            break
        print(f"  Unknown member. Choose from: {', '.join(member_ids)}")

    partner_id = next(m[3] for m in MEMBERS if m[0] == member_id)
    via_mcp_input = input("Use MCP transport? [y/N]: ").strip().lower()
    via_mcp = via_mcp_input == "y"
    return member_id, partner_id, via_mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Arrivia AI Concierge CLI Demo")
    parser.add_argument("--member-id", help="Member ID (e.g. M001)")
    parser.add_argument("--partner-id", help="Partner ID (e.g. BANK_OF_AMERICA)")
    parser.add_argument("--via-mcp", action="store_true", help="Use MCP transport instead of REST")
    args = parser.parse_args()

    if args.member_id and args.partner_id:
        member_id = args.member_id
        partner_id = args.partner_id
        via_mcp = args.via_mcp
    else:
        member_id, partner_id, via_mcp = interactive()

    asyncio.run(run(member_id, partner_id, via_mcp))


if __name__ == "__main__":
    main()
