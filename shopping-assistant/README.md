# Shopping Assistant (Secure Agent Lab)

An AI retail shopping assistant built with **Google ADK 2.0** (`google-adk`) and `agents-cli` (`v1.17.0`), designed as a hands-on reference for **shift-left security engineering in AI agent development**.

## Project Purpose

This project demonstrates how to design, build, test, and gate a tool-using LLM agent with security built into every stage of the workflow:

1. **Secure Coding Paved Roads (`.agents/CONTEXT.md`):** Enforces strict Pydantic input validation on agent tools, restricts shell execution via `.agents/hooks.json`, and mandates a TDD Planning Gate with explicit **Security Boundaries & Assertions**.
2. **STRIDE Threat Modeling (`.agents/skills/stride-threat-model/` → `threat_model.md`):** Maps system trust boundaries across FastAPI, A2A JSON-RPC, Gemini API calls, and tool state to identify and prioritize Spoofing, Tampering, Repudiation, Information Disclosure, Denial of Service, and Elevation of Privilege risks.
3. **Hardened Retail Agent Tools (`app/agent.py`):** Implements deterministic server-side validation, RBAC, idempotency, atomic state transitions, structured audit logging, and non-enumerating errors across four retail workflows.
4. **Outcome-Based & TDD Security Testing (`tests/`):** Verifies security invariants and exploit edge cases (replay attacks, privilege escalation, amount tampering, schema injection, deactivated-promo bypasses) deterministically with `pytest`.
5. **Automated Pre-Commit Security Gating (`.pre-commit-config.yaml` + `.semgrep/rules.yaml`):** Blocks commits containing hardcoded Google API keys (`AIzaSy...`) or hygiene issues before code ever enters Git history.

## Agent Tools & Security Controls

| Tool | Purpose | Key Guardrails |
| --- | --- | --- |
| `redeem_discount_code` | Redeem single-use store promo codes (`WELCOME50`, `SUMMER20`) | Requires registered customer ID, enforces active status and single-use replay protection, normalizes inputs |
| `process_cart_checkout` | Validate cart, apply optional discount code, and create a completed order | Strict Pydantic schema (`extra="forbid"`), cart ownership check, atomic cart + discount validation, server-side `Decimal` pricing |
| `award_loyalty_points` | Credit loyalty points (`10 pts / $1`) for verified completed purchases | Strict Pydantic schema, order existence/ownership/status/amount verification, single-award idempotency, structured audit logs |
| `update_discount_status` | Activate or deactivate store discount codes | Admin-only RBAC (`ADMIN_USERS`), `StrictBool` validation, blocks reactivating already-redeemed single-use codes, audit logging |

## Project Structure

```text
shopping-assistant/
├── .agents/
│   ├── scripts/validate_tool_call.py      # Hook validation script
│   ├── skills/stride-threat-model/        # Local STRIDE threat modeling skill
│   ├── CONTEXT.md                         # Secure coding standards & TDD planning gate
│   └── hooks.json                         # PreToolUse command safety gate
├── .semgrep/
│   └── rules.yaml                         # Custom Semgrep rule for Google API keys
├── app/
│   ├── app_utils/                         # A2A and session/artifact service utilities
│   ├── agent.py                           # LlmAgent (`root_agent`), schemas, and tools
│   └── fast_api_app.py                    # FastAPI server, ADK Runner, web UI, and A2A routes
├── tests/
│   ├── eval/                              # Behavioral evaluation config and datasets
│   ├── integration/                       # Agent and server integration tests
│   ├── unit/                              # TDD unit & security boundary test suites
│   └── test_outcome_agent.py              # Outcome-based security tests for discount redemption
├── .pre-commit-config.yaml                # Local pre-commit & Semgrep security hooks
├── agents-cli-manifest.yaml               # agents-cli project manifest
├── Dockerfile                             # Non-root container build definition
├── GEMINI.md                              # AI-assisted development guide
├── pyproject.toml                         # Dependencies and lint/type-check config
├── README.md                              # Project documentation
└── threat_model.md                        # STRIDE threat model assessment
```

## Requirements

- **uv:** Python package and environment manager ([Install](https://docs.astral.sh/uv/getting-started/installation/))
- **agents-cli:** Google Agents CLI (`uv tool install google-agents-cli`)
- **Google Cloud SDK:** Optional, for GCP / Vertex AI deployment ([Install](https://cloud.google.com/sdk/docs/install))

## Quick Start

1. **Install dependencies:**
   ```bash
   cd shopping-assistant
   uv sync
   ```
2. **Configure credentials:** Create `shopping-assistant/.env` with either `GEMINI_API_KEY=<your-key>` (AI Studio) or `GOOGLE_CLOUD_PROJECT` / `GOOGLE_CLOUD_LOCATION` (Vertex AI). Never commit `.env` or hardcode API keys in source files.
3. **Run the security & unit test suites:**
   ```bash
   uv run pytest tests/unit/ tests/test_outcome_agent.py -v
   ```
4. **Launch the local playground:**
   ```bash
   agents-cli playground
   ```

## Common Commands

| Command | Description |
| --- | --- |
| `agents-cli install` | Install project dependencies via `uv` |
| `agents-cli playground` | Launch the local interactive ADK web playground |
| `agents-cli lint` | Run `ruff check`, `ruff format --check`, `codespell`, and `ty check` |
| `agents-cli eval` | Run behavioral evaluations (see `agents-cli eval --help`) |
| `uv run pytest tests/unit/ tests/test_outcome_agent.py` | Run all deterministic unit and security outcome tests |
| `uv run semgrep --config .semgrep/rules.yaml --error .` | Run the custom Semgrep secret-detection scan directly |
| `uv run pre-commit run --all-files` | Run all configured pre-commit security and hygiene gates |

## Project Management & Deployment

| Command | What It Does |
| --- | --- |
| `agents-cli scaffold enhance` | Add deployment targets (Agent Runtime, Cloud Run, GKE), CI/CD, and Terraform |
| `agents-cli infra cicd` | Set up CI/CD pipelines and infrastructure |
| `agents-cli scaffold upgrade` | Upgrade scaffolding while preserving customizations |
| `agents-cli deploy` | Deploy the agent after configuring a deployment target |

## Observability & A2A

- **Observability:** Built-in OpenTelemetry instrumentation exports traces and logs to Cloud Trace, BigQuery, and Cloud Logging.
- **A2A Protocol:** Exposes A2A JSON-RPC (`/a2a/app`) and agent-card routes for interoperability with the [A2A Inspector](https://github.com/a2aproject/a2a-inspector).
