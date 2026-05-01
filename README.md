# Agentic Travel Recommendations API

An MCP-enabled internal service that allows AI agents to query member travel history, loyalty tier, and partner-specific rules to generate personalized travel recommendations — powering arrivia's AI Concierge feature.

---

## Quick Start

### Option A — Docker (recommended, matches production topology)

```bash
docker-compose up --build
```

Both containers start automatically. The `mcp` container waits for the `api` healthcheck to pass before starting.

- API: `http://localhost:8000` — REST endpoints + `/docs`
- MCP: `http://localhost:8001/sse` — Claude / MCP clients connect here
- API health: `curl http://localhost:8000/health`

Then run the CLI demo against both:

```bash
# REST path
python cli/demo.py --member-id M001 --partner-id BANK_OF_AMERICA

# MCP path (goes through port 8001 → port 8000 → engine)
python cli/demo.py --member-id M002 --partner-id CHASE_TRAVEL --via-mcp

# Interactive mode — pick member and transport at the prompt
python cli/demo.py
```

### Option B — Local (faster for development)

```bash
# 1. Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Terminal 1 — start the API
uvicorn api.main:app --reload --port 8000

# 4. Terminal 2 — start the MCP server (required for --via-mcp)
python mcp/server.py

# 5. Verify both are up
curl http://localhost:8000/health   # → {"status":"ok"}
curl http://localhost:8001/sse      # → SSE stream (Ctrl+C to stop)
```

Then run the CLI demo (same commands as Docker above).

### Run tests

```bash
pytest tests/ -v
```

All 15 tests run against the mock services locally — no containers required.

---

## Project Structure

```
arrivia-travel-recommendations/
├── api/
│   ├── main.py                        # FastAPI app — /health, /members, /recommendations
│   ├── config.py                      # Settings (pydantic-settings) + DI factories
│   ├── models.py                      # All Pydantic models including RulesApplied
│   ├── exceptions.py                  # MemberNotFoundError, PartnerNotFoundError, ServiceUnavailableError
│   ├── services/
│   │   ├── member_service.py          # Abstract base + MockMemberServiceClient
│   │   ├── partner_service.py         # Abstract base + MockPartnerServiceClient (READ-ONLY)
│   │   └── recommendation_engine.py   # Core filter logic (8-step algorithm)
│   └── utils/
│       └── logger.py                  # Structured JSON logging
├── mcp/
│   └── server.py                      # MCP server — HTTP/SSE on port 8001
│                                      # Thin translation layer; calls API via httpx
├── data/
│   ├── members.json                   # 3 mock members
│   ├── partners.json                  # 3 mock partners (READ-ONLY)
│   └── catalog.json                   # 12 travel items with min_tier
├── cli/
│   └── demo.py                        # End-to-end CLI demo (REST and --via-mcp)
├── tests/
│   └── test_recommendation_engine.py  # All rule, tier, error, and concurrency tests
├── docker-compose.yml                 # Two services: api (8000) + mcp (8001)
├── Dockerfile
├── requirements.txt
└── .env.example
```

---

## Section A — Architecture & Trade-offs

### Architecture Overview

The service is composed of four logical layers:

```
AI Agent (Claude / MCP client)
        |
        | HTTP/SSE  port 8001
        v
  MCP Server  (mcp/server.py)           container: mcp
   exposes: get_recommendations, get_member_profile
   thin translation only — zero business logic
        |
        | HTTP (httpx)  internal network
        v
  Recommendation API  (api/main.py)     container: api  port 8000
   /health  /members/{id}  /recommendations
        |
   Recommendation Engine
    1. fetch member + partner concurrently (asyncio.gather, 2s timeout)
    2. filter catalog by loyalty tier (min_tier)
    3. filter by partner excluded_categories
    4. prefer member's past categories (stable sort)
    5. apply partner recommendation_cap
    6. return results + rules_applied metadata
        |
       / \
      /   \
data/      data/
members    partners
.json      .json          data/catalog.json
(mock)     (READ-ONLY)    (12 items, min_tier)
```

**MCP Server:** Thin translation layer — zero business logic. Translates `tools/call` into HTTP calls to the API. All rule enforcement lives in the API, so bypassing MCP still enforces partner rules. Uses the `mcp` Python SDK with HTTP/SSE transport.

**Recommendation Engine:** Stateless. Per call: fetch member and partner config concurrently (2s timeout), filter catalog by tier, apply exclusions, sort by past categories, apply cap, return results. Every response includes `rules_applied` metadata showing counts at each filter stage — on-call diagnosis is a single field read.

**Mock Services:** Both clients implement abstract base classes. Mocks read JSON files. Swapping for real HTTP clients is one DI change in `config.py`.

**Transport:** MCP over SSE — standard HTTP, compatible with existing load balancers and container orchestration.

---

### Design Trade-offs

**1. MCP-over-SSE vs. stdio**

SSE runs as a standalone HTTP service; any agent connects via URL. stdio requires the server to be a child process of the client — incompatible with a container deployment. The downside is persistent connections, handled by standard load balancer keep-alive. stdio sidecar-per-partner was rejected: multiplies process management and on-call burden.

**2. Stateless engine vs. Redis TTL cache for partner config**

Partner config is fetched on every call, never cached. When a partner changes a rule, the next request sees it immediately — no cache invalidation required. A 60-second Redis TTL would cut latency but would serve excluded content (e.g., cruises) during the staleness window, which is a compliance risk. Correctness over latency for the first four weeks; caching is a Week 5+ improvement once the risk window is evaluated.

**3. Two containers (MCP separate from API) vs. single process**

All business logic lives in the API — bypassing MCP still enforces partner rules. The MCP layer is a thin translation layer containing zero rule enforcement. Two containers means each can be independently health-checked and restarted at 2am without taking the other down. A single-process alternative is simpler but conflates the translation layer with business logic and makes the MCP transport harder to replace independently.

---

### Handling Partner Configuration Changes

Partner config is fetched at call time, not at startup. When a partner changes their cap or adds an exclusion, the next `get_recommendations` call for that partner fetches the updated config and enforces it immediately — no restart or migration required.

If a new rule type is introduced (e.g., "exclude destinations in country X"), `PartnerConfig` gets a new optional field and the engine gets a new filter step. Both are additive changes; the partner config service remains read-only.

The critical failure decision: if the partner config service is unavailable, should the engine fail open (serve without rules) or fail closed (return 503)? This service fails closed. Failing open risks serving excluded content — a compliance violation. The 503 is logged with `partner_id` and `member_id` so on-call can scope the impact.

---

## Section B — Production Readiness & Incident Response

### Incident Runbook Entry

**Title:** AI Concierge showing cruise recommendations for partner with cruise exclusion

**Severity:** S2 — Partner compliance violation, visible to end users

**Alert that triggers this runbook:** `cruise_recommendation_served{partner_id="<PID>"}` counter increments for a partner where `excluded_categories` contains `"cruise"`. Also triggered by a member support ticket.

**Step 1 — Reproduce and confirm scope**

```bash
# Call the recommendation endpoint directly with the affected partner ID
curl -s "http://localhost:8000/recommendations?member_id=<MID>&partner_id=<PID>" \
  | jq '.recommendations[].category'

# Check if cruise appears in the output
```

If cruise recommendations appear, confirm the exclusion is present in the partner config:

```bash
curl -s "http://localhost:8000/debug/partner-config?partner_id=<PID>" \
  | jq '.excluded_categories'
```

**Step 2 — Identify the failure layer**

There are three possible causes:

| Cause | Evidence | Fix |
|---|---|---|
| Partner config service returned missing exclusion | Config debug endpoint shows no cruise exclusion | Escalate to partner config team; no code change on this service |
| Recommendation engine bug: exclusion not applied | Config shows exclusion, but recommendations include cruise | Bug in `recommendation_engine.py:apply_partner_rules()` |
| Stale cached config (if cache is enabled) | Config endpoint returns exclusion, but cached version does not | Flush cache key for partner ID |

**Step 3 — Immediate mitigation**

If cause is (2) or (3), redeploy with the fix. If cause is (1), the partner config service is the system of record. Escalate. Do not hard-code the exclusion on this side — the constraint is that partner config is read-only and authoritative.

**Step 4 — Verify and close**

Repeat Step 1 after the fix. Check structured logs for the partner ID in the 30 minutes before the incident started to determine how many members were affected.

**Step 5 — Post-incident**

Add a test case: `test_cruise_excluded_when_partner_config_says_so`. This should have existed before shipping. Add it now and make it a required test for any future change to `apply_partner_rules()`.

---

### Part B2 — Required Reasoning Question (answered without AI assistance)

**Scenario where an AI coding assistant gives a plausible but incorrect answer:**

Suppose I ask an AI assistant: "Implement partner-specific rule enforcement — a partner can cap recommendations at N or exclude certain categories." The AI produces code like:

```python
PARTNER_RULES = {
    "BANK_A": {"cap": 3, "excluded": ["cruise"]},
    "BANK_B": {"cap": None, "excluded": []},
}

def apply_rules(partner_id, recommendations):
    rules = PARTNER_RULES.get(partner_id, {})
    filtered = [r for r in recommendations if r.category not in rules.get("excluded", [])]
    return filtered[:rules.get("cap")]
```

This looks correct and runs in tests. The specific error: the rules are hardcoded in the service, not fetched from the partner config service. The constraint says partner config is read-only and authoritative — meaning my service must read from it, not duplicate it. If a partner changes their cap in the config service, this code never sees it. The AI produced plausible code that satisfies a naive reading of the requirement but violates the architectural contract.

**How I would catch this:**

1. Re-read the constraint before reviewing the AI's output: "partner configuration is read-only — you can only read from it." Hardcoding rules is the opposite of reading from it.
2. Ask: "what happens if a partner changes their cap?" Trace through the code. Answer: nothing changes until someone edits `PARTNER_RULES` and redeploys. That is wrong.
3. Write the test that the AI's code would fail: fetch partner config from the mock service, change the mock's return value, call `get_recommendations`, and assert the new cap is respected without restarting the server.

The check before acting on AI output for business rule enforcement: always trace the data flow from the authoritative source of the rule (partner config service) through to the enforcement point. If the rule's value appears anywhere as a literal in the code rather than a fetched value, it is wrong.

---

## Section C — AI Usage Log

### Interaction 1 — MCP server boilerplate

**What I asked:** "Show me how to set up an MCP server in Python using the `mcp` SDK with SSE transport, with a typed tool schema."

**What it gave:** A working server using `stdio` transport with `@mcp.tool()` decorators. The tool schemas were correct. The transport and process model were wrong for a containerized service.

**What I changed:** Switched to SSE transport and separated the MCP server into its own standalone container (`mcp/server.py`) calling the recommendation API over HTTP via `httpx`. The AI's stdio example requires the MCP server to be a child process of the client — incompatible with a containerized deployment where agents connect from a different host. A standalone HTTP service means any agent connects by URL and the MCP layer can be independently restarted without touching the API.

---

### Interaction 2 — MCP SDK `run()` method signature

**What I asked:** "How do I start the FastMCP SSE server on a specific host and port?"

**What it gave:** `mcp.run(transport="sse", host="0.0.0.0", port=8001)` — passing `host` and `port` as arguments to `run()`.

**What it actually did at runtime:** `TypeError: FastMCP.run() got an unexpected keyword argument 'host'`. The AI generated a plausible call signature that does not exist in mcp v1.27.

**How I caught it and fixed it:** Read the installed SDK source directly at `.venv/lib/.../mcp/server/fastmcp/server.py`. Found that `host` and `port` are constructor arguments to `FastMCP()`, not arguments to `run()`. Fixed to `FastMCP("name", host="0.0.0.0", port=8001)` then `mcp.run(transport="sse")`. The AI's answer was plausible — the signature it generated is what you'd expect from a well-designed API — but it was wrong for this specific version. Always verify SDK method signatures against the installed source, not the AI's memory of the API.

---

### Interaction 3 — Test structure for partner rule enforcement

**What I asked:** "Write pytest tests for the recommendation engine's rule enforcement."

**What it gave:** Unit tests using `unittest.mock.patch` to mock the partner config service. The tests passed.

**What I rejected:** The `mock.patch` approach. Mocking the mock service adds a layer of indirection that tests nothing about the actual integration between the engine and the service client interface. If the `MockPartnerServiceClient` has a bug, `mock.patch` would hide it. I rewrote the tests to instantiate `MockPartnerServiceClient` directly, pass it into the engine, and call the full stack. The test for dynamic rule changes (`test_new_exclusion_respected_without_restart`) mutates the mock's in-memory dict and re-calls the engine — that test is only possible because we use real instances, not patches.

---

## Four-Week Delivery Scope

| Week | Ships |
|---|---|
| 1 | Data models (Member, PartnerConfig, Recommendation), mock services, recommendation engine with rule enforcement, unit + integration tests |
| 2 | MCP server with `get_recommendations` and `get_member_profile` tools, SSE transport, FastAPI mount |
| 3 | CLI demo end-to-end, debug endpoints, structured logging with `partner_id` and `member_id` on every log line, Dockerfile + docker-compose |
| 4 | Health check endpoint, on-call runbook (Section B above), load test against mock services, README finalized |

**Not in scope for four weeks (Week 5+):**
- Real upstream service clients (replace mocks)
- Partner config TTL caching with Redis
- Authentication / API key enforcement per partner
- Metrics (Prometheus / CloudWatch)
- `get_partner_rules` MCP tool (informational, lower priority)

---

## Environment Variables

See `.env.example` for all variables.

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `development` | `production` disables debug endpoints |
| `LOG_LEVEL` | `INFO` | Logging level |
| `DATA_DIR` | `./data` | Path to JSON mock data directory |
| `UPSTREAM_TIMEOUT_SECONDS` | `2.0` | Timeout for member + partner fetches |
| `API_BASE_URL` | `http://localhost:8000` | MCP server → API base URL |
| `MCP_PORT` | `8001` | MCP server HTTP port |

---

## API Reference

### REST (port 8000)

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Health check — `{"status": "ok"}` |
| `GET` | `/members/{member_id}?partner_id=` | Member profile |
| `GET` | `/recommendations?member_id=&partner_id=` | Recommendations with `rules_applied` |
| `GET` | `/debug/partner-config?partner_id=` | Partner config (disabled in production) |

Every `GET /recommendations` response includes:
```json
"rules_applied": {
  "cap": 3,
  "excluded_categories": ["cruise"],
  "total_in_catalog": 12,
  "after_tier_filter": 8,
  "after_exclusion_filter": 6,
  "final_count": 3
}
```

### MCP Tools (port 8001, SSE)

Claude connects to: `http://localhost:8001/sse`

| Tool | Parameters | Description |
|---|---|---|
| `get_recommendations` | `member_id`, `partner_id` | Recommendations respecting partner rules |
| `get_member_profile` | `member_id`, `partner_id` | Member profile and loyalty tier |
