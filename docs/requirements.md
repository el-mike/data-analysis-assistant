# Clarified Requirements

Answers from OpsFleet to the questions in [`requirements-gathering.md`](requirements-gathering.md), plus my own scope decisions.

## Answered by OpsFleet

**1. Product scoping**
- Brand is the only access dimension. A manager owns one or more brands and can analyze only those; the CEO sees everything.
- The manager-to-brand mapping is up to me (config / access table). Distribution centers are irrelevant.

**2. PII**
- Never shown: first/last name, email, street address, postal code, exact coordinates (lat/long, `user_geom`).
- Aggregates only: age, gender, city, state, country, traffic source. Groups below a minimum size are hidden (default 5, configurable, documented).
- Individual customers may be referenced by `user_id` or a stable pseudonymous ID (e.g. salted hash) so follow-ups work. Anything tying an attribute to one individual is blocked.
- PII must never reach the LLM, not just the output.

**3. Saved Reports**
- "Client X" = any entity named in a report (e.g. brand, category).
- A report = question + SQL + answer. Private to its author: only the author can see, modify, delete. Not shared, not even with the CEO.
- Deletion is a hard delete.

**4. Golden Bucket updates**
- Human review doesn't scale; design an approval approach that supports scale.

**5. Scale and constraints**
- Tens to a few hundred execs, few concurrent. Sizing: ~100 active managers/day × ~10 questions, ~1 saved report/manager/day, ~1M new rows/day.
- Any cloud or cloud-agnostic; AWS preferred. Name services and justify.
- No compliance requirements, but PII must never reach the LLM or the output.
- Latency: simple questions 10–30 s; long reports 1–2 min.

**6. Metrics**
- No company-wide definitions. Use sensible defaults (churn = no purchase in 90 days; revenue excludes cancelled and returned items), state the definition used in each answer, allow user overrides.
- Calendar quarters, UTC.
- Definitions are up to me. Revenue excludes cancelled and returned; churn = 90 days.
- KPIs execs use: AOV over time, returned revenue, breakdowns by category.

**7. Authentication**
- Simulated auth in the prototype is fine; the focus is the agent, not the surroundings.

**8. Cost and availability**
- Budget exists; easily configurable; assume $1 per question. Design only, not in prototype.
- HA, 99.5% availability target.


## My own decisions
- Scope: only data-analysis questions, schema questions and follow-up discussion. General business advice is refused.
- Tables: only `orders`, `order_items`, `products`, `users` (allowlist). `events`, `inventory_items`, `distribution_centers` are excluded.
- LLM: HLD is model-agnostic and production-like; prototype uses Gemini.
- Agent framework: LangGraph.
- Cloud: AWS (client's stated preference). BigQuery and Gemini are in the exercise because they're free for candidates; the tech explanation marks which AWS components stand in for them:
  - BigQuery → **Amazon Redshift Serverless** (analytical warehouse, read-only; the brief calls the DB "BQ", workload is analytical, RLS + dynamic data masking for defense in depth). Aurora PostgreSQL noted as the simpler alternative considered.
  - Gemini → **Amazon Bedrock** (HLD stays model-agnostic).
- Our own data (Saved Reports, conversation state, preferences, brand access, budgets, persona versions, Golden Bucket index) lives in **Aurora PostgreSQL**. The retail company's operational DB and ingestion into the warehouse are out of scope (one upstream box, ~1M rows/day).
- Prototype stays on BigQuery + Gemini (AI Studio key), behind warehouse/LLM adapters.
- Persona: tone changes apply globally to all users.
- Failures: if a step of a multi-step analysis/report fails after retries, return a partial answer with the gap clearly flagged rather than no answer.
