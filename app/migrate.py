from __future__ import annotations

import asyncio
import logging
import sys

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from .config import Settings

logger = logging.getLogger(__name__)

SCHEMA_DDL = sql.SQL("CREATE SCHEMA IF NOT EXISTS automation AUTHORIZATION {}")

DELIVERIES_DDL = """
CREATE TABLE IF NOT EXISTS automation.email_deliveries (
  id BIGSERIAL PRIMARY KEY,
  student_id BIGINT NOT NULL REFERENCES public.students(id) ON DELETE CASCADE,
  template_key TEXT NOT NULL,
  scheduled_for DATE NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  provider_message_id TEXT,
  last_error TEXT,
  sent_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT email_deliveries_unique_key
    UNIQUE (student_id, template_key, scheduled_for),
  CONSTRAINT email_deliveries_template_key_check
    CHECK (template_key IN ('welcome', 'day_1', 'day_2')),
  CONSTRAINT email_deliveries_status_check
    CHECK (status IN ('pending', 'sending', 'sent', 'failed', 'skipped')),
  CONSTRAINT email_deliveries_attempts_check
    CHECK (attempts >= 0)
)
"""

DELIVERIES_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS ix_email_deliveries_status
  ON automation.email_deliveries (status, scheduled_for)
"""

OPTOUTS_DDL = """
CREATE TABLE IF NOT EXISTS automation.email_optouts (
  student_id BIGINT PRIMARY KEY REFERENCES public.students(id) ON DELETE CASCADE,
  reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


async def migrate(settings: Settings) -> None:
    connection = await psycopg.AsyncConnection.connect(
        settings.direct_database_url,
        autocommit=True,
        connect_timeout=15,
        row_factory=dict_row,
    )
    try:
        try:
            await connection.execute(
                SCHEMA_DDL.format(sql.Identifier(settings.schema_owner))
            )
        except psycopg.errors.InsufficientPrivilege:
            logger.error(
                "Sem privilegio para criar o schema automation. "
                "Rode como dono do database: "
                "CREATE SCHEMA IF NOT EXISTS automation AUTHORIZATION %s;",
                settings.schema_owner,
            )
            raise SystemExit(2) from None

        await connection.execute(DELIVERIES_DDL)
        await connection.execute(DELIVERIES_INDEX_DDL)
        await connection.execute(OPTOUTS_DDL)
        logger.info("migrate_ok schema=automation")
    finally:
        await connection.close()


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    settings = Settings.from_env()
    try:
        asyncio.run(migrate(settings))
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
