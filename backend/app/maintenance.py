"""Turn maintenance mode on or off from the command line.

The fallback for when the admin panel itself is unreachable (for example
mid-migration)::

    docker compose run --rm backend python -m app.maintenance on --message "Back at 14:00 UTC"
    docker compose run --rm backend python -m app.maintenance off
    docker compose run --rm backend python -m app.maintenance status

Running services pick the change up within the status cache TTL (a few seconds).
"""

from __future__ import annotations

import argparse

from sqlalchemy.orm import Session

from app.infra.db import get_sync_engine
from app.models import AdminAuditLog, MaintenanceState
from app.schemas.maintenance import MAX_MAINTENANCE_MESSAGE_LENGTH
from app.services.maintenance import build_upsert


def set_maintenance_sync(
    *, enabled: bool, message: str | None, session_factory=None
) -> None:
    """Persist the flag and an audit-log row (actor: CLI)."""
    make_session = session_factory or (lambda: Session(get_sync_engine()))
    with make_session() as session:
        session.execute(build_upsert(enabled=enabled, message=message, actor_user_id=None))
        session.add(
            AdminAuditLog(
                actor_user_id=None,
                actor_email="cli",
                action="maintenance.enable" if enabled else "maintenance.disable",
                target_type="site",
                metadata_={"message": message, "source": "cli"} if message else {"source": "cli"},
            )
        )
        session.commit()


def read_maintenance_sync(*, session_factory=None) -> tuple[bool, str | None]:
    make_session = session_factory or (lambda: Session(get_sync_engine()))
    with make_session() as session:
        row = session.get(MaintenanceState, 1)
        return (row.enabled, row.message) if row else (False, None)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Turn site maintenance mode on or off.")
    sub = parser.add_subparsers(dest="command", required=True)
    on = sub.add_parser("on", help="Enable maintenance mode")
    on.add_argument("--message", default=None, help="Message shown to visitors")
    sub.add_parser("off", help="Disable maintenance mode")
    sub.add_parser("status", help="Show the current state")
    args = parser.parse_args(argv)

    if args.command == "status":
        enabled, message = read_maintenance_sync()
        print(f"maintenance: {'ON' if enabled else 'off'}" + (f" ({message})" if message else ""))
        return

    message = None
    if args.command == "on" and args.message:
        message = args.message.strip() or None
        if message and len(message) > MAX_MAINTENANCE_MESSAGE_LENGTH:
            parser.error(f"--message must be at most {MAX_MAINTENANCE_MESSAGE_LENGTH} characters")
    enabled = args.command == "on"
    set_maintenance_sync(enabled=enabled, message=message)
    print(f"maintenance mode {'enabled' if enabled else 'disabled'}")


if __name__ == "__main__":
    main()
