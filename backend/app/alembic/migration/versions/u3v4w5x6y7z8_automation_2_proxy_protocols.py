"""Bind automation 2 accounts to the verified proxy endpoints.

The two existing proxy rows hold encrypted credentials. This migration never
stores a plaintext password in source control and does nothing on databases
where those rows have not been configured.
"""

import hashlib

from alembic import op
import sqlalchemy as sa


revision = "u3v4w5x6y7z8"
down_revision = "t2u3v4w5x6y7"
branch_labels = None
depends_on = None

AUTOMATION_ID = 2
HOST = "156.246.238.54"
USERNAME = "MgAizbce"


def _fingerprint(scheme: str, port: int) -> str:
    raw = f"{scheme}|{HOST}|{port}|{USERNAME.lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            """
            SELECT id, port, password_enc
            FROM custom_proxies
            WHERE custom_automation_id = :automation_id
              AND host = :host
              AND username = :username
              AND port IN (64240, 64241)
            FOR UPDATE
            """
        ),
        {"automation_id": AUTOMATION_ID, "host": HOST, "username": USERNAME},
    ).mappings().all()
    by_port = {row["port"]: row for row in rows}
    if not by_port:
        return
    if set(by_port) != {64240, 64241} or any(not row["password_enc"] for row in rows):
        raise RuntimeError("Automation 2 proxy endpoints or encrypted credentials are incomplete")

    socks_id = by_port[64241]["id"]
    http_id = by_port[64240]["id"]
    conn.execute(
        sa.text(
            """
            UPDATE custom_proxies
            SET scheme = 'http', fingerprint = :fingerprint, updated_at = now()
            WHERE id = :http_id
            """
        ),
        {"fingerprint": _fingerprint("http", 64240), "http_id": http_id},
    )
    conn.execute(
        sa.text(
            """
            UPDATE pool_accounts
            SET proxy_id = :socks_id,
                proxy_set_ids = jsonb_build_array(CAST(:socks_id AS integer), CAST(:http_id AS integer)),
                proxy_problem = false
            WHERE custom_automation_id = :automation_id
              AND removed_at IS NULL
            """
        ),
        {"socks_id": socks_id, "http_id": http_id, "automation_id": AUTOMATION_ID},
    )
    conn.execute(
        sa.text(
            """
            UPDATE social_accounts AS a
            SET telegram_proxy = jsonb_build_object(
                    'proxy_id', p.id,
                    'scheme', p.scheme,
                    'host', p.host,
                    'port', p.port,
                    'username', p.username,
                    'password_enc', p.password_enc
                ),
                updated_at = now()
            FROM custom_proxies AS p
            WHERE p.id = :socks_id
              AND EXISTS (
                  SELECT 1 FROM pool_accounts AS pa
                  WHERE pa.social_account_id = a.id
                    AND pa.custom_automation_id = :automation_id
                    AND pa.removed_at IS NULL
              )
            """
        ),
        {"socks_id": socks_id, "automation_id": AUTOMATION_ID},
    )


def downgrade() -> None:
    # Previous account assignments are not recoverable without a snapshot.
    pass
