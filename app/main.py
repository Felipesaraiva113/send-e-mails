from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from dataclasses import replace

from .config import Settings
from .db import open_repository
from .deliveries import DeliveryService, Summary
from .email_provider import ResendProvider

logger = logging.getLogger(__name__)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Envio de e-mails da Formacao Python")
    parser.add_argument(
        "--mode",
        choices=("welcome", "scheduled"),
        default="scheduled",
        help="welcome = disparo imediato via repository_dispatch; scheduled = lote diario",
    )
    parser.add_argument(
        "--template",
        choices=("welcome", "day_1", "day_2"),
        default=None,
        help="Forca um template especifico (uso manual/teste)",
    )
    parser.add_argument(
        "--student-id",
        type=int,
        default=None,
        help="Restringe a um unico aluno (uso manual/teste)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Envia mesmo antes da data alvo (uso manual/teste)",
    )
    parser.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        default=None,
        help="Simula o envio sem chamar o provedor nem escrever no banco",
    )
    parser.add_argument(
        "--no-dry-run",
        dest="dry_run",
        action="store_false",
        help="Forca envio real (sobrescreve DRY_RUN)",
    )
    return parser.parse_args(argv)


def _resolve_welcome_student_id(args: argparse.Namespace) -> int | None:
    if args.student_id is not None:
        return args.student_id
    raw = os.getenv("WELCOME_STUDENT_ID", "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _log_summary(summary: Summary) -> None:
    logger.info(
        "summary planned=%s sent=%s failed=%s filtered=%s",
        summary.planned,
        summary.sent,
        summary.failed,
        summary.filtered,
    )


async def _run(args: argparse.Namespace, settings: Settings) -> int:
    repository = await open_repository(settings)
    provider: ResendProvider | None = None
    try:
        if not settings.dry_run:
            provider = ResendProvider(
                settings.email_api_key,
                base_url=settings.email_api_base_url,
                timeout=settings.http_timeout,
                max_retries=settings.provider_max_retries,
                base_delay=settings.retry_base_delay,
            )

        service = DeliveryService(
            repository=repository,
            provider=provider,
            settings=settings,
            today=settings.today(),
        )

        if args.mode == "welcome":
            student_id = _resolve_welcome_student_id(args)
            if student_id is None:
                logger.error("welcome_payload_invalid reason=missing_student_id")
                return 2
            summary = await service.run(template="welcome", student_id=student_id, force=True)
        else:
            summary = await service.run(
                template=args.template,
                student_id=args.student_id,
                force=args.force,
            )

        _log_summary(summary)
        return 1 if summary.failed else 0
    finally:
        await repository.close()
        if provider is not None:
            await provider.aclose()


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    settings = Settings.from_env()
    if args.dry_run is not None:
        settings = replace(settings, dry_run=args.dry_run)
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logger.info(
        "start mode=%s template=%s student_id=%s dry_run=%s time_zone=%s",
        args.mode,
        args.template,
        args.student_id,
        settings.dry_run,
        settings.time_zone,
    )
    return asyncio.run(_run(args, settings))


if __name__ == "__main__":
    sys.exit(main())
