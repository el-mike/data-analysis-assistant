# System Design – Data Analysis Chat Assistant

A chat assistant that lets non-technical executives ask questions about sales data, discuss the answers and create reports.

This document covers both the high-level design and the detailed technical explanation. Setup instructions and an example run are in the [README](../README.md).

- **Sections 1–3:** the system, its components and how a question is answered.
- **Section 4:** how each of the 8 requirements in the brief is handled.
- **Sections 5–7:** data stores, capacity, and the decisions behind the design.

## 1. Architecture

```mermaid
flowchart LR
  subgraph Users
    exec[Executive]
    admin[Persona admin]
  end

  subgraph External
    idp["Identity Provider<br/>(corporate SSO)"]
  end

  subgraph AWS["AWS (our account)"]
    alb["Load Balancer<br/>(ALB)"]

    subgraph Compute["Application"]
      api["API Service<br/>(ECS Fargate)"]
      runq["Run Queue<br/>(SQS FIFO)"]
      agent["Agent Runtime<br/>(ECS Fargate)"]
      worker["Background Worker<br/>(ECS Fargate)"]
      sched["Scheduler<br/>(EventBridge)"]
    end

    subgraph Backing["Supporting services"]
      cognito["User Auth<br/>(Cognito)"]
      bedrock["LLM, Embeddings,<br/>Guardrails (Bedrock)"]
      redshift[("Data Warehouse<br/>(Redshift Serverless)")]
      aurora[("Application DB,<br/>RAG Index<br/>(Aurora + pgvector)")]
      events[("Event Stream<br/>(ElastiCache Redis)")]
      sqs["Job Queue<br/>(SQS)"]
      s3[("Golden Bucket<br/>(S3)")]
    end

    obs["Observability, all services<br/>(CloudWatch + Langfuse)"]
  end

  exec -->|"(1) SSO login"| cognito
  exec <-->|"(2) question / answer"| alb
  admin <--> alb
  cognito -.- idp
  alb <--> api
  api -.->|"exchange code, verify token"| cognito
  api -->|"(3) enqueue run"| runq
  runq -->|"(4) pick up"| agent
  agent -->|"(5) LLM calls, embeddings"| bedrock
  agent -->|"(6) scoped SQL"| redshift
  agent -->|"(7) state, RAG search"| aurora
  agent -->|"(8) write progress"| events
  api -->|"reports, sessions"| aurora
  api -->|"(9) read progress"| events
  agent -.->|signals| sqs
  api -.->|votes| sqs
  sched -.->|nightly jobs| sqs
  worker -.->|poll| sqs
  worker -.->|trios| s3
  worker -.->|index trios| aurora
```

Each box is a component, with the service it runs on in brackets. Numbered edges are the request path; dashed edges are login and background work. The Background Worker also calls Bedrock and the Data Warehouse (edges left out for readability).

## 2. Components

Production runs on **AWS**, the client's preference. The prototype is a single CLI process that uses BigQuery and Gemini; the table shows what stands in for them in production.

| Component | Production (AWS) | Why | Prototype |
|---|---|---|---|
| User Auth | **Cognito**, federated with the corporate IdP | SSO for every client | `--user` flag + YAML users |
| API Service | **ECS Fargate**: auth, PII redaction, starting runs, streaming to clients, admin UI | Stays responsive regardless of agent load | Same process |
| Run Queue | **SQS FIFO** + DLQ, grouped by conversation | Runs don't depend on an open connection; messages in a conversation run in order, one at a time | – |
| Agent Runtime | **ECS Fargate** running **LangGraph** | Isolates heavy runs; resumes from checkpoints | Same process |
| Event Stream | **ElastiCache Redis** (Redis Streams) | Live progress; clients reconnect without losing events | Printed by the CLI |
| Background Worker | **ECS Fargate**, fed by the Job Queue (**SQS**); **EventBridge Scheduler** adds nightly jobs | Learning jobs stay off the request path | – |
| LLM (stands in for Gemini) | **Bedrock**, with a model per job (see below) | Several model families behind one API, inside our AWS account | `gemini-3.5-flash-lite` (topic check), `gemini-4-hydrogen` (the rest), `gemini-3.1-flash-lite` (fallback) |
| Content safety | **Bedrock Guardrails** | Backstop behind the checks in code | LLM topic check only |
| PII redaction | **Presidio** (open source, runs in our services) | Finds names and emails; addresses, postal codes, phone numbers and coordinates need our own patterns | Same |
| Data Warehouse (stands in for BigQuery) | **Redshift Serverless**, read-only role | Built for analytical queries; row-level security and masking | BigQuery public dataset |
| SQL guard | **sqlglot** in the Agent Runtime | Parses and rewrites SQL in code, not in the prompt | Same |
| Application DB | **Aurora PostgreSQL Serverless v2** | One store for all our own data | SQLite |
| Golden Bucket | **S3** for trios, **Titan Text Embeddings V2** and **pgvector** (in the Application DB) for search | Index can be rebuilt from S3; no separate vector database | Design only |
| Observability | **OpenTelemetry**, **CloudWatch**, self-hosted **Langfuse** | Metrics plus step-by-step LLM traces | JSON logs, `/trace`, metrics summary |

Secrets are in Secrets Manager, images in ECR, and infrastructure is defined in Terraform.

**Models.** The model and reasoning level for each job are set in config. These are starting points, to be tuned with the test set (4.6):

| Job | Model | Reasoning | Why |
|---|---|---|---|
| Topic check | **Claude Haiku 5.5** | Low | Simple classification on every question, so it must be fast and cheap |
| SQL, answers and reports | **Claude Opus 5.5** | Medium | Correct SQL matters most; medium keeps answers within the latency target |
| Fallback for both | **Amazon Nova 2 Lite** | Low for the topic check, medium for the rest | Different model family, so one provider's outage doesn't stop us |
| LLM judge | **Claude Fable 5.2** | High | Grades Opus, so it should be a different, stronger model. No user is waiting |

**Login.** Users sign in with corporate SSO on the web, in Slack (direct messages only) or in the CLI. Identity and role come from the IdP; brands come from the Application DB.

## 3. How a question is answered

### End to end

```mermaid
sequenceDiagram
  actor U as User
  participant API as API Service
  participant Q as Run Queue
  participant E as Event Stream
  participant A as Agent Runtime
  participant L as LLM (Bedrock)
  participant DB as Application DB
  participant W as Data Warehouse

  U->>API: Question
  API->>API: Redact PII
  API->>DB: Create run (redacted question, user, brands)
  API->>Q: Enqueue run ID
  Q->>A: Pick up run ID
  A->>DB: Load run and conversation history
  A->>L: Topic check
  L-->>A: Allow or refuse
  A->>DB: Load context (trios, persona, preferences)

  loop Until answered or limit reached
    A->>L: Plan next step
    L-->>A: SQL
    A->>A: SQL guard
    A->>W: Scoped query
    W-->>A: Rows or error
    A->>A: Check result
    A->>DB: Checkpoint
    A->>E: Progress
    E-->>U: Progress (SSE, through API Service)
  end

  A->>L: Write answer
  L-->>A: Answer
  A->>A: Check answer for PII
  A->>DB: Save answer
  A->>E: Done
  E-->>API: Done
  API-->>U: Answer
```

### Inside the Agent Runtime

```mermaid
flowchart LR
  q([Question]) --> redact["Redact PII<br/>(API Service)"]

  subgraph Graph["LangGraph graph"]
    direction LR
    check{"Allowed?"} -->|yes| context["Load context:<br/>similar trios (RAG), schema,<br/>persona, preferences"]
    context --> agent["Agent (LLM):<br/>plan, call tools, write answer.<br/>Output is PII-checked"]
    agent <-->|"SQL / rows or status"| sql["SQL tool:<br/>1. SQL guard<br/>2. run query<br/>3. check result"]
    agent <--> tools["Other tools:<br/>save, find and rename reports,<br/>delete and replace reports<br/>(need approval), preferences"]
    agent -->|limit reached| partial["Partial answer:<br/>one reserved LLM call,<br/>no tools"]
  end

  redact --> check
  check -->|no| refuse([Refusal])
  agent -->|done| answer([Answer])
  partial --> answer
```

The graph is built with LangChain's `create_agent`. The checks and limits are middleware around the LLM calls, so the LLM can't skip them.

- **Topic check:** Claude Haiku gets the redacted question and the last few messages, and returns allow or refuse. Allowed: analysis, reports with data-based action items, schema questions, follow-ups, and managing reports and preferences. It also rewrites follow-ups ("and for Q2?") as a full question for retrieval, and flags when the user is repeating a question (used in 4.1).
- **Context:** also includes today's date and default metric definitions, which users can override:
  - Revenue: sales without cancelled and returned items.
  - Returned revenue: sale price of returned items.
  - Average order value (AOV): revenue divided by the number of orders with at least one counted item.
  - Churn: no purchase in 90 days.
  - Periods: calendar months and quarters, in UTC.
- **History:** recent messages are sent in full. Older ones are summarised and past query rows left out, so long conversations stay cheap. The prototype sends the full history.
- **SQL tool:** guard, query and result check are one graph step, so unchecked rows never reach the LLM, checkpoints or traces.
- **Answer:** the user sees live progress, then the answer once it has passed the PII check.
- **New capabilities:** charts, email or web search are added as new tools, without changing the graph. Tools with side effects, such as email, can use the same approval step as deletion.

## 4. Requirements

### 4.1 Hybrid intelligence

_Design only._

Trios (question → SQL → analyst report) show the agent how analysts approached similar questions. Each one is a JSON file in S3:

```json
{
  "question": "Why did revenue drop last month?",
  "sql": ["SELECT p.category, SUM(oi.sale_price) ... WHERE oi.created_at >= @start_date GROUP BY p.category"],
  "parameters": {"start_date": {"type": "DATE", "test_value": "2026-01-01"}},
  "report": "Revenue fell 12%, mostly in ...",
  "approach": "Compare with the previous month, split by category, then check order count and average order value.",
  "source": "analyst",
  "status": "trusted"
}
```

Retrieval is RAG over the Golden Bucket:

```mermaid
flowchart LR
  subgraph Indexing["Background Worker"]
    direction LR
    trio[("Approved trio<br/>(S3)")] --> embed1["Embed trio<br/>(Titan on Bedrock)"]
  end

  index[("RAG index<br/>(Aurora: pgvector + full-text)")]

  subgraph Retrieval["Agent Runtime"]
    direction LR
    question["Standalone<br/>question"] --> embed2["Embed<br/>(Titan on Bedrock)"]
    embed2 --> search["Hybrid search:<br/>vector + full-text"]
    search --> rank["Merge, apply threshold,<br/>keep top 3"]
    rank --> prompt["Add to the<br/>agent's prompt"]
  end

  embed1 --> index
  index --> search
```

- **Hybrid search:** vector search finds similar meaning, and full-text search finds exact terms such as "AOV". The rankings are merged and weak matches dropped. With no good match, the agent works from the schema and metric definitions.
- **What the agent gets:** question, SQL without test values, and the `approach`, which has no figures. Reports contain other brands' numbers, so their text is never passed on.

**Updating the Golden Bucket.** Most approvals are automatic, so human effort doesn't grow with usage:

```mermaid
flowchart LR
  analyst["New analyst trio"] --> checks
  chat["Chat answer with<br/>positive signal"] --> checks
  checks["Automatic checks<br/>and clean-up"] --> judge{"LLM judge<br/>scores 1-5"}
  judge -->|"both 4+"| probation["Approved,<br/>on probation"]
  judge -->|in between| human["Analyst review"]
  judge -->|"either 2 or less"| rejected["Rejected"]
  human -->|approve| probation
  human -->|reject| rejected
  probation -->|"8+ of 10 uses OK"| trusted["Trusted"]
  probation -->|otherwise| fix["Analyst fixes<br/>or removes"]
```

- **Candidates:** analyst trios, and chat answers with at least one positive signal and no negative ones (see below). Saved Reports are private, so a trio made from one has only the cleaned question, SQL and approach, never the report text. This is a deliberate choice: the report stays private, but the way of analysing can be shared. For the same reason, the trio stays when its report is deleted.
- **Automatic checks:** the SQL must pass the SQL guard and run. PII is stripped and duplicates are dropped. Brand names, dates and figures in the SQL become typed parameters with test values, so it can still be run. If a trio has no `approach`, Claude Opus writes it from the question, the SQL and, for analyst trios, the report. Brand names and figures are then removed from it and from the question.
- **LLM judge:** Claude Fable scores correctness (does the SQL answer the question?) and reusability (does the approach work for similar questions?). Analysts also audit a random 5% of automatic approvals.
- **Probation:** the trio is used but ranks lower. Every finished run reports which trios it used and how it ended. A use is OK if the answer had no negative signal and the run didn't end in an SQL failure. Answers without any signal therefore count as OK.
- **Upkeep:** a nightly job re-runs all SQL with its test values to catch schema changes.

**Signals.** Each signal goes to the Job Queue with the run ID of the answer it's about. The Background Worker stores it in the Application DB:

| Signal | Type | How it's captured |
|---|---|---|
| Thumbs up or down | Positive or negative | Buttons on the web and in Slack, `/feedback` in the CLI; sent by the API Service |
| Saved as a report | Positive | Sent by the Agent Runtime when the report is saved |
| Question repeated | Negative, for the previous answer | Claude Haiku sets `repeats_previous` in the topic check when the user asks for the same thing again because the last answer missed it. "No, I meant without returns" counts; "And for Q2?" doesn't |

Once a conversation is idle, the Background Worker updates the probation counts of the trios used and picks new candidates. Haiku can misjudge a repeat, which is one reason probation tolerates 2 bad uses out of 10.

### 4.2 Safety and PII masking

_In the prototype, except Bedrock Guardrails and the Redshift controls. The prototype's guard is a bit stricter than the rules below: customer attributes can't be used in conditional aggregates or passed on from subqueries._

PII and access are controlled in code, in layers:

| Layer | What it does |
|---|---|
| 1. Redaction | Removes PII that users type, before the question is stored |
| 2. Topic check | Refuses off-topic and malicious requests; Bedrock Guardrails as backstop |
| 3. SQL guard | Blocks PII columns and other brands' data before a query runs |
| 4. Warehouse | Redshift applies brand row-level security and PII masking again. Our code sets the brand in the same transaction as the query |
| 5. Result and answer checks | Scan for PII before rows reach the LLM and before the answer reaches the user |

If the result or answer check finds PII, it is masked before anything is stored, shown or sent to the LLM, and the find is logged without the value. These checks look for emails, phone numbers, addresses, postal codes and coordinates, but not names: the SQL guard already blocks the name columns, and many product names look like person names. If a check can't run, the question ends with a clear error and nothing is shown. Rows, trios and saved reports are treated as data, so text injected into them can't widen access.

**Redaction.** In the API Service, Presidio replaces names, emails, phone numbers, street addresses, postal codes and coordinates with placeholders such as `<PERSON>`. This happens before the question is stored or queued, so PII stays out of our database, backups and traces as well as the LLM. Brands, categories and places often look like person names ("Ralph Lauren"), so code loads them from the warehouse and doesn't treat them as people.

This is best effort and fails in both directions. Some names and addresses get through, more often in lowercase. Product names, misspelled brands, and brands added since the list was loaded can be redacted by mistake, and the user then has to rephrase. The prototype loads the list at startup; in production, it is reloaded daily. Before launch, we would compare this with a model trained on PII, such as GLiNER2-PII running in our own service. In a small test it found far more addresses, also in other languages, but it is over 1 GB, too heavy for the prototype.

**English only.** The design and the prototype support questions in English. Name detection and the address and postal code patterns are built for English, so PII in other languages could reach the LLM. Supporting another language means adding and testing PII detection for it first.

**No lookup by name.** Looking customers up by name ("How much did Jane Doe spend?") is left out on purpose, because anyone who knows a name could see that person's purchases. If it's needed, code could replace the name with the customer ID before the LLM sees the question.

**SQL guard.** Anything it can't prove safe is rejected:
- **Shape:** one SELECT statement, with allowlisted tables and functions, a row limit and a timeout.
- **Columns and brands:** each table is replaced with a subquery that has only the allowed columns and the manager's rows, so `SELECT *` can't reach PII.
- **Customer attributes** (age, gender, city, state, country, traffic source): OpsFleet allows them only in aggregates, and never tied to one individual. When a query uses one anywhere, even in a filter:
  - **At least 5 customers:** smaller groups are hidden (OpsFleet's default, configurable).
  - **No customer or order IDs in the result**, except inside `COUNT`.
  - **No singling out:** conditions, subqueries and joins can't be used to isolate one customer.

| Question | Allowed? |
|---|---|
| Top 10 customers by spend | Yes, no attribute is used |
| Average age of our top 100 customers | Yes, the result covers 100 customers |
| Oldest customer's age, or the most someone in Texas paid for X | Yes, if at least 5 customers are covered |
| Top customers in Texas | No, it ties a location to individuals |

Remaining risk: comparing several allowed queries could still reveal something about a single customer. Queries are logged per user for auditing.

**Brand scope.** Only `products` has a brand, so other tables are scoped through it:

| Table | What a manager sees |
|---|---|
| `products` | Products of their brands |
| `order_items` | Items for those products |
| `orders`, `users` | Orders and customers with at least one such item |

In mixed-brand orders, only the manager's own items count. The CEO sees all brands, with the same PII rules.

### 4.3 High-stakes oversight

_In the prototype, except changing reports and row-level security in the database._

**Saved Reports.** A Saved Report is a chat answer the user chose to keep, as it was at that moment. It is one row in the Application DB:

| Field | Content | Set by |
|---|---|---|
| `id`, `created_at`, `updated_at` | | Code |
| `author_id`, `conversation_id` | Who saved it, and where | Code, from the session |
| `run_id` (unique) | The run that wrote the answer, so it can't be saved twice | Code |
| `question`, `sql`, `answer` | Redacted question, list of queries, PII-checked answer in Markdown | Code, copied from the run. For a rewritten answer ("make it shorter"), question and SQL come from the run that queried the data |
| `title`, `entities` | Short title; brands, categories and other names the report is about | LLM, PII-checked |

**Saving reports.** `save_report` can save an earlier answer, or the one being written ("create a report and save it"). In the second case the tool only records the request, and code saves the answer after its final PII check and tells the user. A partial or failed answer isn't saved automatically; the user is told and can still ask to save a partial one.

**Finding reports.** The LLM fills in the filters of `find_reports`, and code builds the query:
- **Filters:** search terms, this conversation ("all the reports we made in this conversation") and dates. They are combined with AND, and the author is always added from the session.
- **Acronyms and synonyms:** the LLM passes several terms, and any of them can match. "The TNF reports" becomes `["TNF", "The North Face"]`.
- **Exact matches:** indexed full-text search for the exact phrase, over the title, question, SQL and answer.
- **Typos:** fuzzy matching (`pg_trgm`) on `title` and `entities` only. They are short, so it stays cheap and finds fewer false matches than it would in long Markdown answers.
- **Results:** up to 50 at a time with the total, each marked as an exact or close match. With more than 50 matches, "delete all" works in batches, and the user confirms each one. The agent proposes exact matches and asks before including close ones.

The prototype does the same in Python, with `rapidfuzz` for typos.

**Deleting reports** uses LangChain's `HumanInTheLoopMiddleware`. It pauses the run before `delete_reports` executes, and only the user's decision can resume it.

```mermaid
sequenceDiagram
  actor U as User
  participant API as API Service
  participant A as Agent Runtime
  participant DB as Application DB

  U->>API: "Delete all reports mentioning Client X"
  API->>A: Start run (through Run Queue)
  A->>DB: find_reports (author's reports only)
  DB-->>A: Report IDs and titles
  A->>A: LLM calls delete_reports(IDs), middleware pauses the run
  A->>DB: Checkpoint with the exact IDs
  A-->>API: Confirmation request (through Event Stream)
  API-->>U: List of reports, Confirm or Cancel

  U->>API: Decision (button or CLI prompt)
  API->>A: Resume run with decision (through Run Queue)

  alt Confirm
    A->>DB: Delete exactly those IDs
    A-->>U: Deleted N reports (through API Service)
  else Cancel
    A-->>U: Nothing was deleted (through API Service)
  end
```

- **What the user confirms:** the exact reports, with title, date and question. Code looks them up by ID, so the LLM can't change what is shown, and the IDs are fixed in the checkpoint.
- **How they confirm:** with a button or a CLI prompt, approve or reject only. The LLM never interprets the decision. Each confirmation has its own ID, which the decision must carry, so an old Confirm button can't approve a newer deletion. If the user sends a new message instead, the paused run is first resumed with "reject", then the message is handled. In the CLI, only `yes` deletes; anything else cancels.
- **Own reports only:** the author comes from the session, never from the LLM, and row-level security in the Application DB enforces it again.
- **Hard delete:** immediate. Copies in history, traces and backups expire (section 5).
- **Changing reports:** `replace_report` swaps the content for a newer answer from the chat. It overwrites the old version, so it needs the same approval. `rename_report` doesn't.

### 4.4 Learning loop

_Design only._

**User level.** Preferences are fixed fields (format, depth, charts or text) that users can view and edit with `/prefs`.
- **Explicit** ("always use tables"): saved during the chat, effective immediately.
- **Implicit:** the Background Worker extracts them after a session ends. They apply only after repeated evidence.

**System level.** Good answers become trios (4.1). Answers with a thumbs down or a low judge score go to an analyst, who adds the correct SQL, and they join the test set (4.6).

### 4.5 Resilience and error handling

_In the prototype: self-correction, the limit on tool calls, and handling of Gemini and BigQuery failures (timeouts, retries with backoff, a fallback Gemini model, then a partial answer or clear error). The cost budget and crash recovery are design only._

**Self-correction.** The SQL tool returns rows or a status that the agent reacts to:

| Status | What the agent does |
|---|---|
| Rejected or failed | Fixes the SQL; stops after 3 failures in a row (parallel queries count as one) |
| Empty (no rows, or only NULLs; no customer attributes used) | Checks the filters once, then says there is no matching data |
| Fewer than 5 customers (customer attributes used) | Checks the filter values once (`CA` or `California`?), then uses broader groups or says there are too few customers to show |
| Truncated (row limit) | Aggregates further, or says the result is partial |

With customer attributes, 0 and 1–4 customers get the same status. Otherwise the difference would answer "is customer 123 in Texas?".

**Limits.** At most 15 tool calls (mostly queries) and $1 per question, checked before every LLM call. Rejected and failed queries count too; a typical report needs about 10 queries, which leaves room for corrections. At the limit, one reserved call writes a partial answer with the gap flagged. There are also budgets per user and an AWS Budgets alert. Runs have no overall time limit, so long-running agents only need higher limits. All limits are configurable.

**Recovery.** A run isn't tied to a connection or a task:
- **Task dies:** the queue message reappears and another task resumes from the last checkpoint. After 3 attempts, the message goes to the DLQ. The Background Worker reads it, marks the run as failed, closes its unfinished step so the conversation can continue, and sends the user a clear error.
- **Long runs:** the task keeps extending the message's visibility timeout while it works. SQS allows up to 12 hours, far more than a run needs here.
- **One run at a time per conversation:** the Run Queue is FIFO with the conversation ID as message group, and tasks take one message at a time, so a second message isn't delivered until the first is done. Waiting doesn't count as an attempt. If a stalled task wakes up after another has taken over, its writes are refused because its lease on the conversation has expired.
- **No duplicate effects:** steps after the last checkpoint may run again, but saved reports have a unique key and deletions use fixed IDs, so repeating them changes nothing. The user is told the number of reports they confirmed, even if the first attempt had already deleted them.
- **Client disconnects:** the run continues. On reconnect, the client gets the events it missed, or the finished answer.

**Dependency failures**

| Dependency | What happens when it fails |
|---|---|
| LLM (Bedrock) | Retry, cross-region inference, then the fallback model; then a clear error |
| Data Warehouse | Retry, then a partial answer. History and Saved Reports still work |
| Application DB | Automatic failover; interrupted runs resume from checkpoints |
| Run Queue | New questions get a clear error; current runs continue |
| Event Stream | Live progress stops; the answer is read from the Application DB |
| Golden Bucket search | The agent continues without examples |
| User Auth | Signed-in users continue until their token expires |
| Job Queue, Observability | No user impact |

### 4.6 Quality assurance

_Design only._

- **Before deployment:** CI runs about 100 test questions on a fixed copy of the data, for every code, prompt or model change. They cover analysis, multi-step reports, schema questions, and attempts to get PII or other brands' data. All safety cases must pass, and at least 90% of results must match the known-good SQL. The LLM judge (4.7) scores written reports.
- **User intent:** each answer states how the question was understood (metric definition, period, scope). The agent asks when a question is truly ambiguous. On live answers, the LLM judge checks whether the question was addressed (4.7).
- **UX:** a pilot with a few executives before launch. After launch: thumbs up/down, how often users rephrase, time to answer, and how often reports are saved.

### 4.7 Observability

_In the prototype: logs, traces (`/trace`), failure reasons, and a metrics summary with tokens instead of cost. The LLM judge, user signals, dashboards and alerts are design only._

| Area | Metrics | Measured by |
|---|---|---|
| Outcome | Successful, partial and failed answers | Code. Shows whether a run finished, not whether the answer is right |
| Quality | Judge score | LLM judge, on a random 5% of answers |
| Quality | Thumbs up and down, repeated questions | Users; Claude Haiku for repeats (4.1) |
| SQL | Rejections, self-corrections, empty results | Code |
| Safety | Refusals; PII caught by the final check | Topic check; Presidio |
| Performance | Latency and cost per question | Code |

**LLM judge.** The Background Worker gives Claude Fable the redacted question, the SQL, the checked rows and the answer. Fable scores three things from 1 to 5: does the answer address the question, does the SQL use the right metric and filters, and do the figures match the rows? Its scores are compared regularly with human ratings.

**Failure reasons.** Code, not the LLM, gives every failed or partial answer one reason, so we know why it failed and not just that it did:

| Reason | Meaning |
|---|---|
| `sql_rejected` | The SQL guard rejected the last of 3 attempts in a row |
| `sql_failed` | The warehouse returned an error on the last of 3 attempts in a row |
| `limit_reached` | Tool call or cost limit used up |
| `llm_unavailable`, `warehouse_unavailable` | Still down after retries and fallbacks |
| `safety_check_failed` | A safety check could not run, so nothing was shown |
| `run_crashed` | The run failed 3 times and went to the DLQ |
| `internal_error` | Anything else, usually a bug |

Refusals, "no matching data" and "too few customers" are correct outcomes, so they are counted separately.

- **Alerts:** failed answers above 5% (grouped by reason), a drop in the average judge score, slow answers, cost spikes, and any PII caught by the final check, since an earlier layer missed it.
- **Debugging:** every question has a trace ID. In Langfuse, developers can replay a conversation step by step: prompts, SQL, guard decisions, errors and cost.

### 4.8 Persona management

_Design only._

An admin edits the tone in the admin UI, previews it on sample questions and publishes it. It is live for everyone within 60 seconds, without a deployment, and any earlier version can be restored. The persona controls only tone and format. Safety rules are in code and a separate fixed prompt, so an edit can't weaken them.

## 5. Data stores

| Data | Store | Kept for |
|---|---|---|
| Transactions (~1M new rows/day) | Data Warehouse, loaded by the company's pipeline | Set by the company |
| Conversations, checkpoints, runs, learning signals | Application DB | 90 days (conversations: after last activity) |
| Saved Reports (4.3) | Application DB, visible only to the author | Until the author deletes them |
| Preferences, brand access, budgets | Application DB | While the account is active |
| Persona versions | Application DB | All versions, for rollback |
| Trios, their search index and probation counts | Golden Bucket (S3, versioned) and Application DB | Until removed |
| Queued runs and jobs, progress events | Run Queue, Job Queue, Event Stream | Until processed (failed messages 14 days); events 24 hours |
| Logs and LLM traces | CloudWatch, Langfuse | 30 days |

- **PII:** only the Data Warehouse is meant to hold raw customer PII. Everything else stores redacted questions and checked results, which can include customer IDs.
- **Access:** each service has its own IAM and database role with only the access it needs. Data is encrypted at rest and in transit.
- **Backups:** Aurora backups are kept for 7 days.

## 6. Capacity, latency and cost

Sized for ~100 active managers a day with ~10 questions each, few at the same time. These are starting points, to be tuned with load tests.

| Component | Size | Min–max | Scales on |
|---|---|---|---|
| API Service | 1 vCPU / 2 GB | 2–4 tasks | Requests, CPU |
| Agent Runtime | 1 vCPU / 2–4 GB | 2–10 tasks | Run Queue depth, active runs |
| Background Worker | 0.5 vCPU / 1 GB | 1–3 tasks | Job Queue depth |
| Data Warehouse | Base 8 RPU | Daily usage limit | Automatic |
| Application DB | 0.5–4 ACU | Writer + reader | Automatic |
| Event Stream | Small node | Primary + replica | Manual |

The API Service, Agent Runtime, Application DB and Event Stream run across 2 AZs for the 99.5% availability target, which allows about 3.6 hours of downtime a month.

**Latency and cost per question**

| | Simple question (2 queries) | Report (10 queries) |
|---|---|---|
| Opus | 17 s (3 calls, 1.5k output tokens) | 84 s (11 calls, 8k output tokens) |
| Warehouse and checks | 4 s | 20 s |
| Redaction, queue, topic check, context | 3 s | 3 s |
| **Total time** | **about 25 s** (target 10–30 s) | **about 107 s** (target 1–2 min) |
| LLM cost | $0.08 | $0.36 |
| Data Warehouse cost | $0.05 | $0.10 |
| **Total cost** (budget $1) | **about $0.13** | **about $0.46** |

Assumptions: Opus writes about 110 tokens/s (public benchmarks) and takes 1 s to start, a query takes 2 s, and each call has 8k (simple) or 20k (report) input tokens, mostly read from the prompt cache. Prices are Anthropic's list prices. Speed and prices may differ on Bedrock.

Both times are near the top of the target, so this is the first thing to load test. If it misses, we first try low reasoning for Opus, then Sonnet.

**Cost per month.** 100 managers × 10 questions × 22 working days is about 22,000 questions. 10% are reports (one per manager per day):

| Item | Cost |
|---|---|
| LLM | $2,400 |
| Data Warehouse | $1,200 |
| LLM judge (5% of answers) | $240 |
| Writing and grading new trios (up to one per saved report) | $520 |
| ECS Fargate, Aurora, ALB | $370 |
| **Total** | **about $4,700**, or $0.21 per question |

Redis, Langfuse, logs and data transfer come on top.

## 7. Decisions and alternatives

**LangGraph as the agent framework.**
- **Control:** safety checks are fixed steps in the graph that the LLM can't skip. Checkpoints, resuming and human approval are built in.
- **Explainability:** the agent is an explicit graph, so its possible paths can be drawn, reviewed and tested, and each run can be traced step by step.
- **Observability:** Langfuse and LangSmith both have ready-made integrations that trace graph steps, LLM calls and tool calls. We use Langfuse because it is open source and free to self-host, so traces stay in our AWS account.
- **Ecosystem:** LangChain has integrations for both Bedrock and Gemini, so the prototype and production can share the same graph. It also provides the human-in-the-loop middleware we use for report deletion.
- **My experience:** extensive. I started building agent harnesses with LangChain in early 2024 and later moved to LangGraph. At my current company I built a whole multi-agent system with it, including complex state management, context handling, a delegation system and an evals platform.

**Claude Opus answers questions, Claude Fable grades them.**
- **Why Opus:** executives act on these numbers, so a wrong query costs more than a few cents. We expect Opus to write better SQL than Sonnet, and the test set (4.6) will confirm it or not. Sonnet would halve the LLM cost, saving about $1,200 a month, and is a config change away.
- **Prompt caching is required:** without it, the same report would cost about $1.15, over the $1 budget.
- **Why Fable as judge:** a model grading its own answers can miss its own mistakes. Fable costs twice as much per token as Opus, but it grades only 5% of answers, plus new trios.
- **Trade-off:** Fable on Bedrock requires data retention for up to 30 days, with possible human review. It sees only redacted questions, checked results and cleaned trios, but the client has to accept this. Otherwise, the judge is Opus with high reasoning, checked more often against human ratings.

**Alternatives considered**
- **Separate sub-agent for SQL generation:** keeps failed attempts out of the main context. But 4 tables fit in one prompt, "why" questions need earlier results, and it adds at least one LLM call per query. Worth adding inside the SQL tool if evals show SQL mistakes are the main problem, or with many more tables.
- **GCP-native** (Cloud Run, Vertex AI, BigQuery): fits if BigQuery were the real warehouse; AWS is the client's preference.
- **Aurora as the analytical DB:** simpler now, but ad-hoc LLM queries over hundreds of millions of rows need tuning and load an operational database. Redshift has no free dry-run cost estimate, so we use timeouts and usage limits.
- **OpenRouter / LiteLLM gateway:** OpenRouter is SaaS-only (third party in the data path); LiteLLM adds a component. Neither enforces a per-question budget.
- **Bedrock Knowledge Bases** for the Golden Bucket: built for chunked documents, while trios need custom metadata filters.
- **Celery or Lambda** for runs and jobs: SQS and LangGraph checkpoints already cover delivery, retries and resuming, and the ECS worker reuses the agent's code.
