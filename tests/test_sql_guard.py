import pytest

from assistant.data.sql_guard import SqlRejected, guard
from assistant.data.users import User

CEO = User(id="ceo", role="ceo")
ANNA = User(id="anna", role="manager", brands=["Diesel", "Levi's"])


def guarded(sql: str, user: User = CEO) -> str:
    return guard(sql, user, min_customers=5).sql


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "SELECT 1; SELECT 2",
        "SELECT * FROM events",
        "SELECT * FROM `other-project.data.users`",
        "SELECT * FROM `bigquery-public-data.thelook_ecommerce.INFORMATION_SCHEMA.TABLES`",
        "SELECT SESSION_USER()",
        "SELECT TO_JSON_STRING(u) FROM users u",
        "SELECT u FROM users u",
        "SELECT @@project_id",
        "WITH users AS (SELECT 1 AS id) SELECT id FROM users",
        "this is not SQL",
    ],
)
def test_rejects_unsafe_shapes(sql):
    with pytest.raises(SqlRejected):
        guarded(sql)


@pytest.mark.parametrize(
    "column",
    ["first_name", "last_name", "email", "street_address", "postal_code", "latitude", "user_geom"],
)
def test_rejects_pii_columns(column):
    with pytest.raises(SqlRejected):
        guarded(f"SELECT {column} FROM users")
    with pytest.raises(SqlRejected):
        guarded(f"SELECT COUNT(*) FROM users u WHERE u.{column} IS NOT NULL")


@pytest.mark.parametrize("table", ["products", "orders", "order_items", "users"])
def test_managers_see_only_their_brands(table):
    sql = f"SELECT COUNT(*) FROM {table}"
    assert r"brand IN ('Diesel', 'Levi\'s')" in guarded(sql, ANNA)
    assert "brand IN" not in guarded(sql, CEO)


def test_brands_apply_to_every_table_in_the_query():
    sql = """
        WITH sales AS (SELECT product_id, SUM(sale_price) AS revenue FROM order_items GROUP BY 1)
        SELECT name, revenue FROM sales JOIN products ON id = product_id
        WHERE id IN (SELECT product_id FROM order_items)
    """
    assert guarded(sql, ANNA).count("brand IN") == 3


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT user_id, SUM(sale_price) FROM order_items GROUP BY 1 ORDER BY 2 DESC LIMIT 10",
        "SELECT MAX(sale_price) FROM order_items WHERE user_id = 123",
        "SELECT SUM(IF(status = 'Returned', sale_price, 0)) FROM order_items",
    ],
)
def test_customer_ids_are_fine_without_attributes(sql):
    assert "HAVING" not in guarded(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT state, COUNT(*) FROM users GROUP BY state",
        "SELECT DISTINCT state FROM users",
        "SELECT MIN(age), MAX(age) FROM users",
        "SELECT state, COUNT(*) FROM users GROUP BY 1 HAVING COUNT(*) > 9 OR COUNT(*) < 3",
        """SELECT u.state, SUM(IF(i.status = 'Returned', i.sale_price, 0)) AS returned
           FROM order_items i JOIN users u ON u.id = i.user_id GROUP BY u.state""",
        """SELECT MAX(i.sale_price) FROM order_items i JOIN users u ON u.id = i.user_id
           WHERE u.state = 'Texas'""",
        """WITH top AS (SELECT user_id, SUM(sale_price) AS spend FROM order_items
                        GROUP BY user_id ORDER BY spend DESC LIMIT 100)
           SELECT AVG(u.age) FROM top JOIN users u ON u.id = top.user_id""",
        """WITH by_state AS (SELECT u.state, COUNT(DISTINCT u.id) AS customers FROM users u
                             GROUP BY u.state)
           SELECT state, customers, RANK() OVER (ORDER BY customers DESC) FROM by_state""",
    ],
)
def test_attributes_need_five_customers(sql):
    assert guarded(sql).count(".id) >= 5") == 1


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM users",
        "SELECT id, state FROM users",
        "SELECT age FROM users WHERE id = 123",
        "SELECT MAX(id) FROM users WHERE state = 'Texas'",
        "SELECT state, COUNTIF(id = 123) FROM users GROUP BY state",
        "SELECT SUM(age * IF(id = 123, 1, 0)) FROM users",
        "SELECT AVG(IF(created_at > '2024-01-01', age, NULL)) FROM users",
        "SELECT state FROM users GROUP BY state HAVING COUNTIF(id = 123) > 0",
        """SELECT i.user_id, SUM(i.sale_price) FROM order_items i JOIN users u ON u.id = i.user_id
           WHERE u.state = 'Texas' GROUP BY i.user_id""",
        """WITH t AS (SELECT user_id AS x FROM orders)
           SELECT u.state, MAX(t.x) FROM t JOIN users u ON u.id = t.x GROUP BY u.state""",
        """SELECT COUNT(*) FROM orders
           WHERE EXISTS (SELECT 1 FROM users WHERE id = 123 AND state = 'Texas')""",
    ],
)
def test_rejects_attributes_of_one_customer(sql):
    with pytest.raises(SqlRejected):
        guarded(sql)
