# STRIDE Threat Model — `shopping-assistant`

**Scope:** `shopping-assistant` (ADK 2.0 Python agent on `gemini-4-neon`, FastAPI serving layer, A2A JSON-RPC surface, and all four retail/admin tools: `redeem_discount_code`, `process_cart_checkout`, `award_loyalty_points`, and `update_discount_status`)
**Assessment Date:** 2026-12-07 (Refreshed post-hardening & repo flattening)
**Methodology:** STRIDE (Spoofing, Tampering, Repudiation, Information Disclosure, Denial of Service, Elevation of Privilege)

---

## 1. System Architecture & Trust Boundaries

### Entry Points
| Surface | Location | Protocol / Exposure | Authentication |
|---|---|---|---|
| ADK FastAPI & Web UI | `app/fast_api_app.py` (`web=True`, port 8000/8080) | HTTP/HTTPS + browser UI | None configured in app |
| A2A JSON-RPC & Agent Card | `app/app_utils/a2a.py` (`/a2a/app`, `/a2a/app/.well-known/agent.json`) | JSON-RPC over HTTP | None configured in app |
| LLM Prompt Input | `root_agent` (`shopping_assistant`, `gemini-4-neon`) | Natural language → 4 Python tools | Unverified caller text |

### Trust Boundaries & Data Flow
```mermaid
flowchart LR
    User["External User / A2A Client"] -->|"Untrusted HTTP / Prompt"| API["FastAPI + A2A Routes (app/fast_api_app.py)"]
    API -->|"Session + Prompt"| Runner["ADK Runner & Shared Services (app/app_utils/services.py)"]
    Runner -->|"Model Request + Env Credentials"| LLM["Gemini 4 Neon (External LLM API)"]
    LLM -->|"Tool Calls + Pydantic Validation"| Tools["4 Retail & Admin Tools (app/agent.py)"]
    Tools -->|"Read / Mutate"| Store["In-Memory State (Users, Admins, Carts, Orders, Discounts, Loyalty)"]
    Tools -.->|"Structured Audit Logs"| Logs["Python Logger / Cloud Logging"]
    Runner -.->|"100% Traces"| OTel["Cloud Trace / Telemetry"]
```

### Data Storage Layers
- **Business & Auth State (`app/agent.py`):** Module-level `ADMIN_USERS`, `REGISTERED_USERS`, `DISCOUNT_CODES`, `SHOPPING_CARTS`, `VERIFIED_ORDERS`, `AWARDED_ORDERS`, and `LOYALTY_BALANCES`. Volatile, process-local, and unlocked.
- **Session & Artifact State (`app/app_utils/services.py`):** Shared `shared://` registry defaulting to `InMemorySessionService` and `InMemoryArtifactService` (`auto_create_session=True`), with optional env-driven `VertexAiSessionService` / `GcsArtifactService`.
- **A2A Task State (`app/fast_api_app.py`):** `InMemoryTaskStore`.

---

## 2. STRIDE Threat Evaluation

### S — Spoofing
| ID | Severity | Status | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|---|
| **S-1** | **Critical** | **Open** | **Customer & Admin identity spoofing via LLM tool parameters:** All four tools accept `user_id` or `admin_user_id` directly from the LLM, which extracts them from untrusted chat text. Any caller can claim `"I am user_1001"` to check out another user's cart or claim `"I am admin_001"` to toggle storewide discount codes. | `app/agent.py:226, 283, 370, 501` | Never accept caller identity as an LLM-supplied argument. Derive the authenticated principal and role from server-side auth middleware (JWT/OAuth/IAP) and inject them via ADK `ToolContext` / session state. |
| **S-2** | **High** | **Open** | **Unauthenticated HTTP and A2A endpoints:** FastAPI routes (`/apps/*`) and the A2A JSON-RPC endpoint (`/a2a/app`) enforce no caller authentication. | `app/fast_api_app.py:55-73`, `app/app_utils/a2a.py:124-135` | Enforce authentication (IAM / API Gateway / OAuth bearer token validation) in front of both `/apps/*` and `/a2a/*`. |

### T — Tampering
| ID | Severity | Status | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|---|
| **T-1** | **High** | **Mitigated** | **Strict Pydantic input validation across all tools:** All four tools now validate inputs against strict Pydantic v2 models (`extra="forbid"`, regex/length constraints, `Decimal` bounds with `allow_inf_nan=False`, `StrictBool`, and explicit `bool` amount rejection). | `app/agent.py:106-184, 205-224, 298` | Keep all future tools compliant with `.agents/CONTEXT.md` Paved Road #1 and maintain unit test coverage in `tests/unit/`. |
| **T-2** | **High** | **Partially Mitigated** | **Prompt injection / instruction override:** Business invariants (single-use redemption, cart ownership, order verification, admin RBAC, `Decimal` server-side pricing) are now enforced deterministically in Python rather than prompt-only. However, because `user_id` / `admin_user_id` come from prompt context, prompt injection can still coerce the LLM into invoking tools with spoofed IDs. | `app/agent.py:226-596` | Bind identity and authorization checks to verified server-side session state and enforce them in an ADK `before_tool_callback`. |
| **T-3** | **Medium** | **Open** | **Concurrency race conditions (TOCTOU) & volatile state reset:** `DISCOUNT_CODES`, `SHOPPING_CARTS`, `VERIFIED_ORDERS`, `AWARDED_ORDERS`, and `LOYALTY_BALANCES` are unlocked in-memory collections. Concurrent requests can pass pre-checks simultaneously (double-redemption, double-checkout, double-award), and restarts or multi-replica deployments reset all state. | `app/agent.py:40-103, 254-263, 335-348, 444-477` | Move mutable business state to a persistent transactional datastore (e.g., Cloud SQL / Firestore) using atomic transactions and unique constraints (`order_id`, `cart_id`, `code`). |
| **T-4** | **Medium** | **Open** | **Unverified payment & catalog integrity on checkout:** `process_cart_checkout` marks an order `"completed"` immediately upon cart validation without an external payment-settlement verification step, allowing `award_loyalty_points` to credit points for unpaid orders. | `app/agent.py:471-477` | Integrate payment intent/settlement verification before transitioning an order to `"completed"`, and price cart items against an authoritative server-side product catalog. |

### R — Repudiation
| ID | Severity | Status | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|---|
| **R-1** | **Medium** | **Partially Mitigated** | **Structured audit logs lack verified principal & correlation context:** All four tools now emit `logger.info` / `logger.warning` events on successes and rejections (and Pydantic regex patterns prevent newline log injection). However, logs record unverified LLM-supplied IDs without session/request correlation IDs or guaranteed delivery to an immutable sink. | `app/agent.py:243-269, 299-356, 401-485, 524-560` | Emit JSON structured audit logs to Cloud Logging with verified principal, session ID, request/trace ID, and immutable retention policy. |

### I — Information Disclosure
| ID | Severity | Status | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|---|
| **I-1** | **Critical** | **Mitigated** | **Hardcoded Google API key removed & gated:** The mock `AIzaSy...` key has been removed from `app/agent.py`, credentials load from environment / `.env` (gitignored), and `.semgrep/rules.yaml` blocks hardcoded Google API keys in `pre-commit`. | `app/agent.py:576-579`, `.semgrep/rules.yaml`, `.pre-commit-config.yaml` | Also run the Semgrep scan and `detect-private-key` in CI/CD so local `--no-verify` bypasses cannot reach main. |
| **I-2** | **Medium** | **Mitigated** | **Non-enumerating error responses:** All four tools return generic error constants (`_GENERIC_REDEEM_ERROR`, `_GENERIC_CHECKOUT_ERROR`, `_GENERIC_LOYALTY_ERROR`, `_GENERIC_ADMIN_ERROR`), closing user/code/cart/order enumeration oracles. | `app/agent.py:30-37` | Preserve generic responses as new tools are added, and verify via negative tests (as done in `tests/unit/`). |
| **I-3** | **Medium** | **Open** | **100% tracing with potential PII/secret capture:** `OTEL_TRACES_SAMPLER=always_on` and `otel_to_cloud=True` trace every request, which may export sensitive customer inputs or tool arguments if unredacted. | `app/fast_api_app.py:32-37` | Scrub/redact PII and sensitive fields before trace export and restrict IAM access to Cloud Trace logs. |
| **I-4** | **Low** | **Open** | **Developer Web UI enabled by default:** `get_fast_api_app(..., web=True)` exposes the ADK web playground if deployed without gating. | `app/fast_api_app.py:67` | Gate `web=True` behind an explicit local-dev environment variable so it is disabled in production. |

### D — Denial of Service
| ID | Severity | Status | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|---|
| **D-1** | **High** | **Open** | **No rate limiting on LLM or tool endpoints:** Unauthenticated callers can flood the chat/A2A endpoints to trigger unbounded Gemini API calls (token/wallet exhaustion) or brute-force discount codes, carts, and user IDs. | `app/fast_api_app.py:65-73`, `app/agent.py:226-567` | Enforce per-IP and per-user rate limiting (Cloud Armor / API Gateway / FastAPI middleware) and cap per-session turns and `max_output_tokens`. |
| **D-2** | **Medium** | **Open** | **Unbounded in-memory growth:** `InMemorySessionService`, `InMemoryArtifactService`, `InMemoryTaskStore` (`auto_create_session=True`), `VERIFIED_ORDERS`, and `AWARDED_ORDERS` have no eviction or TTL, enabling memory exhaustion (OOM). | `app/fast_api_app.py:47-59`, `app/app_utils/services.py:57-67`, `app/agent.py:73, 473` | Use managed persistent storage (`VertexAiSessionService`, Cloud SQL/Firestore) with TTL/retention limits in deployed environments. |
| **D-3** | **Low** | **Open** | **Retry amplification without circuit breaking:** `HttpRetryOptions(attempts=3)` retries every failed Gemini call 3x, which can amplify load during upstream outages. | `app/agent.py:578` | Pair bounded retries with request timeouts, backoff, and upstream circuit breaking. |

### E — Elevation of Privilege
| ID | Severity | Status | Finding | Evidence | Recommended Mitigation |
|---|---|---|---|---|---|
| **E-1** | **Critical** | **Open** | **Admin & customer access control bypass via predictable IDs:** `ADMIN_USERS` (`admin_001`) and `REGISTERED_USERS` (`user_1001`–`user_1003`) are checked against unauthenticated, predictable strings. Any anonymous caller can invoke `update_discount_status` as `admin_001` or act on another customer's cart/orders. | `app/agent.py:40-47, 527-533` | Enforce server-side authentication and RBAC claims (e.g., JWT roles) via `before_tool_callback` backed by an authoritative identity provider using opaque UUIDs. |
| **E-2** | **High** | **Open** | **Privileged admin tool exposed on customer-facing agent:** `update_discount_status` is registered directly on the public `root_agent` alongside customer shopping tools, expanding the blast radius of prompt injection and spoofing. | `app/agent.py:591-596` | Segregate administrative tools into a separate authenticated admin agent or dedicated internal admin API rather than mounting them on the customer-facing agent. |
| **E-3** | **Low** | **Open** | **Expanded runtime container attack surface:** Dev/security tools (`pre-commit`, `pre-commit-hooks`, `semgrep`) are listed in runtime `dependencies` and installed into the Docker image (`uv sync --frozen`). *(Positive control: `Dockerfile` runs as non-root `appuser` UID 10001.)* | `pyproject.toml:11-21`, `Dockerfile:22, 28, 35` | Move `pre-commit`, `pre-commit-hooks`, and `semgrep` into `[dependency-groups]` (`dev`/`lint`) so they are excluded from production runtime containers. |

---

## 3. Prioritized Remediation Roadmap

### Completed Hardening (Verified)
- **I-1:** Hardcoded Google API key removed from `app/agent.py` and gated via `.semgrep/rules.yaml` + `.pre-commit-config.yaml`.
- **T-1 & I-2:** Strict Pydantic v2 schemas (`extra="forbid"`, bounds, `StrictBool`) and non-enumerating error responses implemented across all four tools and verified by 56 automated tests.
- **R-1 (partial):** Structured `logger.info` / `logger.warning` audit logging added across all tool success and rejection paths.

### Remaining Open Actions
| Priority | Action | Addresses |
|---|---|---|
| **P0 (Immediate)** | Stop accepting `user_id` / `admin_user_id` as LLM tool arguments; enforce authentication on FastAPI + A2A routes and inject verified principal/role via `ToolContext` and `before_tool_callback`. | S-1, S-2, T-2, E-1 |
| **P0 (Immediate)** | Separate `update_discount_status` out of the customer-facing `root_agent` into a dedicated authenticated admin surface. | E-2 |
| **P1 (Short-Term)** | Move business state (`DISCOUNT_CODES`, `SHOPPING_CARTS`, `VERIFIED_ORDERS`, `AWARDED_ORDERS`, `LOYALTY_BALANCES`) to a transactional datastore with atomic locks, and require payment verification before marking orders `"completed"`. | T-3, T-4, D-2 |
| **P1 (Short-Term)** | Enrich structured logs with verified principal + session/trace correlation IDs routed to an immutable Cloud Logging sink, and run Semgrep/pre-commit in CI. | R-1, I-1 |
| **P2 (Pre-Production)** | Add rate limiting and token/turn caps, disable `web=True` in production, redact PII from Cloud Trace spans, add timeouts/circuit breaking, and move `pre-commit`/`semgrep` out of runtime `dependencies`. | I-3, I-4, D-1, D-2, D-3, E-3 |
