"""Use the requested SEO keyword gate for automation 2 and clear old misses."""

from alembic import op
import sqlalchemy as sa


revision = "t2u3v4w5x6y7"
down_revision = "s1t2u3v4w5x7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    updated = conn.execute(sa.text("""
        UPDATE custom_automations
        SET lead_keywords = '["seo", "сео"]'::jsonb,
            module_settings = jsonb_set(
                COALESCE(module_settings, '{}'::jsonb),
                '{chat_monitoring}',
                COALESCE(module_settings->'chat_monitoring', '{}'::jsonb)
                    || jsonb_build_object(
                        'keywords', jsonb_build_array('seo', 'сео'),
                        'require_keyword_match', true
                    ),
                true
            )
        WHERE id = 2
          AND lead_keywords = '["seo", "продвижение", "сайт", "сео"]'::jsonb
          AND (
              module_settings->'chat_monitoring'->'keywords' IS NULL
              OR module_settings->'chat_monitoring'->'keywords' = '[]'::jsonb
          )
        RETURNING id
    """)).scalar_one_or_none()
    if updated is None:
        return
    # Preserve all messages for audit. Only mark the old, unclassified misses
    # as processed. The runtime uses substring matching for these keywords.
    conn.execute(sa.text("""
        UPDATE chat_messages
        SET is_processed = true, matched_intent = 'not_request'
        WHERE custom_automation_id = 2
          AND is_processed = false
          AND is_duplicate = false
          AND matched_intent IS DISTINCT FROM 'lead_pending'
          AND lower(text) NOT LIKE '%seo%'
          AND lower(text) NOT LIKE '%сео%'
    """))


def downgrade() -> None:
    # Business configuration and historical message decisions are not reversed:
    # doing so could overwrite edits made after deployment.
    pass
