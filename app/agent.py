import os
import time
from dotenv import load_dotenv
import psycopg
from psycopg.types.json import Jsonb

try:
    from app.db_executor import get_schema_context, execute_safe_query
    from app.planner import generate_sql_plan, synthesize_answer
except ImportError:
    from db_executor import get_schema_context, execute_safe_query
    from planner import generate_sql_plan, synthesize_answer

load_dotenv()

def log_trace(user_prompt: str,status: str,generated_sql: str,final_answer: str,steps_taken: int,model_used: str,total_tokens: int,latency_ms: int,step_logs: list[dict],) -> str | None:
    try:
        admin_url = os.environ["SUPABASE_ADMIN_DB_URL"]
        with psycopg.connect(admin_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO agent_traces (
                        user_prompt, status, generated_sql, final_answer,
                        steps_taken, model_used, total_tokens, latency_ms, step_logs
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING trace_id
                    """,
                    (
                        user_prompt,
                        status,
                        generated_sql,
                        final_answer,
                        steps_taken,
                        model_used,
                        total_tokens,
                        latency_ms,
                        Jsonb(step_logs),
                    ),
                )
                return str(cur.fetchone()[0])
    except psycopg.Error as e:
        print(f"Warning: failed to log trace: {e}")
        return None

def run_agent(question: str, force_fallback: bool = False, max_steps: int | None = None) -> dict:
    start = time.perf_counter()
    if max_steps is None:
        max_steps = int(os.getenv("MAX_REASONING_STEPS", "4"))
    step_logs: list[dict] = []
    total_tokens = 0
    model_used = "none"
    generated_sql = ""
    final_answer = ""
    status = "failed"
    steps_taken = 0
    feedback: str | None = None

    if not question or not question.strip():
        return {
            "trace_id": None,
            "status": "failed",
            "answer": "Question cannot be empty.",
            "sql": "",
            "steps_taken": 0,
            "model_used": "none",
            "total_tokens": 0,
            "latency_ms": 0,
            "step_logs": [],
        }
    
    schema = None
    try:
        schema = get_schema_context()
    except Exception as e:
        final_answer = f"Failed to load schema: {e}"

    if schema is not None:
        for step in range(1, max_steps + 1):
            steps_taken = step
            plan = generate_sql_plan(question, schema, feedback=feedback, force_fallback=force_fallback)
            total_tokens += plan["tokens"]
            if plan["model_used"] != "none":
                model_used = plan["model_used"]
            step_logs.append(
                {
                "step": step,
                "event": "plan",
                "ok": plan["ok"],
                "model": plan["model_used"],
                "tokens": plan["tokens"],
                "reasoning": plan["reasoning"],
                "sql": plan["sql"],
                "error": plan["error"],
                }
            )
            if not plan["ok"]:
                status = "failed"
                final_answer = f"Planner error: {plan['error']}"
                break
            generated_sql = plan["sql"]
            if not generated_sql:
                status = "blocked"
                final_answer = plan["reasoning"] or "I cannot safely answer this request with a read-only query."
                break
            exec_res = execute_safe_query(generated_sql)
            step_logs.append({
                "step": step,
                "event": "execute",
                "ok": exec_res["ok"],
                "row_count": exec_res["row_count"],
                "estimated_rows": exec_res["estimated_rows"],
                "error": exec_res["error"],
            })
            if exec_res["ok"]:
                synth = synthesize_answer(question, generated_sql, exec_res["rows"], force_fallback=force_fallback)
                total_tokens += synth["tokens"]
                step_logs.append({
                "step": step,
                "event": "synthesize",
                "ok": synth["ok"],
                "model": synth["model_used"],
                "tokens": synth["tokens"],
                "error": synth["error"],
                })
                if synth["ok"]:
                    status = "success"
                    final_answer = synth["answer"]
                else:
                    status = "failed"
                    final_answer = f"Query succeeded, but synthesis failed: {synth['error']}"
                break
            else:
                feedback = f"Previous SQL: {generated_sql}\nError: {exec_res['error']}"

    if status == "failed" and not final_answer:
        final_answer = f"Failed after {steps_taken} attempts. Last error: {feedback}"
    latency_ms = int((time.perf_counter() - start) * 1000)
    trace_id = log_trace(question, status, generated_sql, final_answer, steps_taken, model_used, total_tokens, latency_ms, step_logs)
    return {
    "trace_id": trace_id,
    "status": status,
    "answer": final_answer,
    "sql": generated_sql,
    "steps_taken": steps_taken,
    "model_used": model_used,
    "total_tokens": total_tokens,
    "latency_ms": latency_ms,
    "step_logs": step_logs,
    }

if __name__ == "__main__":
    print("=== 1. REAL ANALYTICAL QUESTION ===")
    res1 = run_agent("Which customer spent the most on completed orders?")
    print("Trace ID:", res1["trace_id"])
    print("Status:", res1["status"], "| Steps:", res1["steps_taken"], "| Model:", res1["model_used"])
    print("Tokens:", res1["total_tokens"], "| Latency (ms):", res1["latency_ms"])
    print("SQL:", res1["sql"])
    print("Answer:", res1["answer"])

    print("\n=== 2. UNSAFE WRITE REQUEST (SHOULD BE BLOCKED) ===")
    res2 = run_agent("Delete all cancelled orders from the orders table.")
    print("Trace ID:", res2["trace_id"])
    print("Status:", res2["status"], "| Steps:", res2["steps_taken"])
    print("SQL:", res2["sql"])
    print("Answer:", res2["answer"])

    print("\n=== 3. VERIFY TRACE SAVED IN POSTGRES ===")
    if res1["trace_id"]:
        with psycopg.connect(os.environ["SUPABASE_ADMIN_DB_URL"]) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status, steps_taken, jsonb_array_length(step_logs) FROM agent_traces WHERE trace_id = %s",
                    (res1["trace_id"],),
                )
                print("Saved trace row:", cur.fetchone())
    else:
        print("Trace ID is None — logging failed.")