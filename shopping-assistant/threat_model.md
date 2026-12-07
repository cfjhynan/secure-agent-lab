# STRIDE Threat Model — `shopping-assistant`

**Scope:** `shopping-assistant` (ADK 2.0 Python agent, FastAPI serving layer, A2A JSON-RPC surface, and `redeem_discount_code` tool)
**Assessment Date:** 2026-12-07
**Methodology:** STRIDE (Spoofing, Tampering, Repudiation, Information Disclosure, Denial of Service, Elevation of Privilege)

---

## 1. System Architecture & Trust Boundaries

### Entry Points
| Surface | Location | Protocol / Exposure | Authentication |
|---|---|---|---|
| ADK FastAPI & Web UI | `shopping-assistant/app/fast_api_app.py` (`web=True`, port 8000/8080) | HTTP/HTTPS + browser UI | None configured in app |
| A2A JSON-RPC & Agent Card | `shopping-assistant/app/app_utils/a2a.py` (`/a2a/app`, `/.well-known/agent.json`) | JSON-RPC over HTTP | None configured in app |
| LLM Prompt Input | `root_agent` (`shopping_assistant`, `gemini-3.8-flash`) | Natural language → tool call | Unverified caller text |

### Trust Boundaries & Data Flow
```mermaid
flowchart LR
    User["External User / A2A Client"] -->|"Untrusted HTTP / Prompt"| API["FastAPI + A2A Routes\n(app/fast_api_app.py)"]
    API -->|"Session + Prompt"| Runner["ADK Runner & InMemory Services\n(app/app_utils/services.py)"]
    Runner -->|"Model Request + API Key"| LLM["Gemini 3.8 Flash\n(External LLM API)"]
    LLM -->|"Tool Call: code, user_id"| Tool["redeem_discount_code()\n(app/agent.py)"]
    Tool -->|"Read / Mutate"| Store["In-Memory State\nREGISTERED_USERS & DISCOUNT_CODES"]
    Runner -.->|"100% Traces"| OTel["Cloud Trace / Telemetry"]
```

### Data Storage Layers
- **Business State (`app/agent.py`):** Module-level `REGISTERED_USERS` (`set[str]`) and `DISCOUNT_CODES` (`dict[str, dict[str, Any]]`). Volatile, process-local, and unlocked.
- **Session & Artifact State (`app/app_utils/services.py`):** Defaults to `InMemorySessionService` and `InMemoryArtifactService` (`auto_create_session=True`).
- **A2A Task State (`app/fast_api_app.py`):** `InMemoryTaskStore`.

---

## 2. STRIDE Threat Evaluation

### S — Spoofing
| ID | Severity | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|
| **S-1** | **Critical** | **User ID spoofing via LLM tool parameter:** `redeem_discount_code(code, user_id)` accepts `user_id` directly from the LLM, which extracts it from untrusted user chat text. Any caller can claim `"I am user_1001"` to impersonate a registered customer. | `app/agent.py:49-67` | Never accept identity as an LLM-supplied argument. Derive the authenticated user ID from verified server-side auth middleware (e.g., JWT/OAuth/IAP) and pass it via ADK `ToolContext` / session state. |
| **S-2** | **High** | **Unauthenticated HTTP and A2A endpoints:** FastAPI routes and the A2A JSON-RPC endpoint (`/a2a/app`) enforce no caller authentication. | `app/fast_api_app.py:55-73`, `app/app_utils/a2a.py:124-135` | Enforce authentication (IAM / API Gateway / OAuth bearer token validation) in front of both `/apps/*` and `/a2a/*`. |

### T — Tampering
| ID | Severity | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|
| **T-1** | **High** | **Missing Pydantic input validation on tool parameters:** `redeem_discount_code` parses raw `str` inputs (`code`, `user_id`) rather than validating against a strict Pydantic schema (violating `.agents/CONTEXT.md` Paved Road #1). | `app/agent.py:49-70` | Define a strict Pydantic `BaseModel` (with regex/length constraints and `extra="forbid"`) to validate all tool inputs before business logic executes. |
| **T-2** | **High** | **Prompt injection / instruction override:** Business rules ("Always require a registered user ID...") are partially expressed in the system prompt, which can be manipulated by adversarial user input. | `app/agent.py:112-118` | Enforce all authorization and business invariants deterministically in Python/backend code and ADK `before_tool_callback`, never relying on prompt instructions alone. |
| **T-3** | **Medium** | **Race conditions & volatile state reset:** `DISCOUNT_CODES` is an unlocked in-memory dict. Concurrent requests can pass the `if promo["redeemed"]` check simultaneously (TOCTOU double-redemption), and process restarts or multi-replica deployments reset all codes to unredeemed. | `app/agent.py:33-46, 77-87` | Move discount codes to a persistent transactional datastore (e.g., Cloud SQL / Firestore) using atomic compare-and-swap / unique redemption constraints. |

### R — Repudiation
| ID | Severity | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|
| **R-1** | **Medium** | **No immutable audit trail for redemptions or failures:** Successful redemptions only mutate an in-memory dict (`redeemed_by`), with no timestamp, session ID, caller identity, or structured audit log. Failed attempts (invalid user, invalid code, replay) are not logged at all. | `app/agent.py:59-98` | Emit structured security audit logs (via Cloud Logging) on every redemption attempt (success and failure) containing timestamp, verified principal, session ID, code hash/ID, and outcome. |

### I — Information Disclosure
| ID | Severity | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|
| **I-1** | **Critical** | **Hardcoded Google API key in source code:** `client_kwargs={"api_key": "AIzaSyD-mock-key-value-12345"}` is embedded directly in `app/agent.py`, risking credential exposure in Git history and built container images. | `app/agent.py:109` | Remove hardcoded keys immediately; load credentials via ADC / environment variables backed by GCP Secret Manager, and enforce `.semgrep/rules.yaml` in pre-commit and CI. |
| **I-2** | **Medium** | **User ID & discount code enumeration oracle:** Distinct error messages (`User ID '...' is not registered` vs. `Discount code '...' is invalid` vs. `has already been redeemed`) let attackers enumerate valid user IDs and active promotional codes. | `app/agent.py:61-84` | Return generic failure messages to the user/LLM (e.g., `"Unable to redeem discount code."`) while recording specific failure reasons only in internal audit logs. |
| **I-3** | **Medium** | **100% tracing with potential PII/secret capture:** `OTEL_TRACES_SAMPLER=always_on` and `otel_to_cloud=True` trace every request, which may export sensitive customer inputs or tool arguments if unredacted. | `app/fast_api_app.py:32-37` | Scrub/redact PII and sensitive fields before trace export and restrict IAM access to Cloud Trace logs. |
| **I-4** | **Low** | **Developer Web UI enabled by default:** `get_fast_api_app(..., web=True)` exposes the ADK web playground if deployed without gating. | `app/fast_api_app.py:67` | Gate `web=True` behind an explicit local-dev environment variable so it is disabled in production. |

### D — Denial of Service
| ID | Severity | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|
| **D-1** | **High** | **No rate limiting on LLM or tool endpoints:** Unauthenticated callers can flood the chat/A2A endpoints to trigger unbounded Gemini API calls (token/wallet exhaustion) or brute-force discount codes and user IDs. | `app/fast_api_app.py:65-73`, `app/agent.py:49-98` | Enforce per-IP and per-user rate limiting (e.g., Cloud Armor / API Gateway / FastAPI rate-limit middleware) and cap per-session turns and `max_output_tokens`. |
| **D-2** | **Medium** | **Unbounded in-memory session/task growth:** `InMemorySessionService`, `InMemoryArtifactService`, and `InMemoryTaskStore` with `auto_create_session=True` have no eviction or TTL, enabling memory exhaustion (OOM). | `app/fast_api_app.py:47-59`, `app/app_utils/services.py:57-67` | Use managed persistent session storage (e.g., `VertexAiSessionService` or Cloud SQL) with TTL/retention limits in deployed environments. |
| **D-3** | **Low** | **Retry amplification without circuit breaking:** `HttpRetryOptions(attempts=3)` retries every failed Gemini call 3x, which can amplify load during upstream outages. | `app/agent.py:110` | Pair bounded retries with request timeouts, backoff, and upstream circuit breaking. |

### E — Elevation of Privilege
| ID | Severity | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|
| **E-1** | **High** | **Access control bypass via predictable user IDs:** `REGISTERED_USERS` uses sequential IDs (`user_1001`, `user_1002`, `user_1003`) with no authentication check, allowing any anonymous user to invoke the privileged redemption action on another customer's behalf. | `app/agent.py:27-31, 59-67` | Enforce server-side authentication and authorization before tool execution (e.g., `before_tool_callback` verifying authenticated session principal against an authoritative user directory with opaque UUIDs). |
| **E-2** | **Low** | **Expanded runtime container attack surface:** Security/dev tools (`pre-commit`, `pre-commit-hooks`, `semgrep`) are listed in runtime `dependencies` and therefore installed into the production Docker image (`uv sync --frozen`). *(Positive control: `Dockerfile` already runs as non-root `appuser` UID 10001.)* | `pyproject.toml:11-20`, `Dockerfile:22, 28, 35` | Move `pre-commit`, `pre-commit-hooks`, and `semgrep` into `[dependency-groups]` (`dev`/`lint`) before production builds so they are excluded from runtime containers. |

---

## 3. Prioritized Remediation Roadmap

| Priority | Action | Addresses |
|---|---|---|
| **P0 (Immediate)** | Remove the hardcoded `AIzaSy...` key from `app/agent.py`, load credentials via Secret Manager / ADC, and wire `.semgrep/rules.yaml` into `pre-commit`. | I-1 |
| **P0 (Immediate)** | Stop accepting `user_id` as an untrusted LLM tool argument; derive identity from authenticated session/request context and enforce auth on FastAPI + A2A routes. | S-1, S-2, E-1 |
| **P1 (Short-Term)** | Validate `redeem_discount_code` inputs with a strict Pydantic schema (per `.agents/CONTEXT.md`), genericize error responses, and add structured audit logging. | T-1, T-2, R-1, I-2 |
| **P2 (Pre-Production)** | Add rate limiting, move discount & session state to persistent transactional storage, disable `web=True` in prod, redact traces, and move dev/security packages out of runtime `dependencies`. | T-3, I-3, I-4, D-1, D-2, D-3, E-2 |
