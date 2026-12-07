from google.api_core.exceptions import BadRequest, GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from langchain.tools import BaseTool, tool

from assistant.config import get_settings
from assistant.data.sql_guard import SqlRejected, guard
from assistant.data.users import User
from assistant.data.warehouse import Warehouse
from assistant.log import log_event
from assistant.pii import PiiFilter


def create_sql_tool(user: User, warehouse: Warehouse, pii: PiiFilter) -> BaseTool:
    settings = get_settings()

    def execute(sql: str) -> tuple[str, str]:
        """Returns a status, and the rows or a message for the agent."""
        try:
            query = guard(sql, user, settings.min_customers)
            rows = warehouse.execute_query(query.sql)
        except SqlRejected as e:
            return "rejected", f"Fix the SQL: {e}"
        except BadRequest as e:
            return "failed", f"Fix the SQL: {e.message}"
        except TimeoutError:
            return "failed", "The query took too long. Simplify it."
        except (GoogleAPIError, GoogleAuthError, OSError) as e:
            log_event("warehouse_error", error=str(e))
            return "unavailable", "The data warehouse is unavailable. Don't retry."

        if rows.dropna(how="all").empty:
            # The same status for no customers and too few, so it can't reveal which one it is.
            if query.uses_attributes:
                return "too_few_customers", (
                    f"Fewer than {settings.min_customers} customers. Check the filter values once, "
                    "then use broader groups or say there are too few customers to show."
                )
            return "empty", "No matching data. Check the filters once, then tell the user."

        result = pii.mask(rows.to_csv(index=False, float_format="%.3f"))
        if len(rows) >= settings.query_max_rows:
            return "truncated", f"Only the first {len(rows)} rows. Aggregate further.\n{result}"
        return "ok", result

    @tool(response_format="content_and_artifact")
    def run_sql(sql: str) -> tuple[str, str]:
        """Run one BigQuery SELECT statement on the sales data and get the rows as CSV."""
        status, content = execute(sql)
        log_event("sql", status=status, sql=sql, result=content[:500])
        return f"status: {status}\n{content}", status

    return run_sql
