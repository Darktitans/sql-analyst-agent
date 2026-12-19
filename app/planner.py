import os
import json
from dotenv import load_dotenv
from groq import Groq
from google import genai
from google.genai import types

load_dotenv()

GROQ_MODEL = "openai/gpt-oss-120b"
GEMINI_MODEL = "gemini-2.5-flash"

def _call_llm_json(system_prompt: str, user_prompt: str, force_fallback: bool = False) -> dict:
    groq_error = None
    if not force_fallback:
        try:
            groq_client = Groq(api_key=os.environ["GROQ_API_KEY"])
            groq_resp = groq_client.chat.completions.create(
                model=GROQ_MODEL,
                temperature=0,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
            data = json.loads(groq_resp.choices[0].message.content)
            if not isinstance(data, dict):
                raise ValueError("LLM did not return a JSON object")

            tokens = groq_resp.usage.total_tokens if groq_resp.usage else 0

            return {"ok": True, "data": data, "model_used": f"groq:{GROQ_MODEL}", "tokens": tokens, "error": None}
        except Exception as e:
            groq_error = str(e)

    else:
        groq_error = "Forced fallback for testing"

    try:
        gemini_client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        gemini_resp = gemini_client.models.generate_content(
            model=GEMINI_MODEL, 
            contents=user_prompt,
            config=types.GenerateContentConfig(system_instruction=system_prompt,temperature=0,response_mime_type="application/json")                                                   
        )
        data = json.loads(gemini_resp.text)
        if not isinstance(data, dict): raise ValueError("LLM did not return a JSON object")
        tokens = gemini_resp.usage_metadata.total_token_count if gemini_resp.usage_metadata else 0
        return {"ok": True, "data": data, "model_used": f"gemini:{GEMINI_MODEL}", "tokens": tokens, "error": None}

    except Exception as e:
        return {"ok": False, "data": {}, "model_used": "none", "tokens": 0, "error": f"Groq failed ({groq_error}) | Gemini failed ({e})"}

def generate_sql_plan(question: str, schema_context: str, feedback: str | None = None, force_fallback: bool = False) -> dict:
    system_prompt = (
        "You are a PostgreSQL data analyst agent.\n"
        "Given a database schema and a user question, generate ONE safe, read-only SELECT query.\n"
        "Rules:\n"
        "- Only use tables and columns listed in the schema below.\n"
        "- Never write INSERT, UPDATE, DELETE, DROP, ALTER, or DDL statements.\n"
        "- Return ONLY valid JSON with exactly two keys: 'reasoning' (short string) and 'sql' (string).\n"
        "- If the question cannot be answered safely with a SELECT query, set 'sql' to an empty string and write a clear, direct, user-facing explanation in 'reasoning' (do not mention empty SQL strings or JSON).\n\n"
        f"Database Schema:\n{schema_context}"
    )
    user_prompt = f"User question: {question}"
    if feedback:
        user_prompt += f"\n\nYour previous SQL failed with this error:\n{feedback}\nFix the SQL and try again."
    result = _call_llm_json(system_prompt, user_prompt, force_fallback=force_fallback)
    if not result["ok"]:
        return {"ok": False, "reasoning": "", "sql": "", "model_used": result["model_used"], "tokens": result["tokens"], "error": result["error"]}
    reasoning = str(result["data"].get("reasoning", "")).strip()

    sql = str(result["data"].get("sql", "")).strip()

    return {"ok": True, "reasoning": reasoning, "sql": sql, "model_used": result["model_used"], "tokens": result["tokens"], "error": None}

def synthesize_answer(question: str, sql: str, rows: list[dict], force_fallback: bool = False) -> dict:
    system_prompt = (
    "You are a concise business data analyst.\n"
    "Answer the user's question accurately using ONLY the SQL query results provided.\n"
    "Format currency values in Indian Rupees (₹) where appropriate and do not invent numbers.\n"
    "Return ONLY valid JSON with one key: 'answer' (string)."
    )
    user_prompt = (
    f"User question: {question}\n"
    f"SQL executed: {sql}\n"
    f"Results JSON: {json.dumps(rows)}"
    )
    result = _call_llm_json(system_prompt, user_prompt, force_fallback=force_fallback)
    if not result["ok"]:
        return {"ok": False, "answer": "", "model_used": result["model_used"], "tokens": result["tokens"], "error": result["error"]}
    return {"ok": True, "answer": str(result["data"].get("answer", "")).strip(), "model_used": result["model_used"], "tokens": result["tokens"], "error": None}

if __name__ == "__main__":
    try:
        from app.db_executor import get_schema_context
    except ImportError:
        from db_executor import get_schema_context

    schema = get_schema_context()

    print("=== 1. NORMAL SQL PLAN (GROQ PRIMARY) ===")
    plan1 = generate_sql_plan("What is the total revenue from completed orders?", schema)
    print("OK:", plan1["ok"], "| Model:", plan1["model_used"], "| Tokens:", plan1["tokens"])
    print("Reasoning:", plan1["reasoning"])
    print("SQL:", plan1["sql"])

    print("\n=== 2. SELF-CORRECTION TEST (WITH FEEDBACK) ===")
    plan2 = generate_sql_plan(
        "Show total amount of all orders.",
        schema,
        feedback='Previous SQL: SELECT SUM(revenue) FROM orders -> Database error: column "revenue" does not exist',
    )
    print("OK:", plan2["ok"], "| Model:", plan2["model_used"], "| Tokens:", plan2["tokens"])
    print("Corrected SQL:", plan2["sql"])

    print("\n=== 3. GEMINI FALLBACK TEST ===")
    plan3 = generate_sql_plan("How many products are in Hardware category?", schema, force_fallback=True)
    print("OK:", plan3["ok"], "| Model:", plan3["model_used"], "| Tokens:", plan3["tokens"])
    print("SQL:", plan3["sql"])

    print("\n=== 4. ANSWER SYNTHESIS TEST ===")
    sample_rows = [{"total_revenue": 159500.0}]
    ans = synthesize_answer("What is the total revenue from completed orders?", plan1["sql"], sample_rows)
    print("OK:", ans["ok"], "| Model:", ans["model_used"], "| Tokens:", ans["tokens"])
    print("Answer:", ans["answer"])