"""member_posts 基线（动态发布工单负责写入，本单只读该表并维护 like_count）。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_member_posts"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "member_posts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("site_id", sa.String(length=64), nullable=False),
        sa.Column("author_id", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=200), server_default=sa.text("''"), nullable=False),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'published'"), nullable=False),
        sa.Column("like_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("like_count >= 0", name="ck_member_posts_like_count_non_negative"),
        sa.CheckConstraint(
            "status IN ('published','draft','removed','rejected')",
            name="ck_member_posts_status",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_member_posts_site_status", "member_posts", ["site_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_member_posts_site_status", table_name="member_posts")
    op.drop_table("member_posts")
