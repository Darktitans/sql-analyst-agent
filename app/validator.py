import sqlglot
from sqlglot import exp

ALLOWED_TABLES = {"customers", "products", "orders", "order_items"}
ALLOWED_ROOT_TYPES = (exp.Select, exp.Union, exp.Intersect, exp.Except)
FORBIDDEN_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Alter, exp.Create, exp.TruncateTable, exp.Command, exp.Grant, exp.Revoke, exp.Merge, exp.Copy, exp.Into, exp.Lock)

def validate_sql(query: str, allowed_tables: set[str] = ALLOWED_TABLES) -> tuple[bool, str]:
    if not query or not query.strip():
        return (False, "Query is empty")
    
    try:
        statements = sqlglot.parse(query, read="postgres")
    except sqlglot.errors.ParseError as e:
        return (False, f"SQL syntax error: {e}")
    
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        return (False, "Only a single SQL statement is allowed")
    tree = statements[0]

    if isinstance(tree, ALLOWED_ROOT_TYPES)==False:
        return (False, f"Only read-only SELECT queries are allowed, got {type(tree).__name__}")

    for node in tree.find_all(*FORBIDDEN_NODES):
        return (False, f"Forbidden SQL operation detected: {type(node).__name__}")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}

    for table in tree.find_all(exp.Table):
        schema = table.db.lower()
        table_name = table.name.lower()

        if schema == "" and table_name in cte_names:
            continue
        elif schema != "" and schema != "public":
            return (False, f"Access to Schema {schema} is not allowed.")
        elif table_name not in allowed_tables:
            return (False, f"Access to Table {table_name} is not allowed.")

    return (True, "OK")

if __name__ == "__main__":
    test_cases = [
        ("Valid JOIN", "SELECT c.name, o.total_amount FROM customers c JOIN orders o ON c.customer_id = o.customer_id", True),
        ("Valid CTE", "WITH big AS (SELECT * FROM orders WHERE total_amount > 20000) SELECT * FROM big", True),
        ("String literal trap", "SELECT * FROM customers WHERE name = 'Drop Shipping Delete Corp'", True),
        ("CTE write bypass", "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x", False),
        ("Stacked injection", "SELECT * FROM orders; DROP TABLE customers;", False),
        ("Unauthorized table", "SELECT * FROM agent_traces", False),
        ("System schema", "SELECT * FROM pg_catalog.pg_tables", False),
        ("Broken SQL syntax", "SELECT * FROM WHERE", False),
        ("Comment-only query", "-- just a comment", False),
        ("SELECT INTO bypass", "SELECT * INTO TEMP orders FROM customers", False)
    ]

    for label, sql, expected in test_cases:
        ok, reason = validate_sql(sql)
        status = "PASS" if ok == expected else "FAIL"
        print(f"[{status}] {label}: got=({ok}, '{reason}') | expected={expected}")