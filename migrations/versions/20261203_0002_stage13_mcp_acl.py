"""Stage 13 enterprise MCP ACL metadata and domain security epoch state."""

from alembic import op

revision = "20261203_0002"
down_revision = "20260928_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE documents
            ADD COLUMN domain_id VARCHAR(64) NOT NULL DEFAULT 'default_restricted',
            ADD COLUMN classification_rank SMALLINT NOT NULL DEFAULT 3,
            ADD COLUMN acl_principals JSONB NOT NULL DEFAULT '[]'::jsonb,
            ADD CONSTRAINT ck_documents_domain_id_format CHECK (
                domain_id ~ '^[a-z0-9][a-z0-9._-]{0,63}$'
            ),
            ADD CONSTRAINT ck_documents_classification_rank_range CHECK (
                classification_rank BETWEEN 0 AND 3
            ),
            ADD CONSTRAINT ck_documents_acl_principals_array CHECK (
                jsonb_typeof(acl_principals) = 'array'
            )
    """)
    op.execute("""
        CREATE INDEX ix_documents_domain_classification
        ON documents (domain_id, classification_rank)
    """)
    op.execute("""
        CREATE TABLE domain_security_state (
            domain_id VARCHAR(64) NOT NULL,
            domain_epoch BIGINT NOT NULL DEFAULT 1,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT pk_domain_security_state PRIMARY KEY (domain_id),
            CONSTRAINT ck_domain_security_state_domain_id CHECK (
                domain_id ~ '^[a-z0-9][a-z0-9._-]{0,63}$'
            ),
            CONSTRAINT ck_domain_security_state_epoch_positive CHECK (
                domain_epoch >= 1
            )
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS domain_security_state")
    op.execute("DROP INDEX IF EXISTS ix_documents_domain_classification")
    op.execute("""
        ALTER TABLE documents
            DROP CONSTRAINT IF EXISTS ck_documents_acl_principals_array,
            DROP CONSTRAINT IF EXISTS ck_documents_classification_rank_range,
            DROP CONSTRAINT IF EXISTS ck_documents_domain_id_format,
            DROP COLUMN IF EXISTS acl_principals,
            DROP COLUMN IF EXISTS classification_rank,
            DROP COLUMN IF EXISTS domain_id
    """)
