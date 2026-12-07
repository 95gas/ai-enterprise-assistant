"""Create the initial application schema and baseline existing databases.

Revision ID: 0001_initial
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def _create_table_if_missing(name: str, *columns, **kwargs) -> None:
    """Create a table for fresh installs, preserving existing create_all schemas."""
    if not inspect(op.get_bind()).has_table(name):
        op.create_table(name, *columns, **kwargs)


def upgrade() -> None:
    """Create tables on fresh installs; safely baseline legacy create_all databases."""
    _create_table_if_missing(
        "users",
        sa.Column("id", sa.String(255), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("password", sa.Text(), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("groups", sa.JSON(), nullable=False),
        sa.Column("domain", sa.String(255), nullable=False),
        sa.Column("permissions", sa.JSON(), nullable=False),
        sa.Column("last_login", sa.Text(), nullable=False),
        sa.Column("tot_token_limit", sa.Integer(), nullable=False),
        sa.Column("tot_limit_reset_period", sa.String(32), nullable=False),
        sa.Column("expiring_date_trial", sa.Text(), nullable=False),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True, if_not_exists=True)

    _create_table_if_missing(
        "user_preferences",
        sa.Column("user_email", sa.String(320), primary_key=True),
        sa.Column("preferences", sa.JSON(), nullable=False),
    )
    _create_table_if_missing(
        "google_workspace_accounts",
        sa.Column("user_email", sa.String(320), primary_key=True),
        sa.Column("google_email", sa.String(320), nullable=False),
        sa.Column("encrypted_credentials", sa.Text(), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_google_workspace_accounts_google_email",
        "google_workspace_accounts",
        ["google_email"],
        if_not_exists=True,
    )
    _create_table_if_missing(
        "google_workspace_oauth_states",
        sa.Column("state", sa.String(128), primary_key=True),
        sa.Column("user_email", sa.String(320), nullable=False),
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("return_to", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_google_workspace_oauth_states_user_email",
        "google_workspace_oauth_states",
        ["user_email"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_google_workspace_oauth_states_created_at",
        "google_workspace_oauth_states",
        ["created_at"],
        if_not_exists=True,
    )

    _create_table_if_missing(
        "chats",
        sa.Column("id", sa.String(255), primary_key=True),
        sa.Column("user_email", sa.String(320), nullable=False),
        sa.Column("chat_name", sa.Text(), nullable=False),
        sa.Column("conversation", sa.JSON(), nullable=False),
        sa.Column("creation_date", sa.Text(), nullable=False),
        sa.Column("last_edit", sa.Text(), nullable=False),
    )
    op.create_index("ix_chats_user_email", "chats", ["user_email"], if_not_exists=True)
    op.create_index(
        "ix_chats_user_last_edit", "chats", ["user_email", "last_edit"], if_not_exists=True
    )
    _create_table_if_missing(
        "anonymous_message_feedback",
        sa.Column("user_message", sa.Text(), nullable=False),
        sa.Column("assistant_message", sa.Text(), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
    )
    _create_table_if_missing(
        "token_usage",
        sa.Column("id", sa.String(255), primary_key=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user", sa.String(320), nullable=False),
        sa.Column("input", sa.Integer(), nullable=False),
        sa.Column("output", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(255), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("label", sa.String(255), nullable=False),
    )
    for column in ("timestamp", "user", "model", "provider", "label"):
        op.create_index(f"ix_token_usage_{column}", "token_usage", [column], if_not_exists=True)

    _create_table_if_missing(
        "model_limits",
        sa.Column("id", sa.String(255), primary_key=True),
        sa.Column("user_email", sa.String(320), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("model", sa.String(255), nullable=False),
        sa.Column("tokens_limit", sa.Integer(), nullable=False),
        sa.Column("limit_reset_period", sa.String(32), nullable=False),
        sa.Column("resetting_datetime", sa.Text(), nullable=False),
        sa.UniqueConstraint(
            "user_email", "provider", "model", name="uq_model_limit_user_provider_model"
        ),
    )
    op.create_index(
        "ix_model_limits_user_email", "model_limits", ["user_email"], if_not_exists=True
    )

    _create_table_if_missing(
        "evaluation_runs",
        sa.Column("run_id", sa.Text(), primary_key=True),
        sa.Column("backend", sa.Text(), nullable=False),
        sa.Column("dataset_name", sa.Text(), nullable=False),
        sa.Column("model_name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "payload",
            sa.JSON().with_variant(JSONB(), "postgresql"),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    for column in ("created_at", "backend", "status"):
        op.create_index(
            f"ix_evaluation_runs_{column}",
            "evaluation_runs",
            [column],
            if_not_exists=True,
        )


def downgrade() -> None:
    """Drop the initial schema (data-destructive; back up before downgrading)."""
    bind = op.get_bind()
    inspector = inspect(bind)
    for table in (
        "evaluation_runs",
        "model_limits",
        "token_usage",
        "anonymous_message_feedback",
        "chats",
        "google_workspace_oauth_states",
        "google_workspace_accounts",
        "user_preferences",
        "users",
    ):
        if inspector.has_table(table):
            op.drop_table(table)
