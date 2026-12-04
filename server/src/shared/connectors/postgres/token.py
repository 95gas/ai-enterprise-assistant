import uuid
from datetime import datetime, timedelta, timezone
from dateutil.relativedelta import relativedelta
from typing import Dict, Optional

from sqlalchemy import func, select

from src.shared.connectors.postgres.base import PostgresManager, get_postgres_manager
from src.shared.connectors.postgres.models import ModelLimitRecord, TokenUsageRecord
from src.shared.logging.logger import DebugLogger
from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()

DATE_FORMAT = settings.DATE_FORMAT


class TokenRepo:
    def __init__(
        self,
        db_manager: Optional[PostgresManager] = None,
        logger: Optional[DebugLogger] = None,
    ):
        """Initialize the TokenRepo instance."""
        self.db_manager = db_manager or get_postgres_manager()
        self.logger = logger or DebugLogger(main_feature="DATABASE")
        self.logger.set_class_name(self.__class__.__name__)

    def save(
        self,
        user: str,
        input_tokens: int,
        output_tokens: int,
        llm_model: str,
        provider: str,
        label: str,
    ) -> None:
        """Save the requested value."""
        timestamp = datetime.now(timezone.utc)
        with self.db_manager.session() as session:
            session.add(
                TokenUsageRecord(
                    id=str(uuid.uuid4()),
                    timestamp=timestamp,
                    user=user or "UNDEFINED",
                    input=input_tokens,
                    output=output_tokens,
                    total=input_tokens + output_tokens,
                    model=llm_model,
                    provider=provider,
                    label=label,
                )
            )

    def get_total_tokens_usage_per_model(self, user_email: str) -> Dict:
        """Return total tokens usage per model."""
        with self.db_manager.session() as session:
            totals = session.execute(
                select(
                    TokenUsageRecord.model,
                    TokenUsageRecord.provider,
                    func.sum(TokenUsageRecord.input + TokenUsageRecord.output),
                )
                .where(TokenUsageRecord.user == user_email)
                .group_by(TokenUsageRecord.model, TokenUsageRecord.provider)
            ).all()
        result = {}
        for model, provider, total in totals:
            result.setdefault(model, {})[provider] = {"tokens": int(total or 0)}
        return result

    def get_timeframe_total_token_usage_per_model(
        self, user_email: str, limits_info_per_model: dict
    ) -> Dict:
        """Return timeframe total token usage per model."""
        result = {}
        for model_name, providers in limits_info_per_model.items():
            for provider, limit in providers.items():
                period = limit.get("limit_reset_period")
                reset_value = limit.get("resetting_datetime")
                if not period or not reset_value:
                    continue
                reset_datetime = datetime.strptime(reset_value, DATE_FORMAT)
                start_datetime = datetime.strptime(
                    self.compute_date(period, reset_datetime, "sub"), DATE_FORMAT
                )
                start_utc = start_datetime.astimezone(timezone.utc)
                reset_utc = reset_datetime.astimezone(timezone.utc)
                with self.db_manager.session() as session:
                    total = session.scalar(
                        select(
                            func.coalesce(
                                func.sum(
                                    TokenUsageRecord.input + TokenUsageRecord.output
                                ),
                                0,
                            )
                        ).where(
                            TokenUsageRecord.user == user_email,
                            TokenUsageRecord.model == model_name,
                            TokenUsageRecord.provider == provider,
                            TokenUsageRecord.timestamp >= start_utc,
                            TokenUsageRecord.timestamp <= reset_utc,
                        )
                    )
                result.setdefault(model_name, {})[provider] = {
                    "tokens": int(total or 0)
                }
        return result

    def get_overall_tokens_usage_per_model(
        self, user_email: str, limit_info_models: Dict
    ) -> Dict:
        """Return overall tokens usage per model."""
        total_usage = self.get_total_tokens_usage_per_model(user_email)
        timeframe_usage = self.get_timeframe_total_token_usage_per_model(
            user_email, limit_info_models
        )
        return {
            model_name: {
                provider: {
                    "tot_tokens": total_usage.get(model_name, {})
                    .get(provider, {})
                    .get("tokens", 0),
                    "tot_tokens_timeframe": timeframe_usage.get(model_name, {})
                    .get(provider, {})
                    .get("tokens", 0),
                }
                for provider in providers
            }
            for model_name, providers in limit_info_models.items()
        }

    def get_limits_info_per_model(
        self, user_email: str, model_configs: list[Dict]
    ) -> Dict:
        """Return limits info per model."""
        with self.db_manager.session() as session:
            records = session.scalars(
                select(ModelLimitRecord).where(
                    ModelLimitRecord.user_email == user_email
                )
            ).all()
        limits = {}
        for row in records:
            limits.setdefault(row.model, {})[row.provider] = {
                "id": row.id,
                "tokens_limit": row.tokens_limit,
                "limit_reset_period": row.limit_reset_period,
                "resetting_datetime": row.resetting_datetime,
            }
        for model_data in model_configs:
            provider = model_data["provider"]
            actual_model_name = model_data["model_name"]
            if provider not in limits.get(actual_model_name, {}):
                limit = self.create_user_limits_info_per_model(user_email, model_data)
                limits.setdefault(actual_model_name, {})[provider] = limit
        return limits

    def get_chat_model_status(self, user_email: str) -> Dict:
        """Return the answer agent model plus usage across configured agent models."""
        chat_configs = (
            settings.llm_synthesis,
            settings.llm_intent,
            settings.llm_searchweb,
            settings.llm_searchdocs,
            settings.llm_readfiles,
            settings.llm_vision,
            settings.llm_markdown,
            settings.llm_code,
        )
        configured_models = {}
        chat_model_key = None
        for index, config in enumerate(chat_configs):
            model_name = config.model_name
            provider = config.provider
            if ":" in model_name:
                configured_provider, configured_name = model_name.split(":", 1)
                if configured_provider in {
                    "azure",
                    "google",
                    "openai",
                    "openrouter",
                    "huggingface",
                }:
                    if provider and provider.lower() != configured_provider.lower():
                        raise ValueError(
                            f"Model provider '{configured_provider}' does not match configured provider '{provider}'."
                        )
                    provider = provider or configured_provider
                    model_name = configured_name
            if not provider:
                raise ValueError(
                    f"No provider configured for chat model '{model_name}'."
                )
            configured_models.setdefault(
                (model_name, provider),
                {
                    "model_name": model_name,
                    "provider": provider,
                    "context_window": config.context_window or 4096,
                },
            )
            if index == 0:
                chat_model_key = (model_name, provider)

        model_data = [
            {"model_name": name, "provider": provider}
            for name, provider in configured_models
        ]
        limits = self.get_limits_info_per_model(user_email, model_data)
        for model_name, provider in configured_models:
            self.check_and_update_resetting_datetime(model_name, limits, provider)
        usage = self.get_overall_tokens_usage_per_model(
            user_email=user_email,
            limit_info_models=limits,
        )

        models = []
        for (model_name, provider), config in configured_models.items():
            model_limit = limits[model_name][provider]
            models.append(
                {
                    **model_limit,
                    **usage.get(model_name, {}).get(provider, {}),
                    "model": model_name,
                    "provider": provider,
                    "resetting_datetime": self._resetting_datetime_for_api(
                        model_limit["resetting_datetime"]
                    ),
                    "context_window": config["context_window"],
                }
            )
        chat_model = next(
            model
            for model in models
            if (model["model"], model["provider"]) == chat_model_key
        )
        return {
            "chat_model": chat_model,
            "total_tokens_timeframe": sum(
                model["tot_tokens_timeframe"] for model in models
            ),
            "models": models,
        }

    @staticmethod
    def _resetting_datetime_for_api(value: str) -> str:
        """Serialize the stored local reset boundary with an explicit UTC zone."""
        local_datetime = datetime.strptime(value, DATE_FORMAT)
        return local_datetime.astimezone(timezone.utc).isoformat()

    def create_user_limits_info_per_model(
        self, user_email: str, model_data: Dict
    ) -> Dict:
        """Create user limits info per model."""
        provider = model_data["provider"]
        actual_model_name = model_data["model_name"]
        limit = self._new_limit(model_data)
        with self.db_manager.session() as session:
            existing = session.scalar(
                select(ModelLimitRecord).where(
                    ModelLimitRecord.user_email == user_email,
                    ModelLimitRecord.provider == provider,
                    ModelLimitRecord.model == actual_model_name,
                )
            )
            if existing is not None:
                return {
                    "id": existing.id,
                    "tokens_limit": existing.tokens_limit,
                    "limit_reset_period": existing.limit_reset_period,
                    "resetting_datetime": existing.resetting_datetime,
                }
            session.add(
                ModelLimitRecord(
                    id=limit["id"],
                    user_email=user_email,
                    provider=provider,
                    model=actual_model_name,
                    tokens_limit=limit["tokens_limit"],
                    limit_reset_period=limit["limit_reset_period"],
                    resetting_datetime=limit["resetting_datetime"],
                )
            )
        return limit

    def check_and_update_resetting_datetime(
        self,
        model_name: str,
        limit_info_models: Dict,
        provider: Optional[str] = None,
    ):
        """Check and update resetting datetime."""
        model_limits = limit_info_models.get(model_name)
        if not model_limits:
            self.logger.warning(f"No limit info for model '{model_name}'.")
            return
        if provider is not None:
            provider_limit = model_limits.get(provider)
            if provider_limit is None:
                self.logger.warning(
                    f"No limit info for model '{model_name}' from '{provider}'."
                )
                return
            limits_to_check = [provider_limit]
        else:
            limits_to_check = model_limits.values()
        for limit in limits_to_check:
            reset_datetime = datetime.strptime(
                limit["resetting_datetime"], DATE_FORMAT
            )
            now = datetime.now()

            # A reset boundary can be stale in either direction. Advancing only
            # boundaries that are already past leaves a future boundary more
            # than one period away untouched; its calculated window then starts
            # in the future and hides usage recorded now. Normalize so the
            # current time is always inside [reset - period, reset).
            normalized_reset = reset_datetime
            while normalized_reset <= now:
                normalized_reset = datetime.strptime(
                    self.compute_date(
                        limit["limit_reset_period"], normalized_reset, "add"
                    ),
                    DATE_FORMAT,
                )
            while datetime.strptime(
                self.compute_date(
                    limit["limit_reset_period"], normalized_reset, "sub"
                ),
                DATE_FORMAT,
            ) > now:
                normalized_reset = datetime.strptime(
                    self.compute_date(
                        limit["limit_reset_period"], normalized_reset, "sub"
                    ),
                    DATE_FORMAT,
                )

            if normalized_reset != reset_datetime:
                self.update_resetting_datetime(limit, normalized_reset)

    def update_resetting_datetime(
        self, model_data, reset_datetime: Optional[datetime] = None
    ):
        """Update resetting datetime."""
        if reset_datetime is None:
            current_date = datetime.now().replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            reset_date = self.compute_date(
                model_data["limit_reset_period"], current_date, "add"
            )
        else:
            reset_date = reset_datetime.strftime(DATE_FORMAT)
        with self.db_manager.session() as session:
            record = session.get(ModelLimitRecord, model_data["id"])
            if record is None:
                raise ValueError(f"Model limit {model_data['id']} was not found.")
            record.resetting_datetime = reset_date
        model_data["resetting_datetime"] = reset_date

    @staticmethod
    def _new_limit(model_config: Dict) -> Dict:
        """Create a token usage limit record."""
        current_date = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        defaults = settings.credentials.default_values
        period = model_config.get("limit_reset_period", defaults.tot_limit_reset_period)
        return {
            "id": str(uuid.uuid4()),
            "tokens_limit": model_config.get(
                "default_tokens_limit", defaults.tot_token_limit
            ),
            "limit_reset_period": period,
            "resetting_datetime": TokenRepo.compute_date(period, current_date, "add"),
        }

    @staticmethod
    def compute_date(
        period: str, date_time: datetime, mode: str, _format: str = DATE_FORMAT
    ):
        """Compute date."""
        deltas = {
            "day": timedelta(days=1),
            "week": timedelta(weeks=1),
            "month": relativedelta(months=1),
            "year": relativedelta(years=1),
        }
        delta = deltas.get(period)
        if delta is None:
            raise ValueError(f"Unsupported token limit reset period: {period}")
        if mode not in {"add", "sub"}:
            raise ValueError(f"Unsupported date operation: {mode}")
        result = date_time + delta if mode == "add" else date_time - delta
        return result.strftime(_format)

    def config_log(self, user: Optional[str]) -> None:
        """Set the logging context for a token operation."""
        self.logger.set_user(user)
