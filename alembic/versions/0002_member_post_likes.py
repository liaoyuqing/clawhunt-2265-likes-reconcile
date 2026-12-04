"""member_post_likes：一件事一行，取消为软删，唯一约束保证无重复有效点赞。"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_member_post_likes"
down_revision = "0001_member_posts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "member_post_likes",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("site_id", sa.String(length=64), nullable=False),
        sa.Column("post_id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["post_id"], ["member_posts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("post_id", "member_id", name="uq_member_post_likes_post_member"),
    )
    op.create_index(
        "ix_member_post_likes_post_active",
        "member_post_likes",
        ["post_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index("ix_member_post_likes_member", "member_post_likes", ["member_id"])


def downgrade() -> None:
    op.drop_index("ix_member_post_likes_member", table_name="member_post_likes")
    op.drop_index("ix_member_post_likes_post_active", table_name="member_post_likes")
    op.drop_table("member_post_likes")
