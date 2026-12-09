"""Shared database helper. Reads DATABASE_URL from .env; falls back to the
local docker-compose database (the credentials are the public ones in
.env.example)."""
import os
import warnings

import pandas as pd
import psycopg2
from dotenv import load_dotenv

load_dotenv()
warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy")

DEFAULT_DSN = "postgresql://flowbench:flowbench@localhost:5433/flowbench"


def get_conn():
    return psycopg2.connect(os.environ.get("DATABASE_URL", DEFAULT_DSN))


def read_sql(sql, params=None):
    conn = get_conn()
    try:
        return pd.read_sql_query(sql, conn, params=params)
    finally:
        conn.close()
