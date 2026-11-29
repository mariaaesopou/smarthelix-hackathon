"""Spark -> Postgres bulk writes shared by the ML jobs."""

from ..db import database_url


def write_jdbc(df, table: str) -> None:
    from smarthelix_ml.db import jdbc_options

    o = jdbc_options(database_url())
    # stringtype=unspecified: Spark sends uuid ids and JSON text as varchar, which Postgres refuses
    # for uuid and jsonb columns; unspecified lets Postgres cast them. rewriteBatchedInserts speeds
    # bulk inserts.
    url = o["url"] + "?stringtype=unspecified&rewriteBatchedInserts=true"
    df.write.jdbc(url, table, mode="append",
                  properties={"user": o["user"], "password": o["password"],
                              "driver": o["driver"], "batchsize": "5000"})
