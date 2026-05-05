"""room inventory

Revision ID: 0002
Revises: 0001
Create Date: 2026-05-05

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # btree_gist is required for the exclusion constraint that mixes btree (=) and gist (&&) operators
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.create_table(
        "rooms",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tier", sa.String(length=10), nullable=False),
        sa.Column("room_number", sa.String(length=20), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("room_number"),
    )
    op.create_index("ix_rooms_tier", "rooms", ["tier"])

    op.add_column("room_bookings", sa.Column("room_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_room_bookings_room_id",
        "room_bookings",
        "rooms",
        ["room_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_room_bookings_room_id", "room_bookings", ["room_id"])

    # Prevent the same room from being double-booked on overlapping date ranges.
    # The WHERE clause excludes unassigned bookings (room_id IS NULL).
    op.execute(
        """
        ALTER TABLE room_bookings
        ADD CONSTRAINT excl_room_bookings_no_date_overlap
        EXCLUDE USING gist (
            room_id WITH =,
            daterange(check_in, check_out) WITH &&
        )
        WHERE (room_id IS NOT NULL)
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE room_bookings DROP CONSTRAINT excl_room_bookings_no_date_overlap"
    )
    op.drop_index("ix_room_bookings_room_id", table_name="room_bookings")
    op.drop_constraint("fk_room_bookings_room_id", "room_bookings", type_="foreignkey")
    op.drop_column("room_bookings", "room_id")
    op.drop_index("ix_rooms_tier", table_name="rooms")
    op.drop_table("rooms")
