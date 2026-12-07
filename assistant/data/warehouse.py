import pandas as pd
from google.cloud.bigquery import QueryJobConfig
from google.cloud.bigquery.retry import DEFAULT_RETRY

from assistant.config import get_settings
from bq_client import BigQueryRunner


class Warehouse(BigQueryRunner):
    """The provided BigQuery client, with limits on cost, time and result size."""

    def __init__(self) -> None:
        self.settings = get_settings()
        super().__init__(self.settings.gcp_project_id)

    def execute_query(self, sql_query: str) -> pd.DataFrame:
        return self._run(sql_query, max_rows=self.settings.query_max_rows)

    def catalog(self) -> list[str]:
        """Brands, categories and traffic sources."""
        return self._names("""
            SELECT term FROM products, UNNEST([brand, category]) AS term
            UNION DISTINCT
            SELECT traffic_source FROM users
        """)

    def places(self) -> list[str]:
        return self._names("""
            SELECT DISTINCT place FROM users, UNNEST([city, state, country]) AS place
        """)

    def _names(self, sql: str) -> list[str]:
        names = self._run(sql).iloc[:, 0].dropna().str.strip()
        return names[names != ""].tolist()

    def _run(self, sql: str, max_rows: int | None = None) -> pd.DataFrame:
        timeout = self.settings.query_timeout_seconds
        rows = self.client.query_and_wait(
            sql,
            job_config=QueryJobConfig(
                default_dataset=self.dataset_id,
                maximum_bytes_billed=self.settings.query_max_bytes,
            ),
            location="US",  # where the public dataset is
            max_results=max_rows,
            api_timeout=timeout,
            wait_timeout=timeout,
            retry=DEFAULT_RETRY.with_timeout(timeout),
        )
        return rows.to_dataframe(create_bqstorage_client=False)
