from __future__ import annotations

from datetime import date

import psycopg
from psycopg.rows import dict_row

from .config import Settings
from .models import Delivery, Student

_DELIVERY_COLUMNS = (
    "id, student_id, template_key, scheduled_for, status, attempts"
)


def _to_student(row: dict) -> Student:
    return Student(id=row["id"], nome=row["nome"], email=row["email"])


def _to_delivery(row: dict) -> Delivery:
    return Delivery(
        id=row["id"],
        student_id=row["student_id"],
        template_key=row["template_key"],
        scheduled_for=row["scheduled_for"],
        status=row["status"],
        attempts=row["attempts"],
    )


class PostgresRepository:
    def __init__(self, connection: psycopg.AsyncConnection) -> None:
        self._conn = connection

    async def close(self) -> None:
        await self._conn.close()

    async def list_students(self) -> list[Student]:
        cursor = await self._conn.execute(
            "SELECT id, nome, email FROM public.students ORDER BY id"
        )
        rows = await cursor.fetchall()
        return [_to_student(row) for row in rows]

    async def get_student(self, student_id: int) -> Student | None:
        cursor = await self._conn.execute(
            "SELECT id, nome, email FROM public.students WHERE id = %s",
            (student_id,),
        )
        row = await cursor.fetchone()
        return _to_student(row) if row else None

    async def list_optouts(self) -> set[int]:
        cursor = await self._conn.execute(
            "SELECT student_id FROM automation.email_optouts"
        )
        rows = await cursor.fetchall()
        return {row["student_id"] for row in rows}

    async def get_welcome(self, student_id: int) -> Delivery | None:
        cursor = await self._conn.execute(
            f"""
            SELECT {_DELIVERY_COLUMNS}
            FROM automation.email_deliveries
            WHERE student_id = %s AND template_key = 'welcome'
            ORDER BY id DESC
            LIMIT 1
            """,
            (student_id,),
        )
        row = await cursor.fetchone()
        return _to_delivery(row) if row else None

    async def get_delivery(
        self, student_id: int, template_key: str, scheduled_for: date
    ) -> Delivery | None:
        cursor = await self._conn.execute(
            f"""
            SELECT {_DELIVERY_COLUMNS}
            FROM automation.email_deliveries
            WHERE student_id = %s AND template_key = %s AND scheduled_for = %s
            """,
            (student_id, template_key, scheduled_for),
        )
        row = await cursor.fetchone()
        return _to_delivery(row) if row else None

    async def insert_delivery(
        self, student_id: int, template_key: str, scheduled_for: date
    ) -> Delivery | None:
        cursor = await self._conn.execute(
            f"""
            INSERT INTO automation.email_deliveries (student_id, template_key, scheduled_for)
            VALUES (%s, %s, %s)
            ON CONFLICT (student_id, template_key, scheduled_for) DO NOTHING
            RETURNING {_DELIVERY_COLUMNS}
            """,
            (student_id, template_key, scheduled_for),
        )
        row = await cursor.fetchone()
        return _to_delivery(row) if row else None

    async def mark_sent(self, delivery_id: int, provider_message_id: str) -> None:
        await self._conn.execute(
            """
            UPDATE automation.email_deliveries
            SET status = 'sent',
                provider_message_id = %s,
                sent_at = now(),
                last_error = NULL
            WHERE id = %s
            """,
            (provider_message_id, delivery_id),
        )

    async def mark_failed(self, delivery_id: int, error: str) -> None:
        await self._conn.execute(
            """
            UPDATE automation.email_deliveries
            SET status = 'failed',
                attempts = attempts + 1,
                last_error = %s
            WHERE id = %s
            """,
            (error[:2000], delivery_id),
        )

    async def mark_skipped(self, delivery_id: int, reason: str) -> None:
        await self._conn.execute(
            """
            UPDATE automation.email_deliveries
            SET status = 'skipped',
                last_error = %s
            WHERE id = %s
            """,
            (reason[:2000], delivery_id),
        )


async def open_repository(settings: Settings) -> PostgresRepository:
    connection = await psycopg.AsyncConnection.connect(
        settings.database_url,
        autocommit=True,
        connect_timeout=15,
        row_factory=dict_row,
    )
    return PostgresRepository(connection)
