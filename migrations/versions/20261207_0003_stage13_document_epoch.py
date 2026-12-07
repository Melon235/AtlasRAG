"""Serialize canonical document publication and security changes with MCP read gates."""

from alembic import op

revision = "20261207_0003"
down_revision = "20261203_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE domain_security_state ADD COLUMN min_token_iat BIGINT NOT NULL DEFAULT 0
        CHECK (min_token_iat >= 0)
    """)
    op.execute("""
        CREATE FUNCTION atlasrag_advance_document_epochs() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            old_domain text;
            new_domain text;
            target_domain text;
            allow_missing_quarantine boolean := true;
            revokes_old_grants boolean := false;
        BEGIN
            IF TG_OP = 'UPDATE' AND
                (OLD.current_revision_id, OLD.current_content_hash, OLD.current_pipeline_fingerprint,
                 OLD.domain_id, OLD.classification_rank, OLD.acl_principals)
                IS NOT DISTINCT FROM
                (NEW.current_revision_id, NEW.current_content_hash, NEW.current_pipeline_fingerprint,
                 NEW.domain_id, NEW.classification_rank, NEW.acl_principals)
            THEN
                RETURN NULL;
            END IF;
            IF TG_OP = 'UPDATE' THEN
                revokes_old_grants := OLD.acl_principals <> '[]'::jsonb AND
                    (OLD.domain_id <> NEW.domain_id OR OLD.classification_rank < NEW.classification_rank
                     OR NOT (NEW.acl_principals @> OLD.acl_principals));
            END IF;
            IF TG_OP <> 'INSERT' THEN
                old_domain := OLD.domain_id;
                IF old_domain = 'default_restricted' AND OLD.acl_principals <> '[]'::jsonb THEN
                    allow_missing_quarantine := false;
                END IF;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                new_domain := NEW.domain_id;
                IF new_domain = 'default_restricted' AND NEW.acl_principals <> '[]'::jsonb THEN
                    allow_missing_quarantine := false;
                END IF;
            END IF;
            FOR target_domain IN
                SELECT DISTINCT d FROM unnest(ARRAY[old_domain, new_domain]) AS domains(d)
                WHERE d IS NOT NULL ORDER BY d
            LOOP
                UPDATE domain_security_state
                SET domain_epoch = domain_epoch + 1, updated_at = clock_timestamp(),
                    min_token_iat = CASE WHEN revokes_old_grants AND target_domain = old_domain
                        THEN GREATEST(min_token_iat, floor(extract(epoch FROM clock_timestamp()))::bigint)
                        ELSE min_token_iat END
                WHERE domain_id = target_domain;
                IF NOT FOUND AND NOT (target_domain = 'default_restricted' AND allow_missing_quarantine) THEN
                    RAISE EXCEPTION 'Document security epoch is unavailable' USING ERRCODE = '23514';
                END IF;
            END LOOP;
            RETURN NULL;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER atlasrag_document_epoch
        AFTER INSERT OR UPDATE OR DELETE ON documents
        FOR EACH ROW EXECUTE FUNCTION atlasrag_advance_document_epochs()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER atlasrag_document_epoch ON documents")
    op.execute("DROP FUNCTION atlasrag_advance_document_epochs()")
    op.execute("ALTER TABLE domain_security_state DROP COLUMN min_token_iat")
