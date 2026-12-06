"""Create the development-only demo accounts configured in users.development.yaml."""

import os
from datetime import datetime, timezone
from getpass import getpass

from config.settings import SettingsManager
from src.domain.schema.user import User, UserPermissions
from src.features.authentication.hashing import PasswordHasher
from src.shared.connectors.postgres.base import get_postgres_manager
from src.shared.connectors.postgres.user import UserRepo


DEMO_USERS = (
    ("sales.reader@example.com", "Sales Reader"),
    ("sales.uploader@example.com", "Sales Uploader"),
    ("hr.reader@example.com", "HR Reader"),
    ("cross-team.reader@example.com", "Cross-team Reader"),
    ("private.uploader@example.com", "Private Uploader"),
    ("web.researcher@example.com", "Web Researcher"),
    ("local.admin@example.com", "Local Development Admin"),
)


def main() -> None:
    if os.getenv("APP_ENV") != "development":
        raise SystemExit("Demo users can only be created when APP_ENV=development.")

    print("This creates or resets the local development demo accounts.")
    confirmation = input('Type "create" to continue: ').strip()
    if confirmation != "create":
        raise SystemExit("No accounts were changed.")

    password = getpass("Password for all demo accounts: ")
    if not password:
        raise SystemExit("Password cannot be empty.")
    if getpass("Confirm password: ") != password:
        raise SystemExit("Passwords did not match.")

    settings = SettingsManager.get_instance().get_settings()
    defaults = settings.credentials.default_values
    manager = get_postgres_manager()
    manager.initialize()
    user_repo = UserRepo(manager)

    for email, name in DEMO_USERS:
        user_repo.save(
            User(
                id=email,
                email=email,
                name=name,
                password=PasswordHasher.hash_password(password),
                groups=[],
                domain="example.com",
                permissions=UserPermissions(
                    upload_common=False,
                    upload_private=False,
                ),
                last_login=datetime.now(timezone.utc).strftime(settings.DATE_FORMAT),
                tot_token_limit=defaults.tot_token_limit,
                tot_limit_reset_period=defaults.tot_limit_reset_period,
                expiring_date_trial=defaults.expiring_date_trial,
            )
        )

    print(f"Created or reset {len(DEMO_USERS)} development demo accounts.")
    print("Group and upload permissions are applied on each account's next login.")


if __name__ == "__main__":
    main()
