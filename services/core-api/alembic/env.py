from logging.config import fileConfig
from sqlalchemy import engine_from_config, pool
from alembic import context
import os
import sys
from pathlib import Path

# Add app directory to path so we can import models
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import Base
from app.models import (  # noqa: F401
    AIConversation,
    AIMessage,
    AIUsageEvent,
    AppRegistration,
    AppState,
    Capture,
    CaptureMedia,
    Connection,
    ConnectionRequest,
    ContextFact,
    DerivedText,
    Invitation,
    Job,
    KgClaim,
    KgClaimEvidence,
    KgClaimVote,
    KgNode,
    Legacy,
    LegacyAccessRequest,
    LegacyLink,
    LegacyLinkShare,
    LegacyMember,
    Media,
    MediaStorageCleanup,
    Notification,
    Person,
    ProfileSettings,
    QuestionResponse,
    Relationship,
    Story,
    StoryAttachment,
    StoryContext,
    StoryEvolutionSession,
    StoryReaction,
    StoryResponse,
    StoryTellerDecline,
    StoryVersion,
    SupportRequest,
    User,
    UserActivity,
    UserSession,
    WorldChange,
    WorldHead,
)

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = os.getenv("DB_URL", config.get_main_option("sqlalchemy.url"))
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        {
            "sqlalchemy.url": os.getenv(
                "DB_URL", config.get_main_option("sqlalchemy.url")
            )
        },
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, compare_type=True
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
