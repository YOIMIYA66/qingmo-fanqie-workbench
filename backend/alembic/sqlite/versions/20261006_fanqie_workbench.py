"""Add the Fanqie workbench, queue and encrypted author sessions."""
from alembic import op
import sqlalchemy as sa

revision = "fanqie_20261006"
down_revision = "f0e1d2c3b4a5"
branch_labels = None
depends_on = None


def upgrade():
    # Existing desktop starts may already have created these additive tables.
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("fanqie_workbenches"):
        op.create_table("fanqie_workbenches",
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("state", sa.JSON(), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("run_status", sa.String(24), nullable=False),
            sa.Column("mode", sa.String(24), nullable=False),
            sa.Column("error", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()))
    if not inspector.has_table("fanqie_queue_items"):
        op.create_table("fanqie_queue_items",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("chapter_id", sa.String(36), sa.ForeignKey("chapters.id", ondelete="SET NULL")),
            sa.Column("chapter_number", sa.Integer(), nullable=False),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("plan", sa.Text(), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("summary", sa.Text(), nullable=False),
            sa.Column("continuity", sa.Text(), nullable=False),
            sa.Column("content_hash", sa.String(64), nullable=False),
            sa.Column("status", sa.String(24), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("remote_id", sa.String(80), nullable=False),
            sa.Column("remote_status", sa.String(200), nullable=False),
            sa.Column("error", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
            sa.UniqueConstraint("project_id", "chapter_number", name="uq_fanqie_project_chapter"))
        op.create_index("ix_fanqie_queue_items_project_id", "fanqie_queue_items", ["project_id"])
    if not inspector.has_table("fanqie_connections"):
        op.create_table("fanqie_connections",
            sa.Column("user_id", sa.String(50), primary_key=True),
            sa.Column("encrypted_session", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()))


def downgrade():
    op.drop_table("fanqie_queue_items")
    op.drop_table("fanqie_workbenches")
    op.drop_table("fanqie_connections")
