"""Checks and rewrites the agent's SQL before it runs. See section 4.2 of the system design."""

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from assistant.data.schema import CUSTOMER_ATTRIBUTES, DATASET, ID_COLUMNS, TABLES
from assistant.data.users import User

ALLOWED_FUNCTIONS = (
    # aggregates
    exp.ApproxDistinct, exp.Avg, exp.Count, exp.CountIf, exp.Max, exp.Min, exp.Stddev, exp.Sum,
    # window functions
    exp.DenseRank, exp.Lag, exp.Lead, exp.Ntile, exp.Rank, exp.RowNumber,
    # conditions
    exp.And, exp.Case, exp.Coalesce, exp.Exists, exp.If, exp.Nullif, exp.Or,
    # numbers and text
    exp.Abs, exp.Cast, exp.Concat, exp.Greatest, exp.Least, exp.Lower, exp.Round,
    exp.SafeDivide, exp.TryCast, exp.Upper,
    # dates
    exp.CurrentDate, exp.CurrentTimestamp, exp.Date, exp.DateAdd, exp.DateDiff,
    exp.DateFromParts, exp.DateSub, exp.DateTrunc, exp.Extract, exp.LastDay, exp.StrToDate,
    exp.TimeToStr, exp.Timestamp, exp.TimestampAdd, exp.TimestampDiff, exp.TimestampSub,
    exp.TimestampTrunc, exp.TsOrDsToDate, exp.TsOrDsToTimestamp,
)  # fmt: skip


class SqlRejected(Exception):
    """The message is sent to the agent, so it can fix the query."""


@dataclass
class GuardedQuery:
    sql: str
    uses_attributes: bool


def guard(sql: str, user: User, min_customers: int) -> GuardedQuery:
    query = _parse(sql)
    uses_attributes = bool(_attributes(query))
    if uses_attributes:
        _check_ids(query)
        _require_groups(query, min_customers)
    _restrict_tables(query, user)
    return GuardedQuery(query.sql("bigquery"), uses_attributes)


def _parse(sql: str) -> exp.Query:
    try:
        statements = sqlglot.parse(sql, dialect="bigquery")
        if len(statements) != 1 or not isinstance(statements[0], exp.Query):
            raise SqlRejected("Write exactly one SELECT statement.")
        query = statements[0]
        _check_tables(query)
        _check_functions(query)
        # Resolves every column and expands *, so columns missing from TABLES are errors.
        query = qualify(query, schema=TABLES, dialect="bigquery")
    except SqlglotError as e:
        message = str(e).splitlines()[0]
        raise SqlRejected(f"Invalid SQL, or a column that isn't available: {message}") from e
    if query.find(exp.Parameter, exp.Pivot, exp.TableColumn):
        raise SqlRejected("Parameters, PIVOT and selecting a whole row are not allowed.")
    return query


def _check_tables(query: exp.Query) -> None:
    ctes = {cte.alias.lower() for cte in query.find_all(exp.CTE)}
    if ctes & TABLES.keys():
        raise SqlRejected("A WITH query can't have the name of a table.")
    for table in query.find_all(exp.Table):
        if table.db and f"{table.catalog}.{table.db}" != DATASET:
            raise SqlRejected(f"Only tables in {DATASET} are available.")
        if table.name not in TABLES and (table.db or table.name.lower() not in ctes):
            raise SqlRejected(f"Unknown table {table.name}. Available: {', '.join(TABLES)}.")
        table.set("db", None)
        table.set("catalog", None)


def _check_functions(query: exp.Query) -> None:
    for function in query.find_all(exp.Func):
        if not isinstance(function, ALLOWED_FUNCTIONS):
            raise SqlRejected(f"Function not allowed: {function.sql('bigquery')}")


def _restrict_tables(query: exp.Query, user: User) -> None:
    """Replaces each table with a subquery that has only the allowed columns and rows."""
    for table in list(query.find_all(exp.Table)):
        if table.name not in TABLES:
            continue
        rows = exp.select(*TABLES[table.name]).from_(_full_name(table.name))
        if user.role != "ceo":
            rows = rows.where(_brand_filter(table.name, user.brands))
        table.replace(rows.subquery(table.alias_or_name))


def _brand_filter(table: str, brands: list[str]) -> exp.Expression:
    in_brands = exp.column("brand").isin(*brands)
    if table == "products":
        return in_brands
    products = exp.select("id").from_(_full_name("products")).where(in_brands)
    in_products = exp.column("product_id").isin(query=products)
    if table == "order_items":
        return in_products
    key, item_key = ("id", "user_id") if table == "users" else ("order_id", "order_id")
    items = exp.select(item_key).from_(_full_name("order_items")).where(in_products)
    return exp.column(key).isin(query=items)


def _full_name(table: str) -> exp.Table:
    return exp.to_table(f"`{DATASET}.{table}`", dialect="bigquery")


def _attributes(node: exp.Expression) -> list[exp.Column]:
    return [c for c in node.find_all(exp.Column) if c.name in CUSTOMER_ATTRIBUTES]


def _check_ids(query: exp.Query) -> None:
    """Next to customer attributes, IDs can't be in the result or single out a customer."""
    for column in query.find_all(exp.Column):
        if column.name not in ID_COLUMNS:
            continue
        if not _is_plain_id_use(column):
            raise SqlRejected(
                f"With customer attributes, {column.name} can only be joined on, grouped by or "
                "counted, and can't be renamed."
            )
        selected = isinstance(column.parent, (exp.Select, exp.Alias))
        if selected and not column.find_ancestor(exp.CTE, exp.From, exp.Join, exp.In):
            raise SqlRejected("The result can't have both customer attributes and IDs.")


def _is_plain_id_use(column: exp.Column) -> bool:
    parent = column.parent
    match parent:
        case exp.Select() | exp.Group() | exp.Count():
            return True
        case exp.Alias():
            return parent.alias in ID_COLUMNS
        case exp.Distinct():
            return isinstance(parent.parent, exp.Count)
        case exp.EQ():
            return isinstance(parent.left, exp.Column) and isinstance(parent.right, exp.Column)
        case exp.In():
            return parent.args.get("query") is not None
        case exp.Is():
            return isinstance(parent.expression, exp.Null)
    return False


def _require_groups(query: exp.Query, min_customers: int) -> None:
    """Every SELECT that reads customer attributes must return groups of enough customers."""
    for scope in traverse_scope(query):
        select = scope.expression
        customer_tables = [
            alias
            for alias, source in scope.sources.items()
            if isinstance(source, exp.Table) and source.name == "users"
        ]
        if not any(column.table in customer_tables for column in _attributes(select)):
            continue

        aggregates = [a for a in select.find_all(exp.AggFunc) if a.parent_select is select]
        if select.args.get("distinct") and not aggregates and not select.args.get("group"):
            select.set("distinct", None)
            select.group_by(*(column.unalias().copy() for column in select.selects), copy=False)
        if not aggregates and not select.args.get("group"):
            raise SqlRejected(
                "A SELECT that uses customer attributes must aggregate. Join users in the "
                "SELECT that does the grouping, not in a subquery."
            )
        for aggregate in aggregates:
            for column in _attributes(aggregate):
                if not isinstance(column.parent, (exp.AggFunc, exp.Distinct)):
                    raise SqlRejected(f"Filter or group by {column.name}, outside the aggregate.")
        for alias in customer_tables:
            select.having(f"COUNT(DISTINCT {alias}.id) >= {min_customers}", copy=False)
