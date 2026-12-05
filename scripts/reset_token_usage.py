import sys
from pathlib import Path

# Add the 'server' directory to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import argparse
from datetime import datetime

from sqlalchemy import select

from config.settings import SettingsManager
from src.shared.connectors.postgres.base import get_postgres_manager
from src.shared.connectors.postgres.models import ModelLimitRecord, UserRecord
from src.shared.connectors.postgres.token import TokenRepo

settings = SettingsManager.get_instance().get_settings()


def main() -> None:
    """Reset one user's token window and sync their quotas to configured defaults."""
    parser = argparse.ArgumentParser(
        description=(
            "Reset a user's token usage window; optionally sync quotas to config."
        )
    )
    parser.add_argument("--email", required=True, help="Email of the user to reset.")
    parser.add_argument(
        "--sync-limit",
        action="store_true",
        help="Set the user's account and model limits to the configured default.",
    )
    args = parser.parse_args()

    manager = get_postgres_manager()
    manager.initialize()
    with manager.session() as session:
        user_exists = session.scalar(
            select(UserRecord.id).where(UserRecord.email == args.email)
        )
    if user_exists is None:
        raise ValueError(f"User {args.email} was not found.")

    token_repo = TokenRepo(manager)
    token_repo.get_chat_model_status(args.email)

    defaults = settings.credentials.default_values
    with manager.session() as session:
        user = session.scalar(select(UserRecord).where(UserRecord.email == args.email))
        if user is None:
            raise ValueError(f"User {args.email} was not found.")

        if args.sync_limit:
            user.tot_token_limit = defaults.tot_token_limit
            user.tot_limit_reset_period = defaults.tot_limit_reset_period

        limits = session.scalars(
            select(ModelLimitRecord).where(ModelLimitRecord.user_email == args.email)
        ).all()
        reset_time = datetime.now()
        for limit in limits:
            if args.sync_limit:
                limit.tokens_limit = defaults.tot_token_limit
            limit.resetting_datetime = TokenRepo.compute_date(
                limit.limit_reset_period, reset_time, "add"
            )

    message = f"Reset token usage for {args.email} across {len(limits)} model limits."
    if args.sync_limit:
        message += f" Quotas are now {defaults.tot_token_limit:,} tokens."
    print(message)


if __name__ == "__main__":
    main()
