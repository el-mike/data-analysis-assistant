"""The tables and columns the agent may use. PII columns are left out on purpose."""

DATASET = "bigquery-public-data.thelook_ecommerce"

TABLES = {
    "products": {
        "id": "INT64",
        "name": "STRING",
        "brand": "STRING",
        "category": "STRING",
        "department": "STRING",
        "cost": "FLOAT64",
        "retail_price": "FLOAT64",
    },
    "orders": {
        "order_id": "INT64",
        "user_id": "INT64",
        "status": "STRING",
        "created_at": "TIMESTAMP",
        "shipped_at": "TIMESTAMP",
        "delivered_at": "TIMESTAMP",
        "returned_at": "TIMESTAMP",
    },
    "order_items": {
        "id": "INT64",
        "order_id": "INT64",
        "user_id": "INT64",
        "product_id": "INT64",
        "status": "STRING",
        "sale_price": "FLOAT64",
        "created_at": "TIMESTAMP",
        "shipped_at": "TIMESTAMP",
        "delivered_at": "TIMESTAMP",
        "returned_at": "TIMESTAMP",
    },
    "users": {
        "id": "INT64",
        "age": "INT64",
        "gender": "STRING",
        "city": "STRING",
        "state": "STRING",
        "country": "STRING",
        "traffic_source": "STRING",
        "created_at": "TIMESTAMP",
    },
}

CUSTOMER_ATTRIBUTES = {"age", "gender", "city", "state", "country", "traffic_source"}

# Names of the columns that identify one customer, order or item.
ID_COLUMNS = {"id", "user_id", "order_id"}
