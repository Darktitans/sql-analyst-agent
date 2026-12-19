import os
import json
from decimal import Decimal
from datetime import date, datetime
from dotenv import load_dotenv
import psycopg
from psycopg.rows import dict_row

# Works both when clicking VS Code's Run button AND when FastAPI imports app.db_executor
try:
    from app.validator import validate_sql
except ImportError:
    from validator import validate_sql

load_dotenv()

def _make_json_safe(value):
    if isinstance(value, Decimal):
        return float(value)
    elif isinstance(value, (date, datetime)):
        return value.isoformat()
    return value

def _get_max_plan_rows(plan_node: dict) -> int:
    current = int(plan_node.get("Plan Rows", 0))
    for child in plan_node.get("Plans", []):
        child_max = _get_max_plan_rows(child)
        current = max(current, child_max)

    return current

def get_schema_context()->str:
    RO_URL = os.environ["SUPABASE_READONLY_DB_URL"]
    with psycopg.connect(RO_URL) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'public'
                ORDER BY table_name, ordinal_position
            """)
            cols = cur.fetchall()

    tables: dict[str, list[str]] = {}
    for c in cols:
        table = c["table_name"]
        col_str = f"{c['column_name']} ({c['data_type']})"
        if table not in tables:
            tables[table] = []
        tables[table].append(col_str)

    lines = [f"Table {table}: {', '.join(columns)}" for table, columns in tables.items()]
    return "\n".join(lines)
        
def execute_safe_query(query: str, max_rows: int = 100, max_scan_rows: int | None = None) -> dict:
    is_valid, reason = validate_sql(query)
    if not is_valid:
        return {"ok": False, "error": f"Validation blocked: {reason}", "rows": [], "row_count": 0, "estimated_rows": 0}

    if max_scan_rows is None:
        max_scan_rows = int(os.getenv("MAX_ESTIMATED_SCAN_ROWS", "10000"))
    timeout_ms = int(os.getenv("STATEMENT_TIMEOUT_MS", "5000"))

    try:
        with psycopg.connect(os.environ["SUPABASE_READONLY_DB_URL"]) as conn:
            with conn.cursor() as cur:
                cur.execute(f"SET LOCAL statement_timeout = {timeout_ms}")
                cur.execute(f"\nEXPLAIN (FORMAT JSON) {query}")
                root_plan = cur.fetchone()[0][0]["Plan"]
                estimated_rows = _get_max_plan_rows(root_plan)
                if estimated_rows > max_scan_rows:
                    return {"ok": False, "error": f"Query too expensive: estimated {estimated_rows} rows exceeds limit of {max_scan_rows}", "rows": [], "row_count": 0, "estimated_rows": estimated_rows}

            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(query)
                raw_rows = cur.fetchmany(max_rows)
                clean_rows = [
                    {col: _make_json_safe(val) for col, val in row.items()}
                    for row in raw_rows
                ]   
                return {"ok": True, "error": None, "rows": clean_rows, "row_count": len(clean_rows), "estimated_rows": estimated_rows}

    except psycopg.Error as e:
        return {"ok": False, "error": f"Database error: {e}", "rows": [], "row_count": 0, "estimated_rows": 0}

if __name__ == "__main__":
    print("=== 1. SCHEMA CONTEXT ===")
    print(get_schema_context())

    print("\n=== 2. VALID QUERY + JSON SERIALIZATION CHECK ===")
    res = execute_safe_query("SELECT order_id, order_date, total_amount FROM orders LIMIT 3")
    print("OK:", res["ok"], "| Rows:", res["row_count"], "| Est rows:", res["estimated_rows"])
    print("JSON check:", json.dumps(res["rows"]))

    print("\n=== 3. VALIDATOR BLOCK CHECK ===")
    bad_ast = execute_safe_query("DROP TABLE orders")
    print("Blocked properly:", not bad_ast["ok"], "| Reason:", bad_ast["error"])

    print("\n=== 4. POSTGRES RUNTIME ERROR CHECK (BAD COLUMN) ===")
    bad_col = execute_safe_query("SELECT nonexistent_col FROM orders")
    print("Caught properly:", not bad_col["ok"], "| Reason:", bad_col["error"])

    print("\n=== 5. EXPLAIN COST GUARDRAIL CHECK ===")
    expensive = execute_safe_query("SELECT * FROM customers JOIN orders USING (customer_id)", max_scan_rows=10)
    print("Cost blocked properly:", not expensive["ok"], "| Reason:", expensive["error"])