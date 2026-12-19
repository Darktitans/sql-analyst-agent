import os
from uuid import UUID
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import psycopg
from psycopg.rows import dict_row

from app.agent import run_agent
from app.db_executor import get_schema_context

load_dotenv()

app = FastAPI(title="SQL Analyst Agent API")

# Lets a browser dashboard (e.g., index.html) call this local API without CORS blocks.
# Local dev only — restrict allow_origins to your real domain before deploying.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    force_fallback: bool = False

@app.get("/health")
def health():
    return {"status": "ok", "service": "sql-analyst-agent"}

@app.get("/schema")
def schema():
    try:
        data = get_schema_context()
        return {"schema": data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load schema: {e}")

@app.post("/ask")
def ask(payload: AskRequest):
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question cannot be empty.")
    return run_agent(question, force_fallback=payload.force_fallback)

@app.get("/traces")
def traces(limit: int = Query(default=20, ge=1, le=100)):
    try:
        with psycopg.connect(os.environ["SUPABASE_ADMIN_DB_URL"]) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT trace_id, user_prompt, status, generated_sql, final_answer,
                           steps_taken, model_used, total_tokens, latency_ms, created_at
                    FROM agent_traces
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
                rows = cur.fetchall()
                return {"count": len(rows), "traces": rows}

    except psycopg.Error as e:
        raise HTTPException(status_code=500, detail=f"Database error: {e}")

@app.get("/traces/{trace_id}")
def get_single_log(trace_id: UUID):
    try:
        with psycopg.connect(os.environ["SUPABASE_ADMIN_DB_URL"]) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT * FROM agent_traces WHERE trace_id = %s",
                    (str(trace_id),),
                )
                rows = cur.fetchone()
                if rows is None:
                    raise HTTPException(status_code=404, detail="Trace not found")
                return rows
    except psycopg.Error as e:
        raise HTTPException(status_code=500, detail=f"Database error: {e}")