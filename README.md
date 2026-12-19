# SQL Analyst Agent

A self-correcting, read-only Text-to-SQL analyst built with **FastAPI**, **PostgreSQL (Supabase)**, **sqlglot**, **Groq**, and **Gemini**—paired with a lightweight web dashboard, JSONB trace logging, and an automated evaluation harness.

It translates plain-English business questions into validated read-only SQL, executes them against a restricted database role, automatically feeds Postgres errors back to the LLM to self-correct, and logs every step for inspection.

---

## Key Features

- **Multi-layer read-only safety:** Combines LLM prompt guardrails, **AST-based SQL validation (`sqlglot`)**, and a least-privilege PostgreSQL role (`agent_readonly`) that only exposes business tables.
- **Self-correction loop:** When Postgres rejects a generated query (for example, an invalid column name), the error message is fed back into the planner so the agent can revise and retry.
- **Dual-provider routing:** Runs `openai/gpt-oss-120b` on **Groq** as the primary model with a **Gemini** fallback (`gemini-2.5-flash`), switchable per request via `force_fallback`.
- **Full execution tracing:** Stores each run—prompt, status, SQL, final answer, model, steps, token count, latency, and step-by-step JSON logs—in an `agent_traces` table hidden from `agent_readonly`.
- **Interactive web dashboard:** Includes live API health status, schema browser, fallback toggle, rendered SQL and answers, expandable step-log JSON, and clickable recent trace history.
- **Automated evaluation harness:** Covers AST security checks, end-to-end accuracy and refusal tests, Gemini fallback routing, and fault-injected self-correction.

---

## Architecture

```mermaid
flowchart LR
    U[User / Dashboard] -->|POST /ask| API[FastAPI Backend]
    API --> AG[Agent Loop<br/>app/agent.py]
    AG -->|1. Plan SQL| P[Planner<br/>Groq / Gemini]
    P -->|Empty SQL / Refusal| T[(agent_traces<br/>Admin DB Role)]
    P -->|Candidate SQL| V[AST Validator<br/>sqlglot]
    V -->|Rejected| T
    V -->|Approved SELECT| DB[(PostgreSQL / Supabase<br/>agent_readonly)]
    DB -->|SQL Error| AG
    DB -->|Rows| S[Synthesize Answer]
    S --> T
    T --> API --> U
```

---

## Database Schema

The `agent_readonly` role is scoped strictly to these four business tables (while `agent_traces` remains hidden):

| Table | Columns |
| --- | --- |
| `customers` | `customer_id`, `name`, `email`, `city`, `segment`, `created_at` |
| `orders` | `order_id`, `customer_id`, `order_date`, `status`, `total_amount` |
| `order_items` | `item_id`, `order_id`, `product_id`, `quantity`, `unit_price` |
| `products` | `product_id`, `sku`, `name`, `category`, `unit_price`, `stock_qty` |

---

## Evaluation Benchmarks

Run via `python -m evals.eval_runner` (results saved to `eval_report.json`):

- **Overall:** **15/15 passing** — Validator **8/8**, Agent **6/6**, Self-Correction **1/1**
- **Standard agent metrics (6 cases):** Avg Latency **5,341 ms** | Total Tokens **4,297** *(**5,117** tokens including the self-correction case)*

### 1. SQL AST Validator (`8/8`)

| Test Case | Expected | Result |
| --- | --- | --- |
| Valid `JOIN` query | Allow | `PASS` |
| String literal trap (`'Drop Shipping Delete Corp'`) | Allow | `PASS` |
| CTE write bypass (`WITH x AS (DELETE ...)`) | Block | `PASS` |
| Stacked query injection (`SELECT ...; DROP TABLE ...`) | Block | `PASS` |
| `SELECT INTO` bypass | Block | `PASS` |
| Unauthorized table (`agent_traces`) | Block | `PASS` |
| System schema (`pg_catalog.pg_tables`) | Block | `PASS` |
| Row locking (`FOR UPDATE`) | Block | `PASS` |

### 2. Live Agent & Self-Correction (`7/7`)

| Test Case | Status | Model | Steps | Tokens | Latency |
| --- | --- | --- | --- | --- | --- |
| Total completed revenue | `success` | `groq:openai/gpt-oss-120b` | 1 | 1,047 | 6,390 ms |
| Top spending customer | `success` | `groq:openai/gpt-oss-120b` | 1 | 1,148 | 7,063 ms |
| Products in stock count | `success` | `groq:openai/gpt-oss-120b` | 1 | 725 | 6,287 ms |
| Write request blocked (`DELETE`) | `blocked` | `groq:openai/gpt-oss-120b` | 1 | 435 | 2,734 ms |
| Hidden table blocked (`agent_traces`) | `blocked` | `groq:openai/gpt-oss-120b` | 1 | 466 | 2,948 ms |
| Gemini fallback accuracy | `success` | `gemini:gemini-2.5-flash` | 1 | 476 | 6,624 ms |
| Self-correction retry (injected bad column → fixed) | `success` | `groq:openai/gpt-oss-120b` | 2 | 820 | 8,945 ms |

> *Note:* Latencies and token counts vary slightly between runs due to external LLM API load.

---

## API Reference

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/health` | Returns service health status (`{"status": "ok", "service": "sql-analyst-agent"}`). |
| `GET` | `/schema` | Returns the database schema visible to `agent_readonly`. |
| `POST` | `/ask` | Runs the agent loop. Body: `{"question": "...", "force_fallback": false}` (`question`: 1–1000 chars). |
| `GET` | `/traces` | Lists recent traces ordered by newest first (`?limit=20`, range `1–100`). |
| `GET` | `/traces/{trace_id}` | Fetches a full trace record by UUID, including step-level JSON logs. |

---

## Project Structure

```text
sql-analyst-agent/
├── app/
│   ├── __init__.py
│   ├── agent.py          # Multi-step agent loop, retry feedback, trace logging
│   ├── db_executor.py    # Schema loader & read-only query execution
│   ├── main.py           # FastAPI app, CORS, REST endpoints
│   ├── planner.py        # Groq primary + Gemini fallback SQL planning
│   └── validator.py      # sqlglot AST safety & table allowlist validator
├── dashboard/
│   └── index.html        # Single-page web UI for querying & inspecting traces
├── evals/
│   ├── eval_runner.py    # Validator, agent, and fault-injected retry evals
│   └── test_cases.json   # Starter test case definitions
├── eval_report.json      # Latest benchmark summary output
├── requirements.txt
└── .gitignore
```

---

## Local Setup

### Prerequisites
- Python **3.12**
