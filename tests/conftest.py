from __future__ import annotations

from datetime import date

from app.config import Settings
from app.models import Delivery, Student


def make_settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "database_url": "postgresql://user:pass@localhost/db",
        "direct_database_url": "postgresql://user:pass@localhost/db",
        "schema_owner": "email_worker",
        "email_api_key": "re_test",
        "email_from": "Formacao Python <onboarding@resend.dev>",
        "email_reply_to": None,
        "email_api_base_url": "https://api.resend.test",
        "allowed_recipients": (),
        "test_email": None,
        "dry_run": False,
        "time_zone": "America/Sao_Paulo",
        "max_attempts": 5,
        "send_concurrency": 5,
        "log_level": "INFO",
        "http_timeout": 1.0,
        "provider_max_retries": 0,
        "retry_base_delay": 0.0,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


class InMemoryRepository:
    def __init__(self) -> None:
        self.students: dict[int, Student] = {}
        self.optouts: set[int] = set()
        self._by_key: dict[tuple[int, str, date], Delivery] = {}
        self._by_id: dict[int, Delivery] = {}
        self._next_id = 1

    def add_student(self, student: Student) -> None:
        self.students[student.id] = student

    def _put(self, delivery: Delivery) -> None:
        self._by_key[
            (delivery.student_id, delivery.template_key, delivery.scheduled_for)
        ] = delivery
        self._by_id[delivery.id] = delivery

    async def list_students(self) -> list[Student]:
        return [self.students[key] for key in sorted(self.students)]

    async def get_student(self, student_id: int) -> Student | None:
        return self.students.get(student_id)

    async def list_optouts(self) -> set[int]:
        return set(self.optouts)

    async def get_welcome(self, student_id: int) -> Delivery | None:
        rows = [
            delivery
            for delivery in self._by_id.values()
            if delivery.student_id == student_id and delivery.template_key == "welcome"
        ]
        return max(rows, key=lambda delivery: delivery.id) if rows else None

    async def get_delivery(
        self, student_id: int, template_key: str, scheduled_for: date
    ) -> Delivery | None:
        return self._by_key.get((student_id, template_key, scheduled_for))

    async def insert_delivery(
        self, student_id: int, template_key: str, scheduled_for: date
    ) -> Delivery | None:
        key = (student_id, template_key, scheduled_for)
        if key in self._by_key:
            return None
        delivery = Delivery(self._next_id, student_id, template_key, scheduled_for, "pending", 0)
        self._next_id += 1
        self._put(delivery)
        return delivery

    def _mutate(self, delivery_id: int, status: str, attempts_delta: int = 0) -> None:
        current = self._by_id[delivery_id]
        self._put(
            Delivery(
                current.id,
                current.student_id,
                current.template_key,
                current.scheduled_for,
                status,
                current.attempts + attempts_delta,
            )
        )

    async def mark_sent(self, delivery_id: int, provider_message_id: str) -> None:
        self._mutate(delivery_id, "sent")

    async def mark_failed(self, delivery_id: int, error: str) -> None:
        self._mutate(delivery_id, "failed", attempts_delta=1)

    async def mark_skipped(self, delivery_id: int, reason: str) -> None:
        self._mutate(delivery_id, "skipped")

    def all_deliveries(self) -> list[Delivery]:
        return list(self._by_id.values())


class FakeProvider:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self.error = error

    async def send(self, **kwargs: object) -> str:
        if self.error is not None:
            raise self.error
        self.calls.append(kwargs)
        return f"msg_{len(self.calls)}"
