from datetime import datetime, timezone
from typing import Any

from src.shared.connectors.postgres.base import PostgresManager, get_postgres_manager
from src.shared.connectors.postgres.models import AnonymousMessageFeedbackRecord
from src.shared.logging.logger import DebugLogger


class MessageFeedbackRepo:
    def __init__(self, db_manager: PostgresManager = None):
        """Initialize the MessageFeedbackRepo instance."""
        self.db_manager = db_manager or get_postgres_manager()
        self.logger = DebugLogger(
            class_name=self.__class__.__name__, main_feature="DATABASE"
        )

    def save_message_feedback(
        self,
        user_message: str,
        assistant_message: str,
        rating: int,
    ) -> dict[str, Any]:
        """Append anonymous feedback without chat, user, or message identifiers."""
        timestamp = datetime.now(timezone.utc)
        with self.db_manager.session() as session:
            session.execute(
                AnonymousMessageFeedbackRecord.insert().values(
                    user_message=user_message,
                    assistant_message=assistant_message,
                    rating=rating,
                    timestamp=timestamp,
                )
            )
        return {"rating": rating, "timestamp": timestamp.isoformat()}

    def config_log(self, user: str) -> None:
        """Set the logging context for a message feedback operation."""
        self.logger.set_user(user)
