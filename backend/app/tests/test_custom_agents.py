"""Backend tests for /custom mass-automation subsystem."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.alembic.models import (
    AccountClass,
    AccountPool,
    AutomationActionLog,
    ChatDiscoveryTask,
    ChatMessage,
    ChatTarget,
    CustomAdmin,
    CustomAutomation,
    CustomAutomationCredential,
    CustomLead,
    CustomLeadMessage,
    PoolAccount,
    SocialAccount,
)
from app.utils.security import get_password_hash


pytestmark = pytest.mark.asyncio


@pytest.fixture
async def custom_admin(test_session: AsyncSession) -> CustomAdmin:
    admin = CustomAdmin(
        username="test_custom_admin",
        password_hash=get_password_hash("password"),
        is_active=True,
    )
    test_session.add(admin)
    await test_session.commit()
    await test_session.refresh(admin)
    return admin


@pytest.fixture
async def custom_automation(test_session: AsyncSession, custom_admin: CustomAdmin) -> CustomAutomation:
    from app.services.account_pool_service import get_or_create_default_pool
    from app.services.custom.prompt_service import create_default_prompts

    automation = CustomAutomation(
        name="Test Automation",
        client_name="Test Client",
        status="active",
        created_by_admin_id=custom_admin.id,
    )
    test_session.add(automation)
    await test_session.flush()
    await get_or_create_default_pool(test_session, automation.id)
    await create_default_prompts(test_session, automation.id)
    await test_session.commit()
    await test_session.refresh(automation)
    return automation


@pytest.fixture
async def custom_credential(test_session: AsyncSession, custom_automation: CustomAutomation) -> CustomAutomationCredential:
    credential = CustomAutomationCredential(
        custom_automation_id=custom_automation.id,
        username="test_client",
        password_hash=get_password_hash("password"),
        is_active=True,
    )
    test_session.add(credential)
    await test_session.commit()
    await test_session.refresh(credential)
    return credential


@pytest.fixture
async def admin_token(client: AsyncClient, custom_admin: CustomAdmin) -> str:
    response = await client.post("/api/custom/admin/login", json={
        "username": "test_custom_admin",
        "password": "password",
    })
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.fixture
async def client_token(client: AsyncClient, custom_credential: CustomAutomationCredential) -> str:
    response = await client.post("/api/custom/login", json={
        "username": "test_client",
        "password": "password",
    })
    assert response.status_code == 200
    return response.json()["access_token"]


class TestCustomAdmin:
    async def test_admin_login_and_create_automation(self, client: AsyncClient, admin_token: str, custom_automation: CustomAutomation):
        response = await client.get(
            "/api/custom/admin/automations",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["total"] >= 1
        assert any(item["id"] == custom_automation.id for item in data["items"])

    async def test_admin_can_open_automation_dashboard(self, client: AsyncClient, admin_token: str, custom_automation: CustomAutomation):
        response = await client.get(
            f"/api/custom/automations/{custom_automation.id}/dashboard",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert response.status_code == 200
        assert response.json()["automation_id"] == custom_automation.id


class TestCustomClient:
    async def test_client_login(self, client: AsyncClient, client_token: str, custom_automation: CustomAutomation):
        response = await client.get(
            f"/api/custom/automations/{custom_automation.id}/dashboard",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["automation_id"] == custom_automation.id

    async def test_client_cannot_open_errors_feed(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        client_token: str,
        admin_token: str,
    ):
        denied = await client.get(
            f"/api/custom/automations/{custom_automation.id}/errors",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert denied.status_code == 401
        opened = await client.get(
            f"/api/custom/automations/{custom_automation.id}/errors",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert opened.status_code == 200
        assert "items" in opened.json()


class TestDashboardActivity:
    async def test_last_24h_keeps_product_actions_only(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from datetime import datetime, timedelta, timezone

        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.analytics_service import get_automation_dashboard

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000999",
            username="activity_acc",
            display_name="Activity",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock_encrypted_session",
            session_file_path="sessions/activity_acc.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
            )
        )
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for action_type, count in (
            ("profile_update", 4),
            ("discussion", 3),
            ("dmp_outreach", 2),
            ("lead_warmup", 2),
            ("dm", 5),
            ("neurocommenting", 2),
            ("shilling_chat", 1),
            ("shilling_post", 2),
            ("unsubscribe", 1),
        ):
            for _ in range(count):
                test_session.add(
                    AutomationActionLog(
                        custom_automation_id=custom_automation.id,
                        social_account_id=account.id,
                        action_type=action_type,
                        target_id="t",
                        target_type="chat",
                        result="success",
                        payload={},
                        created_at=now - timedelta(hours=1),
                    )
                )
        test_session.add(
            CustomLead(
                custom_automation_id=custom_automation.id,
                source="chat_monitoring",
                contact_type="telegram",
                contact_value="amo_lead",
                status="transferred",
                amocrm_lead_id="777",
                transferred_at=now - timedelta(hours=2),
            )
        )
        await test_session.commit()

        data = await get_automation_dashboard(test_session, custom_automation.id)
        last_24h = data["actions"]["last_24h"]
        assert last_24h == {
            "chat_monitoring": 5,
            "neurocommenting": 2,
            "discussion": 3,
            "shilling": 3,
            "unsubscribe": 1,
            "amocrm_transfer": 1,
        }
        assert "profile_update" not in last_24h


class TestActivityFeed:
    async def test_feed_filters_and_sorts_telegram_blocks(
        self,
        client: AsyncClient,
        client_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from datetime import datetime, timedelta, timezone

        from app.alembic.models import ChatJoinStatus
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000888",
            username="feed_acc",
            display_name="Feed Acc",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock_encrypted_session",
            session_file_path="sessions/feed_acc.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
            )
        )
        chat = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            external_chat_id="-1001",
            title="Канал оффера",
            chat_type="channel",
            mode="monitoring",
            source="manual",
            join_status=ChatJoinStatus.JOINED.value,
            is_active=True,
        )
        test_session.add(chat)
        await test_session.flush()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="neurocommenting",
                target_id=f"{chat.id}:11",
                target_type="chat_post",
                result="success",
                payload={"chat_target_id": chat.id, "post_id": 11, "post_text": "Новый пост", "text": "Круто"},
                created_at=now - timedelta(hours=3),
            )
        )
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="shilling_chat",
                target_id=str(chat.id),
                target_type="chat",
                result="success",
                payload={
                    "chat_target_id": chat.id,
                    "setup": "А чем вы пользуетесь?",
                    "reply": "Мы на этом сервисе",
                    "setup_account_id": account.id,
                    "reply_account_id": account.id,
                },
                created_at=now - timedelta(hours=2),
            )
        )
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="shilling_chat",
                target_id=f"{chat.id}:skip",
                target_type="chat",
                result="success",
                payload={"reason": "daily_probability"},
                created_at=now - timedelta(hours=2),
            )
        )
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="discussion",
                target_id=f"{chat.id}:5",
                target_type="chat_thread",
                result="success",
                payload={"chat_target_id": chat.id, "source_text": "Кто пробовал?", "text": "Мы пробовали"},
                created_at=now - timedelta(hours=1),
            )
        )
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="profile_update",
                target_id=f"account:{account.id}",
                target_type="account",
                result="success",
                payload={"bio": "x"},
                created_at=now,
            )
        )
        chat_message = ChatMessage(
            custom_automation_id=custom_automation.id,
            chat_target_id=chat.id,
            external_message_id="77",
            external_chat_id="-1001",
            sender_name="Иван",
            sender_username="ivan",
            text="Нужен расчёт поставки",
            sent_at=now - timedelta(minutes=40),
            is_processed=True,
            matched_intent="lead",
        )
        test_session.add(chat_message)
        await test_session.flush()
        intercept = CustomLead(
            custom_automation_id=custom_automation.id,
            source="chat_monitoring",
            contact_type="telegram",
            contact_value="ivan",
            full_name="Иван",
            chat_message_id=chat_message.id,
            assigned_account_id=account.id,
            status="warming",
            created_at=now - timedelta(minutes=39),
            last_message_at=now - timedelta(minutes=38),
        )
        dmp_lead = CustomLead(
            custom_automation_id=custom_automation.id,
            source="dmp_one",
            contact_type="telegram",
            contact_value="dmp_user",
            full_name="DMP Лид",
            company="ООО Ромашка",
            status="warming",
            created_at=now - timedelta(minutes=10),
            last_message_at=now - timedelta(minutes=9),
        )
        test_session.add_all([intercept, dmp_lead])
        await test_session.flush()
        test_session.add_all([
            CustomLeadMessage(
                custom_lead_id=intercept.id,
                direction="incoming",
                text="Нужен расчёт поставки",
                sent_at=now - timedelta(minutes=40),
            ),
            CustomLeadMessage(
                custom_lead_id=intercept.id,
                social_account_id=account.id,
                direction="outgoing",
                text="Напишите объём, посчитаем",
                sent_at=now - timedelta(minutes=38),
            ),
            CustomLeadMessage(
                custom_lead_id=dmp_lead.id,
                social_account_id=account.id,
                direction="outgoing",
                text="Привет, это по вашей заявке",
                sent_at=now - timedelta(minutes=9),
            ),
        ])
        await test_session.commit()

        headers = {"Authorization": f"Bearer {client_token}"}
        all_resp = await client.get(
            f"/api/custom/automations/{custom_automation.id}/activity",
            headers=headers,
        )
        assert all_resp.status_code == 200, all_resp.text
        payload = all_resp.json()
        types = [item["activity_type"] for item in payload["items"]]
        assert payload["total"] == 5
        assert "profile_update" not in types
        assert set(types) == {"neurocommenting", "shilling", "discussion", "chat_monitoring", "dmp"}
        assert types[0] == "dmp"

        neuro = await client.get(
            f"/api/custom/automations/{custom_automation.id}/activity",
            params={"activity_type": "neurocommenting"},
            headers=headers,
        )
        assert neuro.status_code == 200
        neuro_items = neuro.json()["items"]
        assert len(neuro_items) == 1
        assert neuro_items[0]["comment"] == "Круто"
        assert neuro_items[0]["post_text"] == "Новый пост"
        assert neuro_items[0]["chat"]["title"] == "Канал оффера"

        oldest = await client.get(
            f"/api/custom/automations/{custom_automation.id}/activity",
            params={"sort": "oldest"},
            headers=headers,
        )
        assert oldest.json()["items"][0]["activity_type"] == "neurocommenting"

        intercept_resp = await client.get(
            f"/api/custom/automations/{custom_automation.id}/activity",
            params={"activity_type": "chat_monitoring"},
            headers=headers,
        )
        intercept_item = intercept_resp.json()["items"][0]
        assert intercept_item["user_message"] == "Нужен расчёт поставки"
        assert intercept_item["dm_reply"] == "Напишите объём, посчитаем"
        assert len(intercept_item["messages"]) == 2


class TestAccountPoolAndRotation:
    async def test_pool_created_with_automation(self, test_session: AsyncSession, custom_automation: CustomAutomation):
        pool = await test_session.scalar(
            select(AccountPool).where(
                AccountPool.custom_automation_id == custom_automation.id,
                AccountPool.is_default.is_(True),
            )
        )
        assert pool is not None

    async def test_add_account_and_select_for_action(self, test_session: AsyncSession, custom_automation: CustomAutomation):
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class
        from app.services.custom.rotation_service import select_account_for_action

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000000",
            username="test_account",
            display_name="Test Account",
            account_class=AccountClass.TRUSTED.value,
            risk_score=0.1,
            trust_score=0.9,
            activity_score=50.0,
            encrypted_session="mock_encrypted_session",
            session_file_path="sessions/test_account.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        pool_account = PoolAccount(
            account_pool_id=pool.id,
            social_account_id=account.id,
            assigned_class=AccountClass.TRUSTED.value,
            custom_automation_id=custom_automation.id,
            roles=default_roles_for_class(AccountClass.TRUSTED.value),
        )
        test_session.add(pool_account)
        await test_session.commit()

        selected = await select_account_for_action(test_session, custom_automation.id, "dm")
        assert selected is not None
        assert selected.id == account.id
        assert selected.daily_messages_sent == 0

    async def test_quota_counts_only_successful_sends(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class
        from app.services.custom.rotation_service import record_successful_send, select_account_for_action

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000099",
            username="quota_account",
            display_name="Quota Account",
            account_class=AccountClass.ONE_DAY.value,
            risk_score=0.1,
            trust_score=0.9,
            activity_score=50.0,
            encrypted_session="mock_encrypted_session",
            session_file_path="sessions/quota_account.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
                roles=default_roles_for_class(AccountClass.ONE_DAY.value),
            )
        )
        await test_session.commit()

        selected = await select_account_for_action(test_session, custom_automation.id, "commenting")
        assert selected is not None
        assert selected.daily_messages_sent == 0
        await record_successful_send(test_session, selected)
        await test_session.commit()
        await test_session.refresh(selected)
        assert selected.daily_messages_sent == 1


class TestLeadLifecycle:
    async def test_create_lead_and_transfer_to_manager(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        custom_automation.lead_manager_contact = "manager@example.com"
        custom_automation.is_amocrm_enabled = False
        await test_session.commit()

        lead = CustomLead(
            custom_automation_id=custom_automation.id,
            source="chat_monitoring",
            contact_type="telegram",
            contact_value="testlead",
            full_name="Test Lead",
            status="qualified",
        )
        test_session.add(lead)
        await test_session.commit()
        await test_session.refresh(lead)

        with patch("app.services.custom.lead_delivery_service._send_email", new=AsyncMock(return_value=True)) as mock_email:
            response = await client.post(
                f"/api/custom/automations/{custom_automation.id}/leads/{lead.id}/transfer",
                headers={"Authorization": f"Bearer {client_token}"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "transferred"
            assert data["reason"] == "email"
            assert mock_email.called

        refreshed = await test_session.get(CustomLead, lead.id)
        await test_session.refresh(refreshed)
        assert refreshed.status == "transferred"


class TestChatDiscovery:
    async def test_create_and_approve_discovery_task(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        task = ChatDiscoveryTask(
            custom_automation_id=custom_automation.id,
            query="SEO optimization",
            status="awaiting_approval",
            mode="monitoring",
            max_chats=10,
            require_approval=True,
            relevance_threshold=0.6,
            found_chats=[
                {
                    "id": "123456",
                    "title": "SEO Chat",
                    "description": "Chat about SEO",
                    "username": "seochat",
                    "chat_type": "chat",
                    "participants_count": 100,
                    "score": 0.85,
                    "relevant": True,
                },
            ],
        )
        test_session.add(task)
        await test_session.commit()
        await test_session.refresh(task)

        response = await client.post(
            f"/api/custom/automations/{custom_automation.id}/chats/discovery/{task.id}/approve",
            json={"indices": [0]},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["created"] == 1

        chat_target = await test_session.scalar(
            select(ChatTarget).where(ChatTarget.discovery_task_id == task.id)
        )
        assert chat_target is not None
        assert chat_target.title == "SEO Chat"

    async def test_discovery_prompt_created(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        with patch("app.services.custom.chat_discovery_service._search_telegram", new=AsyncMock(return_value=[])):
            response = await client.post(
                f"/api/custom/automations/{custom_automation.id}/chats/discovery",
                json={"query": "marketing", "mode": "monitoring", "max_chats": 5, "require_approval": True},
                headers={"Authorization": f"Bearer {client_token}"},
            )
            assert response.status_code == 201
            data = response.json()
            assert data["query"] == "marketing"


class TestSettings:
    async def test_update_settings_and_get_warnings(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        response = await client.patch(
            f"/api/custom/automations/{custom_automation.id}/settings",
            json={
                "is_chat_monitoring_enabled": True,
                "lead_manager_contact": "@manager",
                "work_hour_start": 9,
                "work_hour_end": 19,
                "work_weekdays": [0, 1, 2, 3, 4, 5],
            },
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["is_chat_monitoring_enabled"] is True
        assert data["work_hour_start"] == 9
        assert data["work_hour_end"] == 19
        assert data["work_weekdays"] == [0, 1, 2, 3, 4, 5]
        assert "warnings" in data
        assert any("перехват" in warning.lower() for warning in data["warnings"])


class TestChatImportAndDedup:
    async def test_import_chats_from_csv(self, test_session: AsyncSession, custom_automation: CustomAutomation):
        from app.services.custom.chat_import_service import import_chats_from_file

        csv_content = (
            "invite_link,title\n"
            "https://t.me/seo_chat,SEO Chat\n"
            "https://t.me/fulfillment,Fulfillment\n"
        ).encode("utf-8")
        job = await import_chats_from_file(
            test_session,
            automation_id=custom_automation.id,
            filename="chats.csv",
            content=csv_content,
        )
        assert job.processed_rows == 2
        chats = (
            await test_session.execute(
                select(ChatTarget).where(ChatTarget.custom_automation_id == custom_automation.id)
            )
        ).scalars().all()
        assert len(chats) == 2
        from app.services.custom.chat_folder_service import delete_folder, list_folders

        folders = await list_folders(test_session, custom_automation.id)
        assert len(folders) == 1
        folder, count = folders[0]
        assert folder.name == "chats"
        assert count == 2
        assert all(chat.folder_id == folder.id for chat in chats)
        assert all(chat.join_status == "pending" for chat in chats)

        deleted = await delete_folder(test_session, custom_automation.id, folder.id)
        assert deleted is True
        left = (
            await test_session.execute(
                select(func.count(ChatTarget.id)).where(ChatTarget.custom_automation_id == custom_automation.id)
            )
        ).scalar_one()
        assert left == 0

    async def test_import_dedup_and_russian_excel(self, test_session: AsyncSession, custom_automation: CustomAutomation):
        import io

        import openpyxl

        from app.alembic.models import ChatImportJob
        from app.services.custom.chat_import_service import import_chats_from_file, parse_members_count, parse_relative_activity

        assert parse_members_count(562514) == 562514
        assert parse_members_count(526221431013646) is None
        assert parse_members_count("17 000") == 17000
        activity = parse_relative_activity("5 часов")
        assert activity is not None

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Telegram"
        ws.append(["Название", "Ссылка", "Тип", "Участники", "Активность", "Ключ"])
        long_title = "К" * 400
        ws.append(["Канал А", "https://t.me/insta_aaa", "channel", 1200, "5 часов", "Инстаграм"])
        ws.append(["Дубль в файле", "https://t.me/insta_aaa", "channel", 1200, "1 час", "Инстаграм"])
        ws.append(["Мусор участники", "https://t.me/insta_bbb", "channel", 526221431013646, "2 дня", "Инстаграм"])
        ws.append([long_title, "https://t.me/insta_ccc", "channel", 500, "", "Инстаграм"])
        buf = io.BytesIO()
        wb.save(buf)

        job = await import_chats_from_file(
            test_session,
            automation_id=custom_automation.id,
            filename="Инстаграм.xlsx",
            content=buf.getvalue(),
        )
        assert job.processed_rows == 3
        assert job.duplicate_rows == 1
        chats = (
            await test_session.execute(
                select(ChatTarget).where(ChatTarget.custom_automation_id == custom_automation.id)
            )
        ).scalars().all()
        by_link = {chat.invite_link: chat for chat in chats}
        assert by_link["https://t.me/insta_aaa"].members_count == 1200
        assert by_link["https://t.me/insta_aaa"].last_activity_at is not None
        assert by_link["https://t.me/insta_bbb"].members_count is None
        assert len(by_link["https://t.me/insta_ccc"].title or "") == 255

        job2 = await import_chats_from_file(
            test_session,
            automation_id=custom_automation.id,
            filename="Инстаграм.xlsx",
            content=buf.getvalue(),
        )
        assert job2.processed_rows == 0
        assert job2.duplicate_rows == 4
        again = (
            await test_session.execute(
                select(func.count(ChatTarget.id)).where(ChatTarget.custom_automation_id == custom_automation.id)
            )
        ).scalar_one()
        assert again == 3
        from app.services.custom.chat_folder_service import list_folders

        folders = await list_folders(test_session, custom_automation.id)
        assert folders[0][0].name == "Инстаграм"
        assert folders[0][1] == 3
        jobs = (
            await test_session.execute(
                select(ChatImportJob).where(ChatImportJob.custom_automation_id == custom_automation.id)
            )
        ).scalars().all()
        assert jobs

    async def test_instagram_xlsx_does_not_crash(self, test_session: AsyncSession, custom_automation: CustomAutomation):
        from pathlib import Path

        from app.services.custom.chat_import_service import import_chats_from_file

        xlsx = Path(__file__).resolve().parents[3] / "Инстаграм.xlsx"
        if not xlsx.exists():
            pytest.skip("sample workbook missing")
        job = await import_chats_from_file(
            test_session,
            automation_id=custom_automation.id,
            filename=xlsx.name,
            content=xlsx.read_bytes(),
        )
        assert job.processed_rows > 800
        assert job.error_rows == 0
        chats = (
            await test_session.execute(
                select(ChatTarget).where(ChatTarget.custom_automation_id == custom_automation.id)
            )
        ).scalars().all()
        assert all(len(chat.title or "") <= 255 for chat in chats)
        assert all((chat.invite_link or "")[:512] == (chat.invite_link or "") for chat in chats)
        huge = [chat for chat in chats if chat.members_count and chat.members_count > 50_000_000]
        assert huge == []

    async def test_message_dedup(self, test_session: AsyncSession, custom_automation: CustomAutomation):
        from app.services.custom.chat_monitoring_service import save_chat_message

        chat = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            external_chat_id="111",
            title="Test",
            mode="monitoring",
            source="manual",
            join_status="joined",
            is_active=True,
        )
        test_session.add(chat)
        await test_session.commit()
        await test_session.refresh(chat)

        payload = {
            "external_message_id": "42",
            "external_chat_id": "111",
            "sender_id": "99",
            "sender_username": "lead",
            "sender_name": "Lead",
            "text": "Кто делает SEO?",
            "sent_at": None,
        }
        from datetime import datetime, timezone
        payload["sent_at"] = datetime.now(timezone.utc).replace(tzinfo=None)

        first = await save_chat_message(test_session, chat, payload)
        second = await save_chat_message(test_session, chat, payload)
        assert first is not None
        assert first.is_duplicate is False
        assert second is not None
        assert second.id == first.id
        assert second.is_duplicate is False
        count = await test_session.scalar(
            select(func.count()).select_from(ChatMessage).where(ChatMessage.chat_target_id == chat.id)
        )
        assert count == 1

    async def test_save_chat_message_strips_aware_sent_at(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from datetime import datetime, timezone

        from app.services.custom.chat_monitoring_service import save_chat_message

        chat = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            external_chat_id="4455194609",
            title="SEO test",
            mode="monitoring",
            source="manual",
            join_status="joined",
            is_active=True,
        )
        test_session.add(chat)
        await test_session.commit()
        await test_session.refresh(chat)

        aware = datetime(2026, 9, 5, 18, 3, 48, tzinfo=timezone.utc)
        saved = await save_chat_message(
            test_session,
            chat,
            {
                "external_message_id": "40",
                "external_chat_id": "4455194609",
                "sender_id": "1495914201",
                "sender_username": "fakerebellious",
                "sender_name": "Contact",
                "text": "Нужно настроить сео и продвижения в поисковой выдаче, кто может?",
                "sent_at": aware,
            },
        )
        assert saved is not None
        assert saved.sent_at is not None
        assert saved.sent_at.tzinfo is None
        assert saved.sent_at == datetime(2026, 9, 5, 18, 3, 48)

    async def test_dedup_keys_match_username_variants(self):
        from app.services.custom.chat_target_dedup import dedup_keys

        a = dedup_keys("https://t.me/seo_chat", None)
        b = dedup_keys("https://t.me/seo_chat/", None)
        assert a & b

    async def test_import_skips_existing_username_alias(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.custom.chat_import_service import import_chats_from_file

        test_session.add(
            ChatTarget(
                custom_automation_id=custom_automation.id,
                provider="telegram",
                invite_link="https://t.me/seo_chat",
                title="SEO Chat",
                mode="monitoring",
                source="manual",
                join_status="pending",
                is_active=True,
            )
        )
        await test_session.commit()

        csv_content = (
            "invite_link,title\n"
            "https://t.me/seo_chat/,Duplicate title\n"
            "https://t.me/new_chat,New Chat\n"
        ).encode("utf-8")
        job = await import_chats_from_file(
            test_session,
            automation_id=custom_automation.id,
            filename="chats.csv",
            content=csv_content,
        )
        assert job.processed_rows == 1
        assert job.duplicate_rows == 1
        total = await test_session.scalar(
            select(func.count(ChatTarget.id)).where(
                ChatTarget.custom_automation_id == custom_automation.id
            )
        )
        assert total == 2

    async def test_import_quality_filter_drops_dead_and_tiny(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from datetime import datetime

        from app.services.custom.chat_import_service import (
            import_chats_from_file,
            import_quality_skip_reason,
            parse_import_row,
        )

        now = datetime(2026, 9, 5, 12, 0, 0)
        stale = parse_import_row(
            {"invite_link": "https://t.me/deadchan", "тип": "канал", "участники": 500, "активность": "3 месяца"},
            now=now,
        )
        tiny_channel = parse_import_row(
            {"invite_link": "https://t.me/tinychan", "тип": "канал", "участники": 80, "активность": "1 день"},
            now=now,
        )
        ok_channel = parse_import_row(
            {"invite_link": "https://t.me/okchan", "тип": "канал", "участники": 250, "активность": "5 часов"},
            now=now,
        )
        tiny_chat = parse_import_row(
            {"invite_link": "https://t.me/tinychat", "тип": "чат", "участники": 20, "активность": "1 час"},
            now=now,
        )
        ok_chat = parse_import_row(
            {"invite_link": "https://t.me/okchat", "тип": "чат", "участники": 80, "активность": "10 дней"},
            now=now,
        )
        assert import_quality_skip_reason(stale, now=now)
        assert import_quality_skip_reason(tiny_channel, now=now)
        assert import_quality_skip_reason(ok_channel, now=now) is None
        assert import_quality_skip_reason(tiny_chat, now=now)
        assert import_quality_skip_reason(ok_chat, now=now) is None

        csv_content = (
            "invite_link,type,members,activity\n"
            "https://t.me/deadchan,channel,500,3 месяца\n"
            "https://t.me/tinychan,channel,80,1 день\n"
            "https://t.me/okchan,channel,250,5 часов\n"
            "https://t.me/tinychat,chat,20,1 час\n"
            "https://t.me/okchat,chat,80,10 дней\n"
            "https://t.me/unknownsmall,,20,1 час\n"
        ).encode("utf-8")
        job = await import_chats_from_file(
            test_session,
            automation_id=custom_automation.id,
            filename="pool.csv",
            content=csv_content,
        )
        assert job.processed_rows == 2
        links = {
            chat.invite_link
            for chat in (
                await test_session.execute(
                    select(ChatTarget).where(ChatTarget.custom_automation_id == custom_automation.id)
                )
            ).scalars().all()
        }
        assert links == {"https://t.me/okchan", "https://t.me/okchat"}
        skipped = next(
            (item.get("skipped_rows") for item in (job.error_log or []) if isinstance(item, dict) and item.get("skipped_rows")),
            0,
        )
        assert skipped == 4

    async def test_seo_saas_prompt_catalog_has_marker_and_inbound_dm(self):
        from app.alembic.prompt_data.seo_saas_prompts import PROMPT_MARKER, SEO_SAAS_PROMPTS
        from app.alembic.models import PromptType

        assert PromptType.INBOUND_DM.value in SEO_SAAS_PROMPTS
        assert PROMPT_MARKER in SEO_SAAS_PROMPTS[PromptType.LEAD_QUALIFICATION.value]["content"]
        assert "seo_jarvis:v2" in PROMPT_MARKER
        inbound = SEO_SAAS_PROMPTS[PromptType.INBOUND_DM.value]["content"]
        assert "без продукта и без ссылки" in inbound
        assert "SEO-Джарвис" in SEO_SAAS_PROMPTS[PromptType.DMP_OUTREACH.value]["content"]
        assert "нельзя вставлять URL" in SEO_SAAS_PROMPTS[PromptType.DMP_OUTREACH.value]["content"]


class TestCommentInspect:
    async def _add_account(
        self,
        session: AsyncSession,
        automation: CustomAutomation,
        *,
        account_class: str,
        username: str,
        phone: str,
    ) -> SocialAccount:
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(session, automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number=phone,
            username=username,
            display_name=username,
            account_class=account_class,
            encrypted_session="mock_encrypted_session",
            session_file_path=f"sessions/{username}.session",
            is_active=True,
            is_banned=False,
        )
        session.add(account)
        await session.flush()
        session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=account_class,
                custom_automation_id=automation.id,
            )
        )
        await session.commit()
        await session.refresh(account)
        return account

    async def test_derive_comments_open(self):
        from app.services.custom.chat_inspect_service import derive_comments_open

        assert derive_comments_open(is_broadcast=True, linked_chat_id=123) is True
        assert derive_comments_open(is_broadcast=True, linked_chat_id=None) is False
        assert derive_comments_open(is_broadcast=True, linked_chat_id=123, discussion_send_banned=True) is False
        assert derive_comments_open(is_broadcast=False, linked_chat_id=None, discussion_send_banned=False) is True

    async def test_inspect_assigns_each_chat_once(
        self, test_session: AsyncSession, test_engine, custom_automation: CustomAutomation
    ):
        from unittest.mock import patch

        from sqlalchemy.ext.asyncio import async_sessionmaker

        from app.services.custom.chat_inspect_service import CommentProbe, inspect_chats_comments

        await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="ins_a", phone="+79991110001"
        )
        await self._add_account(
            test_session, custom_automation, account_class=AccountClass.ONE_DAY.value, username="ins_b", phone="+79991110002"
        )
        chats = []
        for idx in range(3):
            chat = ChatTarget(
                custom_automation_id=custom_automation.id,
                provider="telegram",
                invite_link=f"https://t.me/inspect_{idx}",
                title=f"Inspect {idx}",
                chat_type="channel",
                mode="monitoring",
                source="bulk_import",
                join_status="pending",
                is_active=True,
            )
            test_session.add(chat)
            chats.append(chat)
        await test_session.commit()
        seen: list[int] = []

        class _CM:
            async def __aenter__(self):
                return object()

            async def __aexit__(self, *args):
                return False

        async def fake_probe(_client, chat):
            seen.append(chat.id)
            return CommentProbe(comments_open=True, members_count=10)

        factory = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)
        with patch("app.services.custom.chat_inspect_service.TelegramAccountClient.for_account", return_value=_CM()):
            with patch("app.services.custom.chat_inspect_service.probe_comments_readonly", side_effect=fake_probe):
                result = await inspect_chats_comments(
                    custom_automation.id, force=True, session_factory=factory
                )

        assert result["status"] == "completed"
        assert sorted(seen) == sorted(chat.id for chat in chats)
        assert len(seen) == 3


class TestChatCreateAndJoin:
    async def _add_pool_account(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        tmp_path,
        monkeypatch,
    ) -> SocialAccount:
        from app.config import settings
        from app.services.account_pool_service import get_or_create_default_pool

        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        session_rel = "sessions/join_acc.session"
        session_file = tmp_path / session_rel
        session_file.parent.mkdir(parents=True, exist_ok=True)
        session_file.write_bytes(b"session")

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000111",
            username="joinbot",
            display_name="Join Bot",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path=session_rel,
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        await test_session.refresh(account)
        return account

    async def test_create_rejects_bad_link(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        response = await client.post(
            f"/api/custom/automations/{custom_automation.id}/chats",
            json={"invite_link": "https://google.com/x"},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 400

    async def test_create_resolves_title_and_type_from_telegram(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        client_token: str,
        test_session: AsyncSession,
        tmp_path,
        monkeypatch,
    ):
        from app.services.custom.chat_join_service import create_chat_from_link

        await self._add_pool_account(test_session, custom_automation, tmp_path, monkeypatch)

        class FakeChannel:
            id = 555
            title = "SEO Chat"
            broadcast = False
            megagroup = True
            username = "seo_chat"

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get_entity(self, identifier):
                assert identifier in {"seo_chat", "https://t.me/seo_chat"}
                return FakeChannel()

            async def __call__(self, request):
                return FakeChannel()

        fake = FakeClient()
        with patch(
            "app.services.custom.chat_join_service.TelegramAccountClient"
        ) as mock_cls, patch(
            "app.router_custom.automation_router.join_pending_chats",
            new=AsyncMock(),
        ):
            mock_cls.for_account.return_value = fake
            chat = await create_chat_from_link(test_session, custom_automation.id, "@SEO_chat")
            response = await client.post(
                f"/api/custom/automations/{custom_automation.id}/chats",
                json={"invite_link": "t.me/seo_chat"},
                headers={"Authorization": f"Bearer {client_token}"},
            )

        assert chat.title == "SEO Chat"
        assert chat.chat_type == "chat"
        assert chat.invite_link == "https://t.me/seo_chat"
        assert chat.external_chat_id == "-100555"
        assert response.status_code == 400
        assert "уже добавлен" in response.json()["detail"]

    async def test_join_public_channel_and_private_invite(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        tmp_path,
        monkeypatch,
    ):
        from telethon.errors import UserAlreadyParticipantError

        from app.services.custom.chat_join_service import _try_join_chat

        account = await self._add_pool_account(test_session, custom_automation, tmp_path, monkeypatch)

        class FakeChannel:
            def __init__(self, *, chat_id, title, broadcast):
                self.id = chat_id
                self.title = title
                self.broadcast = broadcast
                self.megagroup = not broadcast
                self.username = "news" if broadcast else None

        class FakeClient:
            def __init__(self, entity, already=False):
                self.entity = entity
                self.already = already
                self.calls = []

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get_entity(self, identifier):
                self.calls.append(("get_entity", identifier))
                return self.entity

            async def __call__(self, request):
                name = type(request).__name__
                self.calls.append(name)
                if self.already and name in {"JoinChannelRequest", "ImportChatInviteRequest"}:
                    raise UserAlreadyParticipantError(request=None)
                return self.entity

        channel = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="t.me/news_channel",
            mode="monitoring",
            source="manual",
            join_status="pending",
            is_active=True,
        )
        group = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="+AbCdEfGhIjKl",
            mode="monitoring",
            source="manual",
            join_status="pending",
            is_active=True,
        )
        test_session.add_all([channel, group])
        await test_session.commit()
        await test_session.refresh(channel)
        await test_session.refresh(group)

        public_client = FakeClient(FakeChannel(chat_id=10, title="News", broadcast=True))
        with patch(
            "app.services.custom.chat_join_service.TelegramAccountClient"
        ) as mock_cls:
            mock_cls.for_account.return_value = public_client
            result = await _try_join_chat(test_session, channel, account)
        assert result["status"] == "joined"
        assert channel.title == "News"
        assert channel.chat_type == "channel"
        assert channel.invite_link == "https://t.me/news_channel"
        assert "JoinChannelRequest" in public_client.calls

        private_client = FakeClient(FakeChannel(chat_id=20, title="Leads", broadcast=False), already=True)
        with patch(
            "app.services.custom.chat_join_service.TelegramAccountClient"
        ) as mock_cls:
            mock_cls.for_account.return_value = private_client
            result = await _try_join_chat(test_session, group, account)
        assert result["status"] == "joined"
        assert group.title == "Leads"
        assert group.chat_type == "chat"
        assert group.invite_link == "https://t.me/+AbCdEfGhIjKl"
        assert "ImportChatInviteRequest" in private_client.calls
        assert "CheckChatInviteRequest" in private_client.calls

    async def test_join_linked_discussion_before_comment(self):
        from unittest.mock import patch

        from app.services.custom.chat_join_service import join_linked_discussion

        class Discussion:
            id = 99
            title = "Comments"

        class Channel:
            id = 10
            title = "News"
            broadcast = True
            megagroup = False

        class FullChat:
            linked_chat_id = 99

        class Full:
            full_chat = FullChat()
            chats = [Channel(), Discussion()]

        class FakeClient:
            def __init__(self):
                self.calls = []

            async def __call__(self, request):
                self.calls.append(request)
                if request == "full_req":
                    return Full()
                return Discussion()

            async def get_entity(self, identifier):
                return Discussion()

        client = FakeClient()
        with patch("app.services.custom.chat_join_service.GetFullChannelRequest", return_value="full_req"), patch(
            "app.services.custom.chat_join_service.JoinChannelRequest", return_value="join_req"
        ):
            result = await join_linked_discussion(client, Channel())
        assert result is not None
        assert "full_req" in client.calls
        assert "join_req" in client.calls

    async def test_join_linked_discussion_private_group_still_returns(self):
        from unittest.mock import patch

        from app.services.custom.chat_join_service import join_linked_discussion

        class Discussion:
            id = 99
            title = "Comments"

        class Channel:
            id = 10
            title = "News"
            broadcast = True
            megagroup = False

        class FullChat:
            linked_chat_id = 99

        class Full:
            full_chat = FullChat()
            chats = [Channel(), Discussion()]

        class ChannelPrivateError(Exception):
            pass

        class FakeClient:
            def __init__(self):
                self.calls = []

            async def __call__(self, request):
                self.calls.append(request)
                if request == "full_req":
                    return Full()
                raise ChannelPrivateError(
                    "The channel specified is private (caused by JoinChannelRequest)"
                )

            async def get_entity(self, identifier):
                return Discussion()

        client = FakeClient()
        with patch("app.services.custom.chat_join_service.GetFullChannelRequest", return_value="full_req"), patch(
            "app.services.custom.chat_join_service.JoinChannelRequest", return_value="join_req"
        ):
            result = await join_linked_discussion(client, Channel())
        assert result is not None
        assert result.id == 99


class TestLeadKeywords:
    async def test_normalize_and_match(self):
        from app.services.custom.lead_keywords import matched_lead_keyword, normalize_lead_keywords

        assert normalize_lead_keywords(["SEO", "seo", "  сайт  ", "x", "нужен сайт"]) == [
            "seo",
            "сайт",
            "нужен сайт",
        ]
        assert normalize_lead_keywords("купить, заявка\nсайт") == ["купить", "заявка", "сайт"]
        assert normalize_lead_keywords([]) == []
        assert matched_lead_keyword("Кто делает SEO под ключ?", ["seo"]) == "seo"
        assert matched_lead_keyword("Кто занимается сео продвижением? Нужно было срочно", ["seo"]) == "seo"
        assert matched_lead_keyword("нужен сео специалист", ["сео"]) == "сео"
        assert matched_lead_keyword("Ребята, нужен сайт завтра", ["нужен сайт"]) == "нужен сайт"
        assert matched_lead_keyword("привет как дела", ["seo"]) is None
        assert matched_lead_keyword("сколько стоит индонезия", ["ии"]) is None
        assert matched_lead_keyword("нужно ии для чата", ["ии"]) == "ии"

    async def test_request_heuristic_and_classify_gate(self):
        from app.services.custom.lead_keywords import looks_like_lead_request, should_classify_lead_text

        assert looks_like_lead_request("Мне нужна услуга SEO")
        assert looks_like_lead_request("Кто знает где можно сделать сайт?")
        assert looks_like_lead_request("У меня такая проблема, кто-то сталкивался?")
        assert not looks_like_lead_request("всем привет")
        assert should_classify_lead_text("Кто делает SEO?", [])
        assert should_classify_lead_text("нужен сео специалист", ["seo"])
        assert not should_classify_lead_text("lol kek", ["seo"])
        assert not should_classify_lead_text(
            "Кто знает где можно продвинуть магазин?", ["seo"], require_keyword_match=True
        )
        assert should_classify_lead_text("Подскажите SEO специалиста", ["seo"], require_keyword_match=True)

    async def test_group_listener_skips_channel_posts(self):
        from types import SimpleNamespace

        from app.services.custom.chat_lead_listener import is_group_user_message

        group = SimpleNamespace(
            out=False,
            is_channel=False,
            is_group=True,
            message=SimpleNamespace(out=False, text="Нужен сайт", post=False),
        )
        mega = SimpleNamespace(
            out=False,
            is_channel=True,
            is_group=True,
            message=SimpleNamespace(out=False, text="Кто знает где сделать?", post=False),
        )
        channel = SimpleNamespace(
            out=False,
            is_channel=True,
            is_group=False,
            message=SimpleNamespace(out=False, text="Новый пост", post=True),
        )
        private = SimpleNamespace(
            out=False,
            is_channel=False,
            is_group=False,
            message=SimpleNamespace(out=False, text="Привет", post=False),
        )
        assert is_group_user_message(group) is True
        assert is_group_user_message(mega) is True
        assert is_group_user_message(channel) is False
        assert is_group_user_message(private) is False

    async def _add_message(
        self,
        session: AsyncSession,
        automation: CustomAutomation,
        text: str,
        *,
        external_id: str = "42",
    ) -> ChatMessage:
        from datetime import datetime, timezone

        chat = ChatTarget(
            custom_automation_id=automation.id,
            provider="telegram",
            external_chat_id="111",
            title="Test",
            mode="monitoring",
            source="manual",
            join_status="joined",
            is_active=True,
        )
        session.add(chat)
        await session.commit()
        await session.refresh(chat)
        message = ChatMessage(
            custom_automation_id=automation.id,
            chat_target_id=chat.id,
            external_message_id=external_id,
            external_chat_id="111",
            sender_id="99",
            sender_username="lead",
            sender_name="Lead",
            text=text,
            sent_at=datetime.now(timezone.utc).replace(tzinfo=None),
            dedup_key=f"telegram:111:{external_id}",
            is_processed=False,
            is_duplicate=False,
        )
        session.add(message)
        await session.commit()
        await session.refresh(message)
        return message

    async def test_keyword_miss_skips_llm(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        custom_automation.lead_keywords = ["seo"]
        await test_session.commit()
        message = await self._add_message(test_session, custom_automation, "привет как дела")
        with patch(
            "app.services.custom.chat_monitoring_service._classify_message",
            new=AsyncMock(),
        ) as classify:
            result = await process_unprocessed_messages(test_session, custom_automation.id)
        classify.assert_not_called()
        await test_session.refresh(message)
        assert message.is_processed is True
        assert message.matched_intent == "not_request"
        assert result["leads_created"] == 0

    async def test_strict_keywords_clear_backlog_before_paid_call(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        custom_automation.lead_keywords = ["seo", "сео"]
        custom_automation.module_settings = {
            **(custom_automation.module_settings or {}),
            "chat_monitoring": {"require_keyword_match": True, "keywords": ["seo", "сео"]},
        }
        await test_session.commit()
        target = await self._add_message(
            test_session, custom_automation, "Подскажите SEO специалиста", external_id="seo-hit"
        )
        for number in range(120):
            test_session.add(ChatMessage(
                custom_automation_id=custom_automation.id,
                chat_target_id=target.chat_target_id,
                external_message_id=f"miss-{number}", external_chat_id="111",
                sender_id="99", sender_username="lead", sender_name="Lead",
                text="Кто знает где можно сделать магазин?",
                sent_at=target.sent_at + timedelta(seconds=number + 1),
                dedup_key=f"telegram:111:miss-{number}",
                is_processed=False, is_duplicate=False,
            ))
        await test_session.commit()
        with patch(
            "app.services.custom.chat_monitoring_service._classify_message",
            new=AsyncMock(return_value={"is_lead": False, "confidence": 0.1}),
        ) as classify:
            await process_unprocessed_messages(test_session, custom_automation.id)
        classify.assert_awaited_once()
        assert "SEO" in classify.await_args.args[2]
        assert await test_session.scalar(
            select(func.count(ChatMessage.id)).where(
                ChatMessage.custom_automation_id == custom_automation.id,
                ChatMessage.matched_intent == "not_request",
            )
        ) == 120

    async def test_empty_keywords_still_classify_request(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        message = await self._add_message(test_session, custom_automation, "Кто делает SEO?")
        with patch(
            "app.services.custom.chat_monitoring_service._classify_message",
            new=AsyncMock(
                return_value={
                    "is_lead": False,
                    "confidence": 0.1,
                    "reason": "no",
                    "contact_type": "telegram",
                    "contact_value": "",
                }
            ),
        ) as classify:
            await process_unprocessed_messages(test_session, custom_automation.id)
        classify.assert_called_once()
        await test_session.refresh(message)
        assert message.matched_intent == "not_lead"

    async def test_greeting_without_request_skips_llm(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        message = await self._add_message(test_session, custom_automation, "всем привет")
        with patch(
            "app.services.custom.chat_monitoring_service._classify_message",
            new=AsyncMock(),
        ) as classify:
            await process_unprocessed_messages(test_session, custom_automation.id)
        classify.assert_not_called()
        await test_session.refresh(message)
        assert message.matched_intent == "not_request"

    async def test_indirect_request_without_keyword_calls_llm(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        custom_automation.lead_keywords = ["seo"]
        await test_session.commit()
        message = await self._add_message(
            test_session, custom_automation, "Кто знает где можно продвинуть магазин? Кто-то сталкивался?"
        )
        with patch(
            "app.services.custom.chat_monitoring_service._classify_message",
            new=AsyncMock(
                return_value={
                    "is_lead": False,
                    "confidence": 0.2,
                    "reason": "no",
                    "contact_type": "telegram",
                    "contact_value": "",
                }
            ),
        ) as classify:
            await process_unprocessed_messages(test_session, custom_automation.id)
        classify.assert_called_once()
        await test_session.refresh(message)
        assert message.matched_intent == "not_lead"

    async def test_keyword_hit_calls_classify(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        custom_automation.lead_keywords = ["seo"]
        await test_session.commit()
        message = await self._add_message(test_session, custom_automation, "Кто делает SEO?")
        with patch(
            "app.services.custom.chat_monitoring_service._classify_message",
            new=AsyncMock(
                return_value={
                    "is_lead": False,
                    "confidence": 0.1,
                    "reason": "no",
                    "contact_type": "telegram",
                    "contact_value": "",
                }
            ),
        ) as classify:
            await process_unprocessed_messages(test_session, custom_automation.id)
        classify.assert_called_once()
        await test_session.refresh(message)
        assert message.is_processed is True
        assert message.matched_intent == "not_lead"

    async def test_classify_renders_seo_json_prompt_without_keyerror(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from sqlalchemy import select

        from app.alembic.models import CustomPrompt, PromptType
        from app.alembic.prompt_data.seo_saas_prompts import SEO_SAAS_PROMPTS
        from app.services.custom.chat_monitoring_service import _classify_message

        custom_automation.solution_kind = "seo_saas"
        prompt = await test_session.scalar(
            select(CustomPrompt).where(
                CustomPrompt.custom_automation_id == custom_automation.id,
                CustomPrompt.prompt_type == PromptType.CHAT_MONITORING_TRIGGER.value,
            )
        )
        assert prompt is not None
        prompt.content = SEO_SAAS_PROMPTS["chat_monitoring_trigger"]["content"]
        await test_session.commit()

        fake = MagicMock()
        fake.choices = [MagicMock(message=MagicMock(content='{"is_lead": true, "confidence": 0.9, "reason": "seo", "contact_type": "telegram", "contact_value": ""}'))]
        with patch(
            "app.services.custom.chat_monitoring_service.ai_client.chat.completions.create",
            new=AsyncMock(return_value=fake),
        ) as create:
            result = await _classify_message(
                test_session,
                custom_automation.id,
                "Нужно настроить сео и продвижения в поисковой выдаче, кто может?",
            )
        create.assert_awaited_once()
        prompt = create.await_args.kwargs["messages"][0]["content"]
        assert "Нужно настроить сео" in prompt
        assert '"is_lead"' in prompt
        assert result["is_lead"] is True
        assert result["confidence"] == 0.9

    async def test_process_survives_classify_exception_without_greenlet_crash(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        custom_automation.lead_keywords = ["seo"]
        await test_session.commit()
        message = await self._add_message(test_session, custom_automation, "Кто делает SEO?")
        with patch(
            "app.services.custom.chat_monitoring_service._classify_message",
            new=AsyncMock(side_effect=RuntimeError("boom")),
        ):
            result = await process_unprocessed_messages(test_session, custom_automation.id)
        assert result["errors"] == 1
        await test_session.refresh(message)
        assert message.is_processed is False

    async def test_provider_error_does_not_mark_not_lead_or_scan_the_tail(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        custom_automation.lead_keywords = ["seo"]
        await test_session.commit()
        first = await self._add_message(
            test_session, custom_automation, "Кто делает SEO?", external_id="p402-1"
        )
        second = await self._add_message(
            test_session, custom_automation, "Нужен SEO сервис", external_id="p402-2"
        )
        automation_id = custom_automation.id
        await test_session.commit()
        calls = {"n": 0}

        async def boom(*args, **kwargs):
            calls["n"] += 1
            err = RuntimeError("Error code: 402 - Insufficient Balance")
            err.status_code = 402
            raise err

        with patch(
            "app.services.custom.chat_monitoring_service.ai_client.chat.completions.create",
            new=boom,
        ):
            result = await process_unprocessed_messages(test_session, automation_id)
            assert result["paused_reason"] == "llm_provider_unavailable"
            result = await process_unprocessed_messages(test_session, automation_id)
            assert result["paused_reason"] == "llm_provider_cooldown"

        assert calls["n"] == 1
        await test_session.refresh(first)
        await test_session.refresh(second)
        assert first.is_processed is False
        assert first.matched_intent is None
        assert first.trigger_confidence is None
        assert second.is_processed is False
        assert second.matched_intent is None

    async def test_model_words_timeout_quota_auth_do_not_stop_the_pass(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        custom_automation.lead_keywords = ["seo"]
        await test_session.commit()
        first = await self._add_message(
            test_session, custom_automation, "Кто делает SEO?", external_id="words-1"
        )
        second = await self._add_message(
            test_session, custom_automation, "Нужен SEO сервис", external_id="words-2"
        )
        calls = {"n": 0}

        async def bad(*args, **kwargs):
            calls["n"] += 1
            raise RuntimeError("timeout quota authentication connection error")

        with patch(
            "app.services.custom.chat_monitoring_service.ai_client.chat.completions.create",
            new=bad,
        ):
            await process_unprocessed_messages(test_session, custom_automation.id)

        assert calls["n"] == 2
        await test_session.refresh(first)
        await test_session.refresh(second)
        assert first.is_processed is True
        assert first.matched_intent == "not_lead"
        assert second.is_processed is True
        assert second.matched_intent == "not_lead"

    async def test_plain_model_failure_still_marks_not_lead_and_continues(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        custom_automation.lead_keywords = ["seo"]
        await test_session.commit()
        first = await self._add_message(
            test_session, custom_automation, "Кто делает SEO?", external_id="plain-1"
        )
        second = await self._add_message(
            test_session, custom_automation, "Нужен SEO сервис", external_id="plain-2"
        )
        calls = {"n": 0}

        async def bad(*args, **kwargs):
            calls["n"] += 1
            raise RuntimeError("model returned prose")

        with patch(
            "app.services.custom.chat_monitoring_service.ai_client.chat.completions.create",
            new=bad,
        ):
            await process_unprocessed_messages(test_session, custom_automation.id)

        assert calls["n"] == 2
        await test_session.refresh(first)
        await test_session.refresh(second)
        assert first.is_processed is True
        assert first.matched_intent == "not_lead"
        assert second.is_processed is True
        assert second.matched_intent == "not_lead"

    async def test_listener_enqueues_without_invoking_the_classifier(
        self, test_engine, test_session: AsyncSession, custom_automation: CustomAutomation, monkeypatch
    ):
        from sqlalchemy.ext.asyncio import async_sessionmaker
        from app.services.custom import chat_lead_listener as listener, chat_monitoring_service as monitor

        custom_automation.is_chat_monitoring_enabled = True
        original = await self._add_message(test_session, custom_automation, "Нужен SEO")
        chat = await test_session.get(ChatTarget, original.chat_target_id)
        classify = AsyncMock()
        monkeypatch.setattr(listener, "async_session_maker", async_sessionmaker(test_engine, expire_on_commit=False))
        monkeypatch.setattr(monitor, "process_unprocessed_messages", classify)
        for _ in range(2):
            assert await listener.handle_listened_group_message(
                automation_id=custom_automation.id, account_id=1, chat_id=int(chat.external_chat_id),
                username=None, message_id="new-event", text="Нужен SEO", sent_at=datetime.now(timezone.utc),
                sender_id=99, sender_username=None, sender_name=None,
            ) == {"status": "saved"}
        classify.assert_not_awaited()
        assert await test_session.scalar(
            select(func.count(ChatMessage.id)).where(ChatMessage.external_message_id == "new-event")
        ) == 1

    async def test_old_unclassified_rows_are_saved_but_not_sent_to_deepseek(
        self, test_session: AsyncSession, custom_automation: CustomAutomation, monkeypatch
    ):
        from app.services.custom import chat_monitoring_service as monitor

        old = await self._add_message(test_session, custom_automation, "Нужен SEO", external_id="old")
        old.sent_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=7)
        await test_session.commit()
        classify = AsyncMock()
        monkeypatch.setattr(monitor, "_classify_message", classify)
        await monitor.process_unprocessed_messages(test_session, custom_automation.id)
        classify.assert_not_awaited()
        await test_session.refresh(old)
        assert old.text == "Нужен SEO"
        assert old.is_processed and old.matched_intent == "expired"

    async def test_provider_budget_covers_classification_and_response_across_sessions(
        self, test_session: AsyncSession, verify_session: AsyncSession, custom_automation: CustomAutomation, monkeypatch
    ):
        from types import SimpleNamespace
        from app.services.custom import chat_monitoring_service as monitor

        monkeypatch.setattr(monitor.settings, "CUSTOM_MONITOR_LLM_REQUESTS_PER_DAY", 2)
        monkeypatch.setattr(monitor, "_HOURLY_LLM_REQUEST_LIMIT", 1)
        now = datetime(2026, 12, 2, 9, 0)
        monkeypatch.setattr(monitor, "_utc_now", lambda: now)
        reply = SimpleNamespace(message=SimpleNamespace(content='{"is_lead": false, "message": "OK"}'))
        create = AsyncMock(return_value=SimpleNamespace(choices=[reply]))
        monkeypatch.setattr(monitor.ai_client.chat.completions, "create", create)
        automation_id = custom_automation.id

        await monitor._classify_message(test_session, automation_id, "Нужен SEO")
        with pytest.raises(monitor.ProviderOutage, match="llm_hourly_limit_reached"):
            await monitor._generate_response(verify_session, automation_id, "Нужен SEO")
        await verify_session.rollback()
        now += timedelta(hours=1)
        assert await monitor._generate_response(verify_session, automation_id, "Нужен SEO") == "OK"
        with pytest.raises(monitor.ProviderOutage, match="llm_limit_reached"):
            await monitor._classify_message(test_session, automation_id, "Нужен SEO")
        assert create.await_count == 2
        assert monitor.ai_client.max_retries == 0

    async def test_scheduled_and_manual_runs_share_the_same_queue_lease(
        self, test_engine, test_session: AsyncSession, custom_automation: CustomAutomation, monkeypatch
    ):
        import asyncio
        from sqlalchemy.ext.asyncio import async_sessionmaker
        from app.alembic import database
        from app.services.custom import chat_monitoring_service as monitor

        custom_automation.is_chat_monitoring_enabled = True
        await test_session.commit()
        automation_id = custom_automation.id
        entered = asyncio.Event()
        finish = asyncio.Event()

        async def process(*args, **kwargs):
            entered.set()
            await finish.wait()
            return {"processed": 0}

        monkeypatch.setattr(database, "async_session_maker", async_sessionmaker(test_engine, expire_on_commit=False))
        monkeypatch.setattr(monitor, "process_unprocessed_messages", process)
        monkeypatch.setattr(monitor, "list_monitor_chats", AsyncMock(return_value=[]))
        first = asyncio.create_task(monitor.scan_chats_and_process(automation_id))
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            assert await monitor.scan_chats_and_process(automation_id) == {
                "status": "skipped", "reason": "already_processing"
            }
        finally:
            finish.set()
            await first
        assert (await monitor.scan_chats_and_process(automation_id))["processed"] == 0

    async def test_slow_chat_scan_does_not_hang_the_monitor(
        self, test_engine, test_session: AsyncSession, custom_automation: CustomAutomation, monkeypatch
    ):
        import asyncio
        from sqlalchemy.ext.asyncio import async_sessionmaker
        from app.alembic import database
        from app.services.custom import chat_monitoring_service as monitor

        custom_automation.is_chat_monitoring_enabled = True
        message = await self._add_message(test_session, custom_automation, "Нужен SEO")
        chat = await test_session.get(ChatTarget, message.chat_target_id)
        async def slow_fetch(*args, **kwargs):
            await asyncio.sleep(1)
            return []

        monkeypatch.setattr(database, "async_session_maker", async_sessionmaker(test_engine, expire_on_commit=False))
        monkeypatch.setattr(monitor, "process_unprocessed_messages", AsyncMock(return_value={"processed": 0}))
        monkeypatch.setattr(monitor, "list_monitor_chats", AsyncMock(return_value=[chat]))
        monkeypatch.setattr(monitor, "load_own_sender_keys", AsyncMock(return_value=set()))
        monkeypatch.setattr(monitor, "load_shilling_message_ids", AsyncMock(return_value=set()))
        monkeypatch.setattr(monitor, "fetch_messages_for_chat", slow_fetch)
        monkeypatch.setattr(monitor, "_PER_CHAT_SCAN_TIMEOUT_SECONDS", 0.02)

        result = await monitor.scan_chats_and_process(custom_automation.id)
        assert result["chats_scanned"] == 1
        assert result["messages_fetched"] == 0
        await test_session.refresh(custom_automation)
        await test_session.refresh(chat)
        assert custom_automation.chat_monitor_lease_until is None
        assert chat.last_scanned_at is not None

    async def test_night_hours_skip_monitor_requests(
        self, test_engine, test_session: AsyncSession, custom_automation: CustomAutomation, monkeypatch
    ):
        from sqlalchemy.ext.asyncio import async_sessionmaker
        from app.alembic import database
        from app.services.custom import account_pacing, chat_monitoring_service as monitor

        custom_automation.is_chat_monitoring_enabled = True
        await test_session.commit()
        monkeypatch.setattr(database, "async_session_maker", async_sessionmaker(test_engine, expire_on_commit=False))
        monkeypatch.setattr(account_pacing, "farm_overlap_active_hours", lambda **kwargs: False)
        process = AsyncMock()
        monkeypatch.setattr(monitor, "process_unprocessed_messages", process)

        assert await monitor.scan_chats_and_process(custom_automation.id) == {
            "status": "skipped", "reason": "outside_active_hours"
        }
        process.assert_not_awaited()

    async def test_monitor_sees_lab_group_even_if_status_pending(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import AccountChatMembership
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.chat_monitoring_service import list_monitor_chats

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79991112233",
            username="reader",
            account_class=AccountClass.MID.value,
            encrypted_session="enc",
            session_file_path="sessions/reader.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.MID.value,
                custom_automation_id=custom_automation.id,
                roles=["lead_intercept"],
            )
        )
        lab = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="https://t.me/rsdai",
            title="Чат Тест",
            chat_type="chat",
            mode="shilling",
            source="test",
            join_status="pending",
            is_active=True,
        )
        channel = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="https://t.me/rsdaitest",
            title="Тест",
            chat_type="channel",
            mode="neurocommenting",
            source="test",
            join_status="joined",
            is_active=True,
        )
        pending_empty = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="https://t.me/emptyjoin",
            title="Empty",
            chat_type="chat",
            mode="monitoring",
            source="manual",
            join_status="pending",
            is_active=True,
        )
        test_session.add_all([lab, channel, pending_empty])
        await test_session.flush()
        test_session.add(
            AccountChatMembership(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                chat_target_id=lab.id,
                join_status="joined",
            )
        )
        await test_session.commit()

        chats = await list_monitor_chats(test_session, custom_automation.id)
        ids = {chat.id for chat in chats}
        assert lab.id in ids
        assert channel.id not in ids
        assert pending_empty.id not in ids

    async def test_keyword_hit_sends_dm_and_creates_lead(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.chat_monitoring_service import process_unprocessed_messages

        custom_automation.lead_keywords = ["seo"]
        custom_automation.is_chat_monitoring_enabled = True
        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79991112234",
            username="interceptor",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="enc",
            session_file_path="sessions/interceptor.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
                roles=["lead_intercept"],
            )
        )
        await test_session.commit()
        message = await self._add_message(
            test_session,
            custom_automation,
            "Кто занимается сео продвижением? Нужно было срочно",
            external_id="77",
        )

        with patch(
            "app.services.custom.chat_monitoring_service._classify_message",
            new=AsyncMock(
                return_value={
                    "is_lead": True,
                    "confidence": 0.9,
                    "reason": "seo request",
                    "contact_type": "telegram",
                    "contact_value": "lead",
                }
            ),
        ), patch(
            "app.services.custom.chat_monitoring_service._generate_response",
            new=AsyncMock(return_value="Могу помочь с SEO, напишите детали."),
        ), patch(
            "app.services.custom.chat_monitoring_service.TelegramAccountClient.for_account",
        ) as client_cm, patch(
            "app.services.custom.human_dm.stable_reply_delay_seconds",
            return_value=0,
        ):
            client = AsyncMock()
            client_cm.return_value.__aenter__.return_value = client
            result = await process_unprocessed_messages(test_session, custom_automation.id)

        assert result["leads_created"] == 1
        assert result["errors"] == 0
        client.human_reply.assert_awaited()
        await test_session.refresh(message)
        assert message.matched_intent == "lead"
        lead = await test_session.scalar(
            select(CustomLead).where(CustomLead.custom_automation_id == custom_automation.id)
        )
        assert lead is not None
        assert lead.source == "chat_monitoring"
        assert lead.contact_value == "lead"

    async def test_settings_roundtrip_and_warning(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        response = await client.patch(
            f"/api/custom/automations/{custom_automation.id}/settings",
            json={"lead_keywords": ["SEO", "seo", "  сайт  ", "x"]},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 200
        assert response.json()["lead_keywords"] == ["seo", "сайт"]

        empty = await client.patch(
            f"/api/custom/automations/{custom_automation.id}/settings",
            json={"is_chat_monitoring_enabled": True, "lead_keywords": []},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert empty.status_code == 200
        warnings = empty.json()["warnings"]
        assert any("чат" in warning.lower() or "аккаунт" in warning.lower() for warning in warnings)


class TestSchedulerContracts:
    async def test_job_factories_accept_automation_id_only(self):
        import inspect
        from app.services.custom.scheduler_manager import CustomAutomationScheduler

        factories = CustomAutomationScheduler._job_factories()
        assert "discovery" in factories
        assert "join" in factories
        assert "session_hygiene" in factories
        assert "intercept_reauth" in factories
        assert "lead_warmup" in factories
        assert "account_sessions" in factories
        assert "account_warmup" not in factories
        assert "test_watch" in factories
        for name, fn in factories.items():
            params = [
                p for p in inspect.signature(fn).parameters.values()
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                and p.default is inspect.Parameter.empty
            ]
            assert len(params) == 1, f"{name} must take only automation_id, got {params}"

    async def test_draft_with_modules_is_runnable(self):
        from types import SimpleNamespace
        from app.services.custom.scheduler_manager import CustomAutomationScheduler

        draft_on = SimpleNamespace(
            is_chat_monitoring_enabled=True,
            is_neurocommenting_enabled=False,
            is_digital_footprint_enabled=False,
            is_dmp_one_enabled=False,
            is_sasha_ai_enabled=False,
            is_amocrm_enabled=False,
            is_shilling_enabled=False,
        )
        draft_off = SimpleNamespace(
            is_chat_monitoring_enabled=False,
            is_neurocommenting_enabled=False,
            is_digital_footprint_enabled=False,
            is_dmp_one_enabled=False,
            is_sasha_ai_enabled=False,
            is_amocrm_enabled=False,
            is_shilling_enabled=False,
        )
        assert CustomAutomationScheduler._has_modules_on(draft_on) is True
        assert CustomAutomationScheduler._has_modules_on(draft_off) is False
        jobs = CustomAutomationScheduler._enabled_jobs(draft_on)
        assert "account_sessions" in jobs
        assert "join" not in jobs
        assert "session_hygiene" in jobs
        assert "monitor" in jobs
        assert "lead_warmup" in jobs
        assert "account_warmup" not in jobs
        assert "idle_browse" not in jobs
        assert "peer_dialog" not in jobs
        assert "test_watch" not in jobs


class TestLeadDeliveryParsing:
    async def test_parse_contact_channels(self):
        from app.services.custom.lead_delivery_service import _parse_contact

        assert _parse_contact("manager@example.com")[0] == "email"
        assert _parse_contact("@manager")[0] == "telegram"
        assert _parse_contact("https://hooks.example.com/lead")[0] == "url"

    async def test_dmp_handoff_comment_and_amocrm_tag(self):
        from app.alembic.models import AmocrmConnection, CustomLead
        from app.services.custom.amocrm_service import build_amocrm_lead_payload
        from app.services.custom.lead_delivery_service import (
            DMP_AMO_TAG,
            HANDOFF_DMP_NO_REPLY,
            HANDOFF_DMP_WARMED,
            amocrm_tags_for_lead,
            dmp_handoff_comment,
        )

        warmed = dmp_handoff_comment(HANDOFF_DMP_WARMED)
        stale = dmp_handoff_comment(HANDOFF_DMP_NO_REPLY)
        assert warmed and "чуть прогрет" in warmed
        assert stale and "не ответил" in stale and "дозвон" in stale

        lead = CustomLead(
            custom_automation_id=1,
            source="dmp_one",
            contact_type="telegram",
            contact_value="leaduser",
        )
        assert amocrm_tags_for_lead(lead) == [DMP_AMO_TAG]
        connection = AmocrmConnection(
            custom_automation_id=1,
            subdomain="company",
            is_active=True,
        )
        payload = build_amocrm_lead_payload(connection, lead, "99", tags=amocrm_tags_for_lead(lead))
        assert payload["_embedded"]["tags"] == [{"name": "DMP"}]


class TestShilling:
    async def _add_account(
        self,
        session: AsyncSession,
        automation: CustomAutomation,
        *,
        account_class: str,
        username: str,
        phone: str,
        roles=None,
    ) -> SocialAccount:
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class

        pool = await get_or_create_default_pool(session, automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number=phone,
            username=username,
            display_name=username,
            account_class=account_class,
            encrypted_session="mock_encrypted_session",
            session_file_path=f"sessions/{username}.session",
            is_active=True,
            is_banned=False,
        )
        session.add(account)
        await session.flush()
        session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=account_class,
                custom_automation_id=automation.id,
                roles=list(roles) if roles is not None else default_roles_for_class(account_class),
            )
        )
        await session.commit()
        await session.refresh(account)
        return account

    async def _add_chat(
        self,
        session: AsyncSession,
        automation: CustomAutomation,
        *,
        mode: str = "shilling",
        chat_type: str = "chat",
    ) -> ChatTarget:
        from app.alembic.models import ChatJoinStatus, ChatMode

        chat = ChatTarget(
            custom_automation_id=automation.id,
            provider="telegram",
            external_chat_id="222",
            title="Shill chat",
            chat_type=chat_type,
            mode=mode or ChatMode.SHILLING.value,
            source="manual",
            join_status=ChatJoinStatus.JOINED.value,
            is_active=True,
        )
        session.add(chat)
        await session.commit()
        await session.refresh(chat)
        return chat

    async def _mark_joined(
        self,
        session: AsyncSession,
        automation: CustomAutomation,
        chat: ChatTarget,
        accounts: list[SocialAccount],
    ) -> None:
        from datetime import datetime, timezone

        from app.alembic.models import AccountChatMembership, ChatJoinStatus, MembershipPurpose

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for account in accounts:
            session.add(
                AccountChatMembership(
                    custom_automation_id=automation.id,
                    social_account_id=account.id,
                    chat_target_id=chat.id,
                    join_status=ChatJoinStatus.JOINED.value,
                    purpose=MembershipPurpose.ACTOR.value,
                    priority=100,
                    joined_at=now,
                    created_at=now,
                    updated_at=now,
                )
            )
        await session.commit()

    async def test_commenting_picks_live_account(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.rotation_service import select_account_for_action

        account = await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.SHILLING.value,
            username="live_pick",
            phone="+79990000001",
        )
        selected = await select_account_for_action(test_session, custom_automation.id, "commenting")
        assert selected is not None
        assert selected.id == account.id

    async def test_select_two_distinct_shilling_accounts(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.rotation_service import select_distinct_accounts_for_action

        first = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="shill_a", phone="+79990000002"
        )
        second = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="shill_b", phone="+79990000003"
        )
        pair = await select_distinct_accounts_for_action(test_session, custom_automation.id, "shilling", count=2)
        assert len(pair) == 2
        assert {pair[0].id, pair[1].id} == {first.id, second.id}
        assert pair[0].id != pair[1].id

    async def test_one_shilling_account_is_not_enough(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.rotation_service import accounts_are_distinct, select_distinct_accounts_for_action
        from app.services.custom.shilling_service import process_shilling_chat

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="lonely", phone="+79990000004"
        )
        assert accounts_are_distinct(account, account) is False
        pair = await select_distinct_accounts_for_action(test_session, custom_automation.id, "shilling", count=2)
        assert pair == []
        chat = await self._add_chat(test_session, custom_automation)
        await self._mark_joined(test_session, custom_automation, chat, [account])
        custom_automation.is_shilling_enabled = True
        await test_session.commit()
        result = await process_shilling_chat(test_session, custom_automation, chat)
        assert result["reason"] == "need_two_accounts"

    async def test_post_engagement_skip_and_mutual_exclusion(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.post_engagement import SKIP, claim_post_engagement, get_post_engagement_claim

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.ONE_DAY.value, username="scanner", phone="+79990000005"
        )
        skipped = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=1,
            post_id=10,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            activate_roll=lambda: 1.0,
        )
        assert skipped == SKIP
        skipped_again = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=1,
            post_id=11,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            activate_roll=lambda: 1.0,
        )
        assert skipped_again == SKIP
        again = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=1,
            post_id=10,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            activate_roll=lambda: 0.0,
            pick=lambda options: "shilling",
        )
        assert again == SKIP

        first = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=1,
            post_id=12,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            activate_roll=lambda: 0.0,
            pick=lambda options: "neurocommenting",
        )
        second = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=1,
            post_id=12,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            activate_roll=lambda: 0.0,
            pick=lambda options: "shilling",
        )
        assert first == "neurocommenting"
        assert second == "neurocommenting"
        claim = await get_post_engagement_claim(test_session, custom_automation.id, 1, 12)
        assert claim is not None
        assert claim.result == "neurocommenting"

    async def test_post_shilling_lab_mode_bypasses_skip_claim(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from unittest.mock import AsyncMock, patch

        from app.services.custom.post_engagement import claim_post_engagement
        from app.services.custom.shilling_service import perform_post_shilling

        account = await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.ONE_DAY.value,
            username="scanner2",
            phone="+79990000015",
        )
        chat = await self._add_chat(test_session, custom_automation, chat_type="channel")
        skipped = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=chat.id,
            post_id=42,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            activate_roll=lambda: 1.0,
        )
        assert skipped == "skip"

        with patch(
            "app.services.custom.shilling_service.perform_shilling_dialogue",
            new=AsyncMock(return_value={"status": "ok"}),
        ):
            blocked = await perform_post_shilling(
                test_session,
                custom_automation,
                chat,
                42,
                post_text="demo",
                lab_mode=False,
            )
            allowed = await perform_post_shilling(
                test_session,
                custom_automation,
                chat,
                42,
                post_text="demo",
                lab_mode=True,
            )
        assert blocked["reason"] == "other_action"
        assert allowed["status"] == "ok"

    async def test_chat_daily_schedule_not_rerolled(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from datetime import datetime, timedelta, timezone
        from zoneinfo import ZoneInfo

        from app.alembic.models import AutomationActionLog
        from app.services.custom.shilling_service import decide_chat_shilling_today

        try:
            moscow = ZoneInfo("Europe/Moscow")
        except Exception:
            moscow = timezone(timedelta(hours=3))
        noon = datetime(2026, 8, 25, 12, 0, tzinfo=moscow)
        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="dice", phone="+79990000006"
        )
        chat = await self._add_chat(test_session, custom_automation)
        first = await decide_chat_shilling_today(
            test_session,
            custom_automation,
            chat,
            account.id,
            now=noon,
        )
        second = await decide_chat_shilling_today(
            test_session,
            custom_automation,
            chat,
            account.id,
            now=noon,
        )
        assert first == second
        assert first in {"wait", "due"}
        logs = (
            await test_session.execute(
                select(func.count()).select_from(AutomationActionLog).where(
                    AutomationActionLog.action_type == "shilling_chat",
                    AutomationActionLog.target_id == str(chat.id),
                )
            )
        ).scalar_one()
        assert logs == 1

    async def test_dialogue_never_uses_one_account(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from unittest.mock import AsyncMock, patch

        from app.services.custom.shilling_service import perform_shilling_dialogue

        a = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="pair_a", phone="+79990000007"
        )
        b = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="pair_b", phone="+79990000008"
        )
        chat = await self._add_chat(test_session, custom_automation)
        await self._mark_joined(test_session, custom_automation, chat, [a, b])

        async def fake_sleep(_seconds):
            return None

        with patch(
            "app.services.custom.shilling_service.generate_shilling_dialogue",
            new=AsyncMock(return_value=("Позиции просели, кто в сео шарит?", "Пользуюсь СЕОДжарвис уже полгода")),
        ), patch(
            "app.services.custom.shilling_service._telegram_ids_distinct",
            new=AsyncMock(return_value=True),
        ), patch(
            "app.services.custom.shilling_service._send_message",
            new=AsyncMock(side_effect=[101, 102]),
        ) as send:
            result = await perform_shilling_dialogue(
                test_session,
                custom_automation,
                chat,
                action_type="shilling_chat",
                target_id=str(chat.id),
                target_type="chat",
                delay_seconds=0,
                sleep=fake_sleep,
            )
        assert result["status"] == "ok"
        assert result["setup_account_id"] != result["reply_account_id"]
        assert {result["setup_account_id"], result["reply_account_id"]} == {a.id, b.id}
        used = {call.args[3].id for call in send.await_args_list}
        assert used == {a.id, b.id}

    async def test_question_role_asks_and_answer_role_replies(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from unittest.mock import AsyncMock, patch

        from app.services.custom.shilling_service import perform_shilling_dialogue

        asker = await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.SHILLING.value,
            username="asks",
            phone="+79990000071",
            roles=["shilling_question"],
        )
        answerer = await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.SHILLING.value,
            username="replies",
            phone="+79990000072",
            roles=["shilling_answer"],
        )
        chat = await self._add_chat(test_session, custom_automation)
        await self._mark_joined(test_session, custom_automation, chat, [asker, answerer])

        async def fake_sleep(_seconds):
            return None

        with patch(
            "app.services.custom.shilling_service.generate_shilling_dialogue",
            new=AsyncMock(return_value=("Это вопрос?", "Это ответ.")),
        ), patch(
            "app.services.custom.shilling_service._telegram_ids_distinct",
            new=AsyncMock(return_value=True),
        ), patch(
            "app.services.custom.shilling_service._send_message",
            new=AsyncMock(side_effect=[201, 202]),
        ) as send:
            result = await perform_shilling_dialogue(
                test_session,
                custom_automation,
                chat,
                action_type="shilling_chat",
                target_id=str(chat.id),
                target_type="chat",
                delay_seconds=0,
                sleep=fake_sleep,
            )
        assert result["status"] == "ok"
        assert result["setup_account_id"] != result["reply_account_id"]
        assert {result["setup_account_id"], result["reply_account_id"]} == {asker.id, answerer.id}
        used = {call.args[3].id for call in send.await_args_list}
        assert used == {asker.id, answerer.id}
        texts = [call.args[4] for call in send.await_args_list]
        assert texts == ["Это вопрос?", "Это ответ."]

    async def test_post_shilling_reply_targets_discussion_thread(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from unittest.mock import AsyncMock, patch

        from app.services.custom.shilling_service import perform_shilling_dialogue

        post_a = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="post_a", phone="+79990000043"
        )
        post_b = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="post_b", phone="+79990000044"
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring", chat_type="channel")
        chat.comments_open = True
        await test_session.commit()
        await self._mark_joined(test_session, custom_automation, chat, [post_a, post_b])

        async def fake_sleep(_seconds):
            return None

        with patch(
            "app.services.custom.shilling_service.generate_shilling_dialogue",
            new=AsyncMock(return_value=("Вопрос?", "Ответ.")),
        ), patch(
            "app.services.custom.shilling_service._telegram_ids_distinct",
            new=AsyncMock(return_value=True),
        ), patch(
            "app.services.custom.chat_inspect_service.ensure_comment_access",
            new=AsyncMock(return_value=type("Probe", (), {"account_blocked": False, "comments_open": True})()),
        ), patch(
            "app.services.custom.shilling_service._send_message",
            new=AsyncMock(side_effect=[101, 102]),
        ) as send:
            result = await perform_shilling_dialogue(
                test_session,
                custom_automation,
                chat,
                action_type="shilling_post",
                target_id="1:10",
                target_type="chat_post",
                comment_to=10,
                delay_seconds=0,
                sleep=fake_sleep,
            )
        assert result["status"] == "ok"
        first_call = send.await_args_list[0].kwargs
        second_call = send.await_args_list[1].kwargs
        assert first_call["comment_to"] == 10
        assert first_call.get("discussion_post_id") is None
        assert second_call["discussion_post_id"] == 10
        assert second_call["reply_to"] == 101
        assert second_call.get("comment_to") is None

    async def test_shilling_runs_without_per_chat_mode(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from app.services.custom.rotation_service import select_distinct_accounts_for_action
        from app.services.custom.shilling_service import process_shilling_chat

        first = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="mode_a", phone="+79990000021"
        )
        second = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="mode_b", phone="+79990000022"
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring")
        await self._mark_joined(test_session, custom_automation, chat, [first, second])
        custom_automation.is_shilling_enabled = True
        await test_session.commit()
        pair = await select_distinct_accounts_for_action(test_session, custom_automation.id, "shilling", count=2)
        assert len(pair) == 2
        result = await process_shilling_chat(
            test_session,
            custom_automation,
            chat,
            now=datetime(2026, 9, 9, 7, 0, tzinfo=ZoneInfo("Europe/Moscow")),
        )
        assert result["status"] == "skipped"
        assert result["reason"] in {"skip", "wait"}

    async def test_chat_shilling_skips_channels(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.shilling_service import process_shilling_chat

        await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="ch_a", phone="+79990000023"
        )
        await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="ch_b", phone="+79990000024"
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring", chat_type="channel")
        custom_automation.is_shilling_enabled = True
        await test_session.commit()
        result = await process_shilling_chat(test_session, custom_automation, chat)
        assert result["reason"] == "channel"

    async def test_shilling_once_per_day_blocks_repeat(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from datetime import datetime, timedelta, timezone
        from zoneinfo import ZoneInfo

        from app.alembic.models import AutomationActionLog
        from app.services.custom.shilling_service import decide_chat_shilling_today

        try:
            moscow = ZoneInfo("Europe/Moscow")
        except Exception:
            moscow = timezone(timedelta(hours=3))
        now = datetime(2026, 8, 26, 12, 0, tzinfo=moscow)
        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="cool", phone="+79990000025"
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring")
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="shilling_chat",
                target_id=str(chat.id),
                target_type="chat",
                result="success",
                payload={},
                created_at=(now - timedelta(days=1)).astimezone(timezone.utc).replace(tzinfo=None),
            )
        )
        await test_session.commit()
        decision = await decide_chat_shilling_today(
            test_session,
            custom_automation,
            chat,
            account.id,
            now=now,
        )
        assert decision in {"wait", "due"}

        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="shilling_chat",
                target_id=str(chat.id),
                target_type="chat",
                result="success",
                payload={},
                created_at=now.astimezone(timezone.utc).replace(tzinfo=None),
            )
        )
        await test_session.commit()
        decision_today = await decide_chat_shilling_today(
            test_session,
            custom_automation,
            chat,
            account.id,
            now=now,
        )
        assert decision_today == "done"

    async def test_post_cadence_skips_between_actions(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.post_engagement import SKIP, claim_post_engagement

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.ONE_DAY.value, username="cadence", phone="+79990000026"
        )
        results = []
        for post_id in range(20, 26):
            results.append(
                await claim_post_engagement(
                    test_session,
                    automation_id=custom_automation.id,
                    chat_target_id=7,
                    post_id=post_id,
                    account_id=account.id,
                    neuro_enabled=True,
                    shilling_enabled=True,
                    activate_roll=lambda: 0.0,
                    pick=lambda options: "neurocommenting",
                    pick_gap=lambda: 1,
                    switch_roll=lambda: 1.0,
                )
            )
        assert results[0] == "neurocommenting"
        assert results[1] == SKIP

    async def test_lab_mode_post_engagement_always_acts(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.post_engagement import claim_post_engagement

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.ONE_DAY.value, username="lab_cadence", phone="+79990000028"
        )
        first = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=9,
            post_id=1,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            lab_mode=True,
            activate_roll=lambda: 1.0,
            pick=lambda options: "neurocommenting",
        )
        second = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=9,
            post_id=2,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            lab_mode=True,
            activate_roll=lambda: 1.0,
            pick=lambda options: "neurocommenting",
        )
        assert first == "neurocommenting"
        assert second == "neurocommenting"

    async def test_post_shilling_is_quarter_when_both_enabled(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.post_engagement import claim_post_engagement

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.ONE_DAY.value, username="mix", phone="+79990000027"
        )

        async def _claim(post_id: int, roll: float) -> str:
            return await claim_post_engagement(
                test_session,
                automation_id=custom_automation.id,
                chat_target_id=8,
                post_id=post_id,
                account_id=account.id,
                neuro_enabled=True,
                shilling_enabled=True,
                activate_roll=lambda: 0.0,
                roll=lambda: roll,
            )

        assert await _claim(30, 0.0) == "shilling"
        assert await _claim(31, 0.0) == "skip"
        assert await _claim(32, 0.24) == "shilling"
        assert await _claim(33, 0.24) == "skip"
        assert await _claim(34, 0.25) == "neurocommenting"
        assert await _claim(35, 0.25) == "skip"

    async def test_chat_shill_activity_gate_100_or_7_days(self):
        from datetime import datetime, timedelta

        from app.services.custom.shilling_service import chat_shill_activity_allows

        now = datetime(2026, 9, 9, 12, 0)
        assert chat_shill_activity_allows(last_at=None, messages_since=0, now=now) is True
        assert chat_shill_activity_allows(
            last_at=now - timedelta(days=3), messages_since=50, now=now,
        ) is False
        assert chat_shill_activity_allows(
            last_at=now - timedelta(days=3), messages_since=100, now=now,
        ) is True
        assert chat_shill_activity_allows(
            last_at=now - timedelta(days=7), messages_since=5, now=now,
        ) is True
        assert chat_shill_activity_allows(
            last_at=now - timedelta(days=2), messages_since=None, now=now,
        ) is False

    async def test_chat_shilling_waits_for_100_messages(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from datetime import datetime, timedelta, timezone
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo

        from app.alembic.models import AutomationActionLog
        from app.services.custom.shilling_service import process_shilling_chat

        try:
            moscow = ZoneInfo("Europe/Moscow")
        except Exception:
            moscow = timezone(timedelta(hours=3))
        now = datetime(2026, 8, 26, 12, 0, tzinfo=moscow)
        first = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="gap_a", phone="+79990000028"
        )
        second = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="gap_b", phone="+79990000029"
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring")
        await self._mark_joined(test_session, custom_automation, chat, [first, second])
        custom_automation.is_shilling_enabled = True
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=first.id,
                action_type="shilling_chat",
                target_id=str(chat.id),
                target_type="chat",
                result="success",
                payload={"setup_message_id": 10, "reply_message_id": 11},
                created_at=(now - timedelta(days=2)).astimezone(timezone.utc).replace(tzinfo=None),
            )
        )
        await test_session.commit()
        with patch(
            "app.services.custom.shilling_service.perform_shilling_dialogue",
            new=AsyncMock(return_value={"status": "ok"}),
        ) as send:
            blocked = await process_shilling_chat(
                test_session,
                custom_automation,
                chat,
                now=now,
                scheduled_at=now,
                messages_since=40,
            )
            allowed = await process_shilling_chat(
                test_session,
                custom_automation,
                chat,
                now=now,
                scheduled_at=now,
                messages_since=120,
            )
        assert blocked["reason"] == "wait_messages"
        assert allowed["status"] == "ok"
        send.assert_awaited_once()

    async def test_chat_shilling_sends_after_7_quiet_days(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from datetime import datetime, timedelta, timezone
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo

        from app.alembic.models import AutomationActionLog
        from app.services.custom.shilling_service import process_shilling_chat

        try:
            moscow = ZoneInfo("Europe/Moscow")
        except Exception:
            moscow = timezone(timedelta(hours=3))
        now = datetime(2026, 8, 26, 12, 0, tzinfo=moscow)
        first = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="idle_a", phone="+79990000030"
        )
        second = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="idle_b", phone="+79990000031"
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring")
        await self._mark_joined(test_session, custom_automation, chat, [first, second])
        custom_automation.is_shilling_enabled = True
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=first.id,
                action_type="shilling_chat",
                target_id=str(chat.id),
                target_type="chat",
                result="success",
                payload={"setup_message_id": 10, "reply_message_id": 11},
                created_at=(now - timedelta(days=7)).astimezone(timezone.utc).replace(tzinfo=None),
            )
        )
        await test_session.commit()
        with patch(
            "app.services.custom.shilling_service.perform_shilling_dialogue",
            new=AsyncMock(return_value={"status": "ok"}),
        ) as send:
            result = await process_shilling_chat(
                test_session,
                custom_automation,
                chat,
                now=now,
                scheduled_at=now,
                messages_since=12,
            )
        assert result["status"] == "ok"
        send.assert_awaited()

    async def test_light_vary_keeps_fallback_on_llm_error(self):
        from unittest.mock import AsyncMock, patch

        from app.services.custom.shilling_service import light_vary_shilling_lines

        with patch(
            "app.services.custom.shilling_service.ai_client.chat.completions.create",
            new=AsyncMock(side_effect=RuntimeError("llm down")),
        ):
            setup, reply = await light_vary_shilling_lines("Вопрос как есть", "Ответ как есть")
        assert setup == "Вопрос как есть"
        assert reply == "Ответ как есть"

    async def test_light_vary_applies_small_llm_tweak(self):
        from unittest.mock import AsyncMock, MagicMock, patch

        from app.services.custom.shilling_service import light_vary_shilling_lines

        response = MagicMock()
        response.choices = [MagicMock(message=MagicMock(content='{"setup": "Вопрос чуть иначе", "reply": "Ответ чуть иначе"}'))]
        with patch(
            "app.services.custom.shilling_service.ai_client.chat.completions.create",
            new=AsyncMock(return_value=response),
        ):
            setup, reply = await light_vary_shilling_lines("Вопрос как есть", "Ответ как есть")
        assert setup == "Вопрос чуть иначе"
        assert reply == "Ответ чуть иначе"

    async def test_monitoring_ignores_shilling_messages(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from datetime import datetime, timezone

        from app.alembic.models import AutomationActionLog
        from app.services.custom.chat_monitoring_service import save_chat_message
        from app.services.custom.chat_scope import load_own_sender_keys, load_shilling_message_ids, message_is_own_activity

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="shill_bot", phone="+79990000027"
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring")
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="shilling_chat",
                target_id=str(chat.id),
                target_type="chat",
                result="success",
                payload={"setup_message_id": 501, "reply_message_id": 502, "chat_target_id": chat.id},
                created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )
        await test_session.commit()
        own_keys = await load_own_sender_keys(test_session, custom_automation.id)
        shill_ids = await load_shilling_message_ids(test_session, custom_automation.id, chat.id)
        payload = {
            "external_message_id": "501",
            "external_chat_id": "222",
            "sender_id": "1",
            "sender_username": "shill_bot",
            "sender_name": "shill_bot",
            "text": "Кто шарит в SEO?",
            "sent_at": datetime.now(timezone.utc).replace(tzinfo=None),
        }
        assert message_is_own_activity(payload, own_keys, shill_ids) is True
        saved = await save_chat_message(test_session, chat, payload, ignore_as="own_activity")
        assert saved is not None
        assert saved.is_processed is True
        assert saved.matched_intent == "own_activity"

    async def test_discussion_once_per_chat_per_day(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from datetime import datetime, timezone

        from app.alembic.models import AutomationActionLog
        from app.services.custom.discussion_service import _already_replied_today, process_chat_target

        chat = await self._add_chat(test_session, custom_automation, mode="monitoring")
        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.ONE_DAY.value, username="disc", phone="+79990000028"
        )
        await self._mark_joined(test_session, custom_automation, chat, [account])
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="discussion",
                target_id=f"{chat.id}:99",
                target_type="chat_thread",
                result="success",
                payload={"chat_target_id": chat.id},
                created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )
        await test_session.commit()
        assert await _already_replied_today(test_session, custom_automation.id, chat.id) is True
        result = await process_chat_target(test_session, custom_automation.id, chat, max_daily=50)
        assert result["reason"] == "daily_limit"

    async def test_neurocommenting_skips_groups(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.neurocommenting_service import process_chat_target

        chat = await self._add_chat(test_session, custom_automation, mode="monitoring", chat_type="chat")
        custom_automation.is_neurocommenting_enabled = True
        await test_session.commit()
        result = await process_chat_target(test_session, custom_automation.id, chat)
        assert result["reason"] == "not_channel"

    async def test_neurocommenting_skips_closed_comments_before_llm(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from unittest.mock import patch

        from app.services.custom.neurocommenting_service import process_chat_target

        chat = await self._add_chat(test_session, custom_automation, mode="monitoring", chat_type="channel")
        chat.comments_open = False
        custom_automation.is_neurocommenting_enabled = True
        await test_session.commit()
        with patch("app.services.custom.neurocommenting_service._generate_comment") as generate:
            result = await process_chat_target(test_session, custom_automation.id, chat)
        assert result["reason"] == "comments_closed"
        generate.assert_not_called()

    async def test_neurocommenting_does_not_retry_timed_out_reader_in_same_pass(
        self, test_session: AsyncSession, custom_automation: CustomAutomation, tmp_path
    ):
        from app.services.custom import neurocommenting_service as comments

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.ONE_DAY.value,
            username="reader_timeout", phone="+79990000048",
        )
        account.session_file_path = "reader.session"
        (tmp_path / account.session_file_path).touch()
        first = await self._add_chat(test_session, custom_automation, mode="monitoring", chat_type="channel")
        second = await self._add_chat(test_session, custom_automation, mode="monitoring", chat_type="channel")
        custom_automation.is_neurocommenting_enabled = True
        await test_session.commit()
        automation_id, reader_id, second_id = custom_automation.id, account.id, second.id
        failed_sessions: set[int] = set()

        async def reader(_session, _chat, *, exclude_account_ids):
            return None if reader_id in exclude_account_ids else account

        with (
            patch.object(comments, "is_chat_watchable", new=AsyncMock(return_value=True)),
            patch.object(comments, "get_reader_account", side_effect=reader),
            patch.object(comments, "skip_account_for_module", return_value=False),
            patch.object(comments, "_media_root", return_value=tmp_path),
            patch.object(comments.TelegramAccountClient, "for_account", side_effect=TimeoutError) as connect,
        ):
            options = {"run_config": {"account_ids": [reader_id]}, "unavailable_reader_sessions": failed_sessions}
            result = await comments.process_chat_target(test_session, automation_id, first, **options)
            assert result["reason"] == "read_timeout"
            reloaded = await test_session.get(ChatTarget, second_id)
            result = await comments.process_chat_target(test_session, automation_id, reloaded, **options)
            assert result["reason"] == "no_account"
            connect.assert_called_once()

    async def test_post_shilling_skips_llm_when_comments_closed(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from unittest.mock import patch

        from app.services.custom.shilling_service import perform_shilling_dialogue

        await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="sh_a", phone="+79990000041"
        )
        await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="sh_b", phone="+79990000042"
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring", chat_type="channel")
        chat.comments_open = False
        custom_automation.is_shilling_enabled = True
        await test_session.commit()
        with patch("app.services.custom.shilling_service.generate_shilling_dialogue") as generate:
            result = await perform_shilling_dialogue(
                test_session,
                custom_automation,
                chat,
                action_type="shilling_post",
                target_id="1:1",
                target_type="chat_post",
                comment_to=10,
            )
        assert result["reason"] == "comments_closed"
        generate.assert_not_called()

    async def test_pending_neurocomment_skips_llm_when_comments_closed(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from unittest.mock import patch

        from app.alembic.models import PendingChatAction, PendingChatActionStatus
        from app.services.custom.pending_action_service import _run_action

        account = await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.ONE_DAY.value,
            username="pending_closed",
            phone="+79990000045",
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring", chat_type="channel")
        chat.comments_open = False
        action = PendingChatAction(
            custom_automation_id=custom_automation.id,
            chat_target_id=chat.id,
            social_account_id=account.id,
            action_type="neurocommenting",
            target_id=f"{chat.id}:99",
            payload={"post_id": 99, "post_text": "hello"},
            status=PendingChatActionStatus.PENDING.value,
        )
        test_session.add(action)
        await test_session.commit()
        with patch("app.services.custom.neurocommenting_service._generate_comment") as generate:
            ok = await _run_action(test_session, action)
        assert ok is False
        assert action.last_error == "comments_closed"
        generate.assert_not_called()

    async def test_comment_provider_error_leaves_queue_and_stops_the_pass(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from types import SimpleNamespace

        from app.alembic.models import PendingChatAction, PendingChatActionStatus
        from app.services.custom.pending_action_service import process_due_pending_actions

        account = await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.ONE_DAY.value,
            username="pending_402",
            phone="+79990000046",
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring", chat_type="channel")
        chat.comments_open = True
        await test_session.commit()
        first = PendingChatAction(
            custom_automation_id=custom_automation.id,
            chat_target_id=chat.id,
            social_account_id=account.id,
            action_type="neurocommenting",
            target_id=f"{chat.id}:11",
            payload={"post_id": 11, "post_text": "первый пост"},
            status=PendingChatActionStatus.PENDING.value,
        )
        second = PendingChatAction(
            custom_automation_id=custom_automation.id,
            chat_target_id=chat.id,
            social_account_id=account.id,
            action_type="neurocommenting",
            target_id=f"{chat.id}:12",
            payload={"post_id": 12, "post_text": "второй пост"},
            status=PendingChatActionStatus.PENDING.value,
        )
        test_session.add(first)
        test_session.add(second)
        await test_session.commit()
        calls = {"n": 0}

        async def boom(*args, **kwargs):
            calls["n"] += 1
            err = RuntimeError("Error code: 402 - Insufficient Balance")
            err.status_code = 402
            raise err

        probe = SimpleNamespace(comments_open=True, account_blocked=False)
        with patch(
            "app.services.custom.pending_action_service._pending_action_runnable",
            new=AsyncMock(return_value=(True, False, None)),
        ), patch(
            "app.services.custom.chat_inspect_service.ensure_comment_access",
            new=AsyncMock(return_value=probe),
        ), patch(
            "app.services.custom.neurocommenting_service.ai_client.chat.completions.create",
            new=boom,
        ):
            done = await process_due_pending_actions(
                test_session,
                custom_automation.id,
                action_types=("neurocommenting",),
            )

        assert done == 0
        assert calls["n"] == 1
        await test_session.refresh(first)
        await test_session.refresh(second)
        assert first.status == PendingChatActionStatus.PENDING.value
        assert first.attempts == 0
        assert first.last_error is None
        assert second.status == PendingChatActionStatus.PENDING.value
        assert second.attempts == 0
        assert second.last_error is None

    async def test_comment_queue_skips_unready_head_and_expires_old_actions(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import PendingChatAction
        from app.services.custom import pending_action_service as queue

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.ONE_DAY.value,
            username="queued_reader", phone="+79990000047",
        )
        chat = await self._add_chat(test_session, custom_automation, mode="monitoring", chat_type="channel")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        actions = [
            PendingChatAction(
                custom_automation_id=custom_automation.id, chat_target_id=chat.id,
                social_account_id=account.id, action_type="neurocommenting", target_id=f"{chat.id}:{i}",
                status=queue.PENDING, created_at=now - timedelta(hours=7) if i == 1 else now,
            )
            for i in range(1, 5)
        ]
        old, blocked, ready, later = actions
        test_session.add_all(actions)
        await test_session.commit()

        async def runnable(_session, action, _membership):
            return action.id != blocked.id, False, None

        with patch.object(queue, "_pending_action_runnable", side_effect=runnable), patch.object(
            queue, "_execute_pending", new=AsyncMock(return_value=True),
        ) as send:
            assert await queue.process_due_pending_actions(
                test_session, custom_automation.id, action_types=("neurocommenting",), limit=1,
            ) == 1
        send.assert_awaited_once_with(test_session, ready)
        await test_session.refresh(old)
        assert old.status == queue.FAILED and old.last_error == "comment_expired"
        assert blocked.next_attempt_at > now and blocked.attempts == 0
        assert later.attempts == 0

    async def test_old_post_shilling_action_expires_before_flush(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import PendingChatAction
        from app.services.custom import pending_action_service as queue

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value,
            username="post_shill_reader", phone="+79990000048",
        )
        chat = await self._add_chat(test_session, custom_automation, mode="shilling", chat_type="channel")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        old = PendingChatAction(
            custom_automation_id=custom_automation.id, chat_target_id=chat.id,
            social_account_id=account.id, action_type="shilling_post", target_id=f"{chat.id}:1",
            status=queue.PENDING, created_at=now - timedelta(hours=7),
        )
        recent = PendingChatAction(
            custom_automation_id=custom_automation.id, chat_target_id=chat.id,
            social_account_id=account.id, action_type="shilling_post", target_id=f"{chat.id}:2",
            status=queue.PENDING, created_at=now,
        )
        test_session.add_all([old, recent])
        await test_session.commit()

        with patch.object(queue, "_pending_action_runnable", new=AsyncMock(return_value=(True, False, None))), patch.object(
            queue, "_execute_pending", new=AsyncMock(return_value=True),
        ) as send:
            assert await queue.process_due_pending_actions(
                test_session, custom_automation.id, action_types=("shilling_post",), limit=1,
            ) == 1
        send.assert_awaited_once_with(test_session, recent)
        await test_session.refresh(old)
        assert old.status == queue.FAILED and old.last_error == "post_expired"
        assert old.next_attempt_at is None

    async def test_settings_require_two_shilling_accounts(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.settings_service import validate_settings

        await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="only_one", phone="+79990000009"
        )
        custom_automation.is_shilling_enabled = True
        await test_session.commit()
        validation = await validate_settings(test_session, custom_automation)
        assert validation["can_enable"]["shilling"] is False
        assert any("шиллинг" in warning.lower() for warning in validation["warnings"])

    async def test_scheduler_starts_shilling_job(self):
        from types import SimpleNamespace
        from app.services.custom.account_session_orchestrator import _enabled_streams
        from app.services.custom.scheduler_manager import CustomAutomationScheduler

        factories = CustomAutomationScheduler._job_factories()
        assert "account_sessions" in factories
        on = SimpleNamespace(
            is_chat_monitoring_enabled=False,
            is_neurocommenting_enabled=False,
            is_digital_footprint_enabled=False,
            is_dmp_one_enabled=False,
            is_amocrm_enabled=False,
            is_shilling_enabled=True,
            account_warmup_enabled=False,
            module_settings={},
        )
        names = {name for name, _fn in _enabled_streams(on)}
        assert "shilling" in names
        assert "neurocommenting" not in names

    async def test_default_prompts_include_shilling(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import CustomPrompt, PromptType
        from app.services.custom.prompt_service import list_prompts

        prompts = await list_prompts(test_session, custom_automation.id)
        types = {prompt.prompt_type for prompt in prompts}
        assert PromptType.SHILLING.value in types
        row = await test_session.scalar(
            select(CustomPrompt).where(
                CustomPrompt.custom_automation_id == custom_automation.id,
                CustomPrompt.prompt_type == PromptType.SHILLING.value,
            )
        )
        assert row is not None


class TestAmocrmOAuthAndDmpWebhook:
    async def test_oauth_start_callback_stores_tokens(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        from urllib.parse import parse_qs, urlparse

        from app.alembic.models import AmocrmConnection
        from app.config import settings

        automation_id = custom_automation.id
        headers = {"Authorization": f"Bearer {client_token}"}
        custom_automation.is_amocrm_enabled = True
        await test_session.commit()

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "access_token": "access-from-code",
                    "refresh_token": "refresh-from-code",
                    "expires_in": 86400,
                }

        class FakeHttpClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                assert "oauth2/access_token" in url
                assert json["grant_type"] == "authorization_code"
                assert json["code"] == "auth-code"
                return FakeResponse()

        with patch.object(
            settings,
            "AMOCRM_REDIRECT_URI",
            "https://app.example.com/api/custom/amocrm/oauth/callback",
        ), patch(
            "app.services.custom.amocrm_service.httpx.AsyncClient",
            return_value=FakeHttpClient(),
        ):
            creds = await client.post(
                f"/api/custom/automations/{automation_id}/amocrm/credentials",
                headers=headers,
                json={
                    "subdomain": "company",
                    "client_id": "cid-1",
                    "client_secret": "csecret-1",
                },
            )
            assert creds.status_code == 200, creds.text
            started = await client.post(
                f"/api/custom/automations/{automation_id}/amocrm/oauth/start",
                headers=headers,
                json={
                    "return_url": f"https://app.example.com/custom/automations/{automation_id}/settings",
                },
            )
            assert started.status_code == 200, started.text
            auth_url = started.json()["auth_url"]
            state = parse_qs(urlparse(auth_url).query)["state"][0]
            callback = await client.get(
                "/api/custom/amocrm/oauth/callback",
                params={
                    "code": "auth-code",
                    "state": state,
                    "referer": "https://company.amocrm.ru",
                },
                follow_redirects=False,
            )
            assert callback.status_code == 302
            assert "amocrm=connected" in (callback.headers.get("location") or "")

        test_session.expire_all()
        connection = await test_session.scalar(
            select(AmocrmConnection).where(AmocrmConnection.custom_automation_id == automation_id)
        )
        assert connection is not None
        assert connection.is_active is True
        assert "access-from-code" in (connection.access_token_hash or "")
        assert "refresh-from-code" in (connection.refresh_token_hash or "")

    async def test_refresh_persists_new_token_pair(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from datetime import datetime

        from app.alembic.models import AmocrmConnection
        from app.services.custom.amocrm_service import _refresh_and_persist

        connection = AmocrmConnection(
            custom_automation_id=custom_automation.id,
            subdomain="company",
            client_id="cid-1",
            client_secret_enc="csecret",
            access_token_hash="old-access",
            refresh_token_hash="old-refresh",
            expires_at=datetime(2020, 1, 1),
            is_active=True,
        )
        test_session.add(connection)
        await test_session.commit()
        await test_session.refresh(connection)

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "access_token": "rotated-access",
                    "refresh_token": "rotated-refresh",
                    "expires_in": 3600,
                }

        class FakeHttpClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                assert json["grant_type"] == "refresh_token"
                assert json["refresh_token"] == "old-refresh"
                return FakeResponse()

        with patch(
            "app.services.custom.amocrm_service.httpx.AsyncClient",
            return_value=FakeHttpClient(),
        ):
            ok = await _refresh_and_persist(test_session, connection)
        assert ok is True
        await test_session.refresh(connection)
        from app.utils.crypto import decrypt_token
        assert decrypt_token(connection.access_token_hash) == "rotated-access"
        assert decrypt_token(connection.refresh_token_hash) == "rotated-refresh"

    async def test_dmp_webhook_array_creates_lead_and_dedups(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        from app.config import settings

        automation_id = custom_automation.id
        headers = {"Authorization": f"Bearer {client_token}"}
        with patch.object(settings, "BASE_URL", "https://app.example.com"):
            updated = await client.patch(
                f"/api/custom/automations/{automation_id}/settings",
                headers=headers,
                json={"is_dmp_one_enabled": True},
            )
            assert updated.status_code == 200, updated.text
            data = updated.json()
            secret = data["dmp_webhook_secret"]
            assert secret
            assert secret in (data["dmp_webhook_url"] or "")

            payload = [
                {
                    "phone": "79001234567",
                    "website": "example.com",
                    "ip": "192.168.1.1",
                    "page": "https://example.com/landing",
                }
            ]
            first = await client.post(
                f"/api/custom/webhooks/dmp/{automation_id}/{secret}",
                json=payload,
            )
            assert first.status_code == 200, first.text
            assert first.json()["created_leads"] == 1

            second = await client.post(
                f"/api/custom/webhooks/dmp/{automation_id}/{secret}",
                json=payload,
            )
            assert second.status_code == 200, second.text
            assert second.json()["created_leads"] == 0

        test_session.expire_all()
        total = await test_session.scalar(
            select(func.count(CustomLead.id)).where(
                CustomLead.custom_automation_id == automation_id,
                CustomLead.source == "dmp_one",
                CustomLead.status.notin_(["lost", "spam"]),
            )
        )
        assert total == 1
        lead = (
            await test_session.execute(
            select(CustomLead).where(
                CustomLead.custom_automation_id == automation_id,
                    CustomLead.source == "dmp_one",
                ).order_by(CustomLead.id.asc()).limit(1)
            )
        ).scalar_one()
        assert lead.company == "example.com"
        assert (lead.dmp_raw_data or {}).get("website") == "example.com"

    async def test_dmp_dedup_phone_and_telegram_same_person(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        from app.config import settings

        automation_id = custom_automation.id
        headers = {"Authorization": f"Bearer {client_token}"}
        with patch.object(settings, "BASE_URL", "https://app.example.com"):
            updated = await client.patch(
                f"/api/custom/automations/{automation_id}/settings",
                headers=headers,
                json={"is_dmp_one_enabled": True},
            )
            assert updated.status_code == 200, updated.text
            secret = updated.json()["dmp_webhook_secret"]

            phone_payload = [{"phone": "+79001234567", "website": "example.com"}]
            first = await client.post(
                f"/api/custom/webhooks/dmp/{automation_id}/{secret}",
                json=phone_payload,
            )
            assert first.status_code == 200, first.text
            assert first.json()["created_leads"] == 1

            telegram_payload = [{"telegram": "fakerebellious", "phone": "79001234567"}]
            second = await client.post(
                f"/api/custom/webhooks/dmp/{automation_id}/{secret}",
                json=telegram_payload,
            )
            assert second.status_code == 200, second.text
            assert second.json()["created_leads"] == 0

        test_session.expire_all()
        active = (
            await test_session.execute(
                select(CustomLead).where(
                    CustomLead.custom_automation_id == automation_id,
                    CustomLead.source == "dmp_one",
                    CustomLead.status.notin_(["lost", "spam"]),
                )
            )
        ).scalars().all()
        assert len(active) == 1


class TestBuiltinSolutions:
    async def test_ensure_builtin_solutions_seeds_two_pipelines(self, test_session: AsyncSession):
        from app.services.custom.solution_templates import (
            KIND_DMP_BOT,
            KIND_FULFILLMENT,
            KIND_SEO_SAAS,
            SLUG_DMP_BOT,
            SLUG_FULFILLMENT,
            SLUG_SEO_SAAS,
            ensure_builtin_solutions,
        )

        ids = await ensure_builtin_solutions(test_session)
        assert len(ids) == 3
        again = await ensure_builtin_solutions(test_session)
        assert set(again) == set(ids)

        seo = await test_session.scalar(
            select(CustomAutomation).where(CustomAutomation.solution_slug == SLUG_SEO_SAAS)
        )
        fulfillment = await test_session.scalar(
            select(CustomAutomation).where(CustomAutomation.solution_slug == SLUG_FULFILLMENT)
        )
        dmp_bot = await test_session.scalar(
            select(CustomAutomation).where(CustomAutomation.solution_slug == SLUG_DMP_BOT)
        )
        assert seo is not None
        assert fulfillment is not None
        assert dmp_bot is not None
        assert seo.solution_kind == KIND_SEO_SAAS
        assert seo.is_dmp_one_enabled is True
        assert seo.is_amocrm_enabled is False
        assert seo.is_chat_monitoring_enabled is True
        assert seo.is_shilling_enabled is True
        assert seo.is_digital_footprint_enabled is True
        assert fulfillment.solution_kind == KIND_FULFILLMENT
        assert fulfillment.is_amocrm_enabled is True
        assert fulfillment.is_dmp_one_enabled is True
        assert dmp_bot.solution_kind == KIND_DMP_BOT
        assert dmp_bot.is_dmp_one_enabled is True
        assert dmp_bot.is_amocrm_enabled is False
        assert dmp_bot.is_chat_monitoring_enabled is False
        assert dmp_bot.is_shilling_enabled is False
        assert dmp_bot.is_lead_qualification_enabled is False
        assert dmp_bot.lead_warmup_enabled is False

    async def test_seo_saas_does_not_hand_off_to_sales(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.custom.lead_warmup_service import auto_transfer_lead

        custom_automation.solution_kind = "seo_saas"
        custom_automation.lead_manager_contact = "@mop"
        custom_automation.is_amocrm_enabled = False
        await test_session.commit()

        lead = CustomLead(
            custom_automation_id=custom_automation.id,
            source="dmp_one",
            contact_type="telegram",
            contact_value="leaduser",
            status="qualified",
        )
        test_session.add(lead)
        await test_session.commit()
        await test_session.refresh(lead)

        result = await auto_transfer_lead(test_session, custom_automation.id, lead)
        assert result.get("converted") is True
        assert result.get("transferred") is False
        await test_session.refresh(lead)
        assert lead.status == "converted"

    async def test_partner_settings_roundtrip(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        response = await client.patch(
            f"/api/custom/automations/{custom_automation.id}/settings",
            json={
                "is_dmp_one_enabled": True,
                "partner_utm_url": "https://saas.example.com/?utm_source=tg",
                "partner_promo_code": "SEO20",
                "conversion_check_url": "https://saas.example.com/api/lead-status",
            },
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["partner_utm_url"] == "https://saas.example.com/?utm_source=tg"
        assert data["partner_promo_code"] == "SEO20"
        assert data["conversion_check_url"] == "https://saas.example.com/api/lead-status"

    async def test_conversion_check_skips_subscribed_dmp_lead(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        from app.config import settings

        custom_automation.conversion_check_url = "https://saas.example.com/api/lead-status"
        custom_automation.solution_kind = "seo_saas"
        await test_session.commit()

        class FakeResponse:
            content = b'{"subscribed": true, "registered": true}'
            def raise_for_status(self):
                return None
            def json(self):
                return {"subscribed": True, "registered": True}

        class FakeHttpClient:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def post(self, url, json=None):
                assert url == "https://saas.example.com/api/lead-status"
                return FakeResponse()

        headers = {"Authorization": f"Bearer {client_token}"}
        automation_id = custom_automation.id
        with patch.object(settings, "BASE_URL", "https://app.example.com"), patch(
            "app.services.custom.dmp_one_service.httpx.AsyncClient",
            return_value=FakeHttpClient(),
        ):
            updated = await client.patch(
                f"/api/custom/automations/{automation_id}/settings",
                headers=headers,
                json={"is_dmp_one_enabled": True},
            )
            assert updated.status_code == 200, updated.text
            secret = updated.json()["dmp_webhook_secret"]
            first = await client.post(
                f"/api/custom/webhooks/dmp/{automation_id}/{secret}",
                json=[{"phone": "79007654321", "website": "saas.example.com"}],
            )
            assert first.status_code == 200, first.text
            assert first.json()["created_leads"] == 1

        test_session.expire_all()
        lead = await test_session.scalar(
            select(CustomLead).where(
                CustomLead.custom_automation_id == automation_id,
                CustomLead.contact_value.in_(("79007654321", "+79007654321")),
            )
        )
        assert lead is not None
        assert lead.status == "converted"


class FakeTelegramClient:
    sent: list[dict] = []
    webhooks: list[dict] = []
    fail_send = False

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, json=None):
        payload = dict(json or {})
        if "setWebhook" in url:
            FakeTelegramClient.webhooks.append(payload)
        if "sendMessage" in url:
            if FakeTelegramClient.fail_send:
                class FailResp:
                    content = b'{"ok":false}'

                    def json(self):
                        return {"ok": False, "description": "Bad Gateway"}

                return FailResp()
            FakeTelegramClient.sent.append(payload)

        class Resp:
            content = b"{}"

            def json(self):
                if "getMe" in url:
                    return {"ok": True, "result": {"username": "notify_bot"}}
                if "getWebhookInfo" in url:
                    return {"ok": True, "result": {"url": ""}}
                return {"ok": True}

        return Resp()


def _bot_message(chat_id: int, text: str) -> dict:
    return {"message": {"chat": {"id": chat_id}, "from": {"username": "ops"}, "text": text}}


class TestDmpFulfillmentHandoff:
    async def _dmp_lead(
        self,
        session: AsyncSession,
        automation: CustomAutomation,
        *,
        outgoing_hours_ago: int | None = 72,
        incoming: bool = False,
        lab: bool = False,
        source: str = "dmp_one",
    ) -> CustomLead:
        from datetime import datetime, timedelta, timezone

        from app.alembic.models import CustomLeadMessage

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        automation.solution_kind = "fulfillment"
        automation.is_amocrm_enabled = True
        automation.is_dmp_one_enabled = True
        automation.lead_warmup_enabled = True
        lead = CustomLead(
            custom_automation_id=automation.id,
            source=source,
            contact_type="telegram",
            contact_value="dmp_lead_user",
            full_name="Иван",
            status="warming",
            dmp_raw_data={"lab": True} if lab else {},
            created_at=now - timedelta(hours=outgoing_hours_ago or 1),
            updated_at=now,
        )
        session.add(lead)
        await session.flush()
        if outgoing_hours_ago is not None:
            session.add(
                CustomLeadMessage(
                    custom_lead_id=lead.id,
                    direction="outgoing",
                    text="Привет, это по фулфилменту",
                    sent_at=now - timedelta(hours=outgoing_hours_ago),
                    created_at=now - timedelta(hours=outgoing_hours_ago),
                )
            )
        if incoming:
            session.add(
                CustomLeadMessage(
                    custom_lead_id=lead.id,
                    direction="incoming",
                    text="Да, интересно",
                    sent_at=now - timedelta(hours=1),
                    created_at=now - timedelta(hours=1),
                )
            )
        await session.commit()
        await session.refresh(lead)
        return lead

    async def test_no_reply_after_two_days_hands_off_to_amocrm(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from unittest.mock import AsyncMock, patch

        from app.services.custom.lead_delivery_service import HANDOFF_DMP_NO_REPLY
        from app.services.custom.lead_warmup_service import _process_lead

        lead = await self._dmp_lead(test_session, custom_automation, outgoing_hours_ago=72)
        with patch(
            "app.services.custom.lead_warmup_service.auto_transfer_lead",
            new_callable=AsyncMock,
            return_value={"transferred": True},
        ) as xfer:
            outcome = await _process_lead(test_session, custom_automation, lead)
        assert outcome["handoff_reason"] == HANDOFF_DMP_NO_REPLY
        assert outcome.get("transferred") is True
        xfer.assert_awaited()
        assert xfer.await_args.kwargs.get("handoff_reason") == HANDOFF_DMP_NO_REPLY

    async def test_replied_dmp_lead_hands_off_as_warmed(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from unittest.mock import AsyncMock, patch

        from app.services.custom.lead_delivery_service import HANDOFF_DMP_WARMED
        from app.services.custom.lead_warmup_service import _process_lead

        lead = await self._dmp_lead(
            test_session, custom_automation, outgoing_hours_ago=6, incoming=True,
        )
        with patch(
            "app.services.custom.lead_warmup_service.auto_transfer_lead",
            new_callable=AsyncMock,
            return_value={"transferred": True},
        ) as xfer:
            outcome = await _process_lead(test_session, custom_automation, lead)
        assert outcome["handoff_reason"] == HANDOFF_DMP_WARMED
        xfer.assert_awaited()
        assert xfer.await_args.kwargs.get("handoff_reason") == HANDOFF_DMP_WARMED

    async def test_no_reply_under_two_days_stays_in_chat(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from unittest.mock import AsyncMock, patch

        from app.services.custom.lead_warmup_service import _process_lead

        lead = await self._dmp_lead(test_session, custom_automation, outgoing_hours_ago=12)
        with patch(
            "app.services.custom.lead_warmup_service.auto_transfer_lead",
            new_callable=AsyncMock,
            return_value={"transferred": True},
        ) as xfer:
            outcome = await _process_lead(test_session, custom_automation, lead)
        xfer.assert_not_awaited()
        assert outcome.get("transferred") is not True
        assert outcome["status"] in {"skipped", "idle"}

    async def test_chat_intercept_does_not_use_dmp_timeout(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from unittest.mock import AsyncMock, patch

        from app.services.custom.lead_warmup_service import _process_lead

        lead = await self._dmp_lead(
            test_session,
            custom_automation,
            outgoing_hours_ago=72,
            source="chat_monitoring",
        )
        with patch(
            "app.services.custom.lead_warmup_service.auto_transfer_lead",
            new_callable=AsyncMock,
            return_value={"transferred": True},
        ) as xfer:
            outcome = await _process_lead(test_session, custom_automation, lead)
        xfer.assert_not_awaited()
        assert outcome.get("handoff_reason") is None

    async def test_handoff_text_includes_dmp_comment(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.custom.lead_delivery_service import (
            HANDOFF_DMP_NO_REPLY,
            HANDOFF_DMP_WARMED,
            build_lead_handoff_text,
        )

        lead = await self._dmp_lead(
            test_session, custom_automation, outgoing_hours_ago=6, incoming=True,
        )
        warmed = await build_lead_handoff_text(
            test_session, lead, custom_automation, handoff_reason=HANDOFF_DMP_WARMED,
        )
        stale = await build_lead_handoff_text(
            test_session, lead, custom_automation, handoff_reason=HANDOFF_DMP_NO_REPLY,
        )
        assert "чуть прогрет" in warmed
        assert "Передан старшему менеджеру" in warmed
        assert "не ответил в чате" in stale
        assert "дозвон" in stale


class TestDmpBotPipeline:
    async def test_qualification_defaults_off_and_roundtrips(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        custom_automation.solution_kind = "dmp_bot"
        custom_automation.is_dmp_one_enabled = True
        await test_session.commit()
        automation_id = custom_automation.id
        headers = {"Authorization": f"Bearer {client_token}"}

        settings = await client.get(f"/api/custom/automations/{automation_id}/settings", headers=headers)
        assert settings.status_code == 200, settings.text
        data = settings.json()
        assert data["is_lead_qualification_enabled"] is False
        assert "telegram_bot_token_enc" not in data
        assert data["telegram_bot_token_set"] is False

        updated = await client.patch(
            f"/api/custom/automations/{automation_id}/settings",
            headers=headers,
            json={"is_lead_qualification_enabled": True},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["is_lead_qualification_enabled"] is True
        test_session.expire_all()
        row = await test_session.get(CustomAutomation, automation_id)
        assert row.is_lead_qualification_enabled is True
        assert row.lead_warmup_enabled is True
        assert row.is_chat_monitoring_enabled is False
        assert row.is_amocrm_enabled is False

        amo = await client.patch(
            f"/api/custom/automations/{automation_id}/settings",
            headers=headers,
            json={"is_amocrm_enabled": True},
        )
        assert amo.status_code == 200, amo.text
        assert amo.json()["is_amocrm_enabled"] is True
        test_session.expire_all()
        row = await test_session.get(CustomAutomation, automation_id)
        assert row.is_amocrm_enabled is True
        assert row.is_chat_monitoring_enabled is False
        assert row.is_neurocommenting_enabled is False

    async def test_dmp_webhook_creates_lead_without_telegram_resolve(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        from app.config import settings
        from app.services.custom.scheduler_manager import CustomAutomationScheduler

        custom_automation.solution_kind = "dmp_bot"
        custom_automation.is_dmp_one_enabled = True
        custom_automation.is_lead_qualification_enabled = False
        await test_session.commit()
        automation_id = custom_automation.id
        jobs = CustomAutomationScheduler._enabled_jobs(custom_automation)
        assert jobs == {"dmp_poll", "dmp_notify"}
        assert "join" not in jobs
        assert "lead_warmup" not in jobs

        headers = {"Authorization": f"Bearer {client_token}"}
        with patch.object(settings, "BASE_URL", "https://app.example.com"):
            updated = await client.patch(
                f"/api/custom/automations/{automation_id}/settings",
                headers=headers,
                json={"is_dmp_one_enabled": True},
            )
            assert updated.status_code == 200, updated.text
            secret = updated.json()["dmp_webhook_secret"]
            first = await client.post(
                f"/api/custom/webhooks/dmp/{automation_id}/{secret}",
                json=[{"phone": "79001112233", "website": "dmp.example.com", "ip": "10.0.0.1", "page": "/x"}],
            )
        assert first.status_code == 200, first.text
        assert first.json()["created_leads"] == 1

        test_session.expire_all()
        lead = await test_session.scalar(
            select(CustomLead).where(
                CustomLead.custom_automation_id == automation_id,
                CustomLead.contact_value.in_(("79001112233", "+79001112233")),
            )
        )
        assert lead is not None
        assert lead.status == "transferred"

    async def test_bot_login_password_then_notifies_on_dmp_lead(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        custom_credential: CustomAutomationCredential,
        client_token: str,
    ):
        from app.config import settings
        from app.utils.crypto import encrypt_token

        custom_automation.solution_kind = "dmp_bot"
        custom_automation.is_dmp_one_enabled = True
        custom_automation.telegram_bot_token_enc = encrypt_token("123456:test-token")
        custom_automation.telegram_bot_webhook_secret = "botsecret"
        custom_automation.telegram_bot_username = "notify_bot"
        await test_session.commit()
        automation_id = custom_automation.id
        FakeTelegramClient.sent = []
        FakeTelegramClient.fail_send = False

        with patch("app.services.custom.telegram_notify_bot_service.httpx.AsyncClient", FakeTelegramClient), patch.object(
            settings, "BASE_URL", "https://app.example.com"
        ):
            start = await client.post(
                f"/api/custom/webhooks/telegram/{automation_id}/botsecret",
                json=_bot_message(777, "/start"),
            )
            assert start.status_code == 200
            login = await client.post(
                f"/api/custom/webhooks/telegram/{automation_id}/botsecret",
                json=_bot_message(777, custom_credential.username),
            )
            assert login.status_code == 200
            password = await client.post(
                f"/api/custom/webhooks/telegram/{automation_id}/botsecret",
                json=_bot_message(777, "password"),
            )
            assert password.status_code == 200

            test_session.expire_all()
            from app.alembic.models import CustomBotSubscriber

            subscriber = await test_session.scalar(
                select(CustomBotSubscriber).where(
                    CustomBotSubscriber.custom_automation_id == automation_id,
                    CustomBotSubscriber.telegram_chat_id == 777,
                )
            )
            assert subscriber is not None
            assert subscriber.status == "subscribed"

            headers = {"Authorization": f"Bearer {client_token}"}
            updated = await client.patch(
                f"/api/custom/automations/{automation_id}/settings",
                headers=headers,
                json={"is_dmp_one_enabled": True},
            )
            secret = updated.json()["dmp_webhook_secret"]
            FakeTelegramClient.sent = []
            dmp = await client.post(
                f"/api/custom/webhooks/dmp/{automation_id}/{secret}",
                json=[{"phone": "79009998877", "website": "lead.example.com", "name": "Иван"}],
            )
            assert dmp.status_code == 200, dmp.text
            assert dmp.json()["created_leads"] == 1

        texts = [item.get("text") or "" for item in FakeTelegramClient.sent]
        assert any("Источник: DMP.one" in text for text in texts)
        assert any("79009998877" in text for text in texts)

    async def test_bot_rate_limit_locks_after_failed_passwords(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        custom_credential: CustomAutomationCredential,
    ):
        from app.alembic.models import CustomBotSubscriber
        from app.utils.crypto import encrypt_token

        custom_automation.solution_kind = "dmp_bot"
        custom_automation.telegram_bot_token_enc = encrypt_token("123456:test-token")
        custom_automation.telegram_bot_webhook_secret = "botsecret"
        await test_session.commit()
        automation_id = custom_automation.id
        FakeTelegramClient.sent = []

        with patch("app.services.custom.telegram_notify_bot_service.httpx.AsyncClient", FakeTelegramClient):
            for _ in range(5):
                await client.post(
                    f"/api/custom/webhooks/telegram/{automation_id}/botsecret",
                    json=_bot_message(888, custom_credential.username),
                )
                await client.post(
                    f"/api/custom/webhooks/telegram/{automation_id}/botsecret",
                    json=_bot_message(888, "wrong-password"),
                )

        test_session.expire_all()
        subscriber = await test_session.scalar(
            select(CustomBotSubscriber).where(
                CustomBotSubscriber.custom_automation_id == automation_id,
                CustomBotSubscriber.telegram_chat_id == 888,
            )
        )
        assert subscriber is not None
        assert subscriber.failed_attempts >= 5
        assert subscriber.locked_until is not None
        assert any("Слишком много попыток" in (item.get("text") or "") for item in FakeTelegramClient.sent)

    async def test_google_sheets_save_and_mocked_append(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        from app.config import settings

        custom_automation.solution_kind = "dmp_bot"
        custom_automation.is_dmp_one_enabled = True
        await test_session.commit()
        automation_id = custom_automation.id
        headers = {"Authorization": f"Bearer {client_token}"}

        saved = await client.post(
            f"/api/custom/automations/{automation_id}/google-sheets",
            headers=headers,
            json={
                "spreadsheet": "https://docs.google.com/spreadsheets/d/abc123def456ghi789jk/edit",
                "worksheet": "Лиды",
                "service_account_json": (
                    '{"client_email":"sheets@proj.iam.gserviceaccount.com",'
                    '"private_key":"-----BEGIN RSA PRIVATE KEY-----\\nABC\\n-----END RSA PRIVATE KEY-----\\n"}'
                ),
            },
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["google_sheets_spreadsheet_id"] == "abc123def456ghi789jk"
        assert body["google_sheets_worksheet"] == "Лиды"
        assert body["google_sheets_credentials_set"] is True
        assert body["google_sheets_service_account_email"] == "sheets@proj.iam.gserviceaccount.com"
        assert "google_sheets_credentials_enc" not in body

        with patch.object(settings, "BASE_URL", "https://app.example.com"), patch(
            "app.services.custom.telegram_notify_bot_service.ensure_header_and_append",
            new=AsyncMock(return_value={"ok": True}),
        ) as append:
            updated = await client.patch(
                f"/api/custom/automations/{automation_id}/settings",
                headers=headers,
                json={"is_dmp_one_enabled": True},
            )
            secret = updated.json()["dmp_webhook_secret"]
            dmp = await client.post(
                f"/api/custom/webhooks/dmp/{automation_id}/{secret}",
                json=[{"phone": "79005554433", "website": "sheet.example.com"}],
            )
            assert dmp.status_code == 200, dmp.text
            assert append.await_count == 1

    async def test_persisted_subscriber_gets_lead_without_start(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import CustomBotSubscriber
        from app.services.custom.telegram_notify_bot_service import dispatch_dmp_notifications
        from app.utils.crypto import encrypt_token

        custom_automation.solution_kind = "dmp_bot"
        custom_automation.telegram_bot_token_enc = encrypt_token("123456:test-token")
        await test_session.commit()
        test_session.add(
            CustomBotSubscriber(
                custom_automation_id=custom_automation.id,
                telegram_chat_id=999001,
                status="subscribed",
            )
        )
        lead = CustomLead(
            custom_automation_id=custom_automation.id,
            source="dmp_one",
            contact_type="phone",
            contact_value="79001230000",
            status="new",
            dmp_raw_data={"phone": "79001230000", "website": "persist.example.com"},
        )
        test_session.add(lead)
        await test_session.commit()
        await test_session.refresh(lead)
        FakeTelegramClient.sent = []
        FakeTelegramClient.fail_send = False
        with patch("app.services.custom.telegram_notify_bot_service.httpx.AsyncClient", FakeTelegramClient):
            result = await dispatch_dmp_notifications(test_session, custom_automation, lead)
        assert result["bot_sent"] == 1
        assert result["bot_pending"] is False
        await test_session.refresh(lead)
        assert lead.bot_notified_at is not None
        assert 999001 in (lead.bot_notified_chat_ids or [])
        assert any("79001230000" in (item.get("text") or "") for item in FakeTelegramClient.sent)

    async def test_retry_sends_after_telegram_outage_without_start(
        self,
        test_session: AsyncSession,
        test_engine,
        custom_automation: CustomAutomation,
    ):
        from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession as SAAsyncSession
        from app.alembic.models import CustomBotSubscriber
        from app.services.custom import telegram_notify_bot_service as bot_service
        from app.utils.crypto import encrypt_token
        from app.config import settings

        custom_automation.solution_kind = "dmp_bot"
        custom_automation.telegram_bot_token_enc = encrypt_token("123456:test-token")
        custom_automation.telegram_bot_webhook_secret = "botsecret"
        await test_session.commit()
        automation_id = custom_automation.id
        test_session.add(
            CustomBotSubscriber(
                custom_automation_id=automation_id,
                telegram_chat_id=999002,
                status="subscribed",
            )
        )
        lead = CustomLead(
            custom_automation_id=automation_id,
            source="dmp_one",
            contact_type="phone",
            contact_value="79001230001",
            status="new",
            dmp_raw_data={"phone": "79001230001"},
        )
        test_session.add(lead)
        await test_session.commit()
        lead_id = lead.id
        FakeTelegramClient.sent = []
        FakeTelegramClient.fail_send = True
        FakeTelegramClient.webhooks = []
        with patch.object(bot_service, "SEND_ATTEMPTS", 1), patch(
            "app.services.custom.telegram_notify_bot_service.httpx.AsyncClient",
            FakeTelegramClient,
        ):
            first = await bot_service.dispatch_dmp_notifications(test_session, custom_automation, lead)
        assert first["bot_pending"] is True
        await test_session.refresh(lead)
        assert lead.bot_notified_at is None
        FakeTelegramClient.fail_send = False
        FakeTelegramClient.sent = []
        factory = async_sessionmaker(test_engine, expire_on_commit=False, class_=SAAsyncSession)
        with patch.object(bot_service, "async_session_maker", factory), patch(
            "app.services.custom.telegram_notify_bot_service.httpx.AsyncClient",
            FakeTelegramClient,
        ), patch.object(settings, "BASE_URL", "https://app.example.com"):
            retried = await bot_service.retry_pending_dmp_notifications(automation_id)
        assert retried["retried"] >= 1
        test_session.expire(lead)
        await test_session.refresh(lead)
        assert lead.bot_notified_at is not None
        assert any("79001230001" in (item.get("text") or "") for item in FakeTelegramClient.sent)
        assert FakeTelegramClient.webhooks
        assert FakeTelegramClient.webhooks[-1].get("drop_pending_updates") is False

    async def test_restore_webhook_keeps_subscribers(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import CustomBotSubscriber
        from app.services.custom.telegram_notify_bot_service import restore_telegram_webhook
        from app.utils.crypto import encrypt_token
        from app.config import settings

        custom_automation.solution_kind = "dmp_bot"
        custom_automation.telegram_bot_token_enc = encrypt_token("123456:test-token")
        custom_automation.telegram_bot_webhook_secret = "keepsecret"
        await test_session.commit()
        test_session.add(
            CustomBotSubscriber(
                custom_automation_id=custom_automation.id,
                telegram_chat_id=999003,
                status="subscribed",
            )
        )
        await test_session.commit()
        FakeTelegramClient.webhooks = []
        with patch("app.services.custom.telegram_notify_bot_service.httpx.AsyncClient", FakeTelegramClient), patch.object(
            settings, "BASE_URL", "https://app.example.com"
        ):
            info = await restore_telegram_webhook(custom_automation)
        assert info.get("ok") is True
        assert FakeTelegramClient.webhooks[-1].get("drop_pending_updates") is False
        subscriber = await test_session.scalar(
            select(CustomBotSubscriber).where(CustomBotSubscriber.telegram_chat_id == 999003)
        )
        assert subscriber.status == "subscribed"


class TestLeadTelegramBotHandoff:
    async def test_handoff_message_phone_only_or_full_context(self):
        from types import SimpleNamespace

        from app.services.custom.telegram_notify_bot_service import format_lead_bot_message

        raw = SimpleNamespace(
            source="dmp_one",
            contact_type="phone",
            contact_value="79001112233",
            dmp_raw_data={"phone": "79001112233"},
            created_at=None,
        )
        cold = format_lead_bot_message(raw)
        assert "Источник: DMP.one" in cold
        assert "Телефон: +79001112233" in cold
        assert "Username" not in cold
        assert "Разговор:" not in cold

        agreed = SimpleNamespace(
            source="chat_monitoring",
            contact_type="telegram",
            contact_value="buyer_one",
            full_name="Иван",
            dmp_raw_data={
                "phone": "79001112233",
                "sender_username": "buyer_one",
                "chat_title": "SEO чат",
                "source_text": "Кто делает продвижение?",
            },
            created_at=None,
        )
        text = format_lead_bot_message(
            agreed,
            conversation="Лид: давайте\nМы: ок, наберу",
        )
        assert "Источник: чат «SEO чат»" in text
        assert "Телефон: +79001112233" in text
        assert "Username: @buyer_one" in text
        assert "Профиль: https://t.me/buyer_one" in text
        assert "Что нужно: Кто делает продвижение?" in text
        assert "Разговор:" in text
        assert "наберу" in text

    async def test_password_gate_then_sends_agreed_lead(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from datetime import datetime, timezone

        from app.alembic.models import CustomBotSubscriber, CustomLeadMessage
        from app.services.custom.lead_delivery_service import HANDOFF_DMP_NO_REPLY, HANDOFF_DMP_WARMED
        from app.services.custom.telegram_notify_bot_service import dispatch_sales_bot_notification
        from app.utils.crypto import encrypt_token
        from app.utils.security import get_password_hash

        custom_automation.telegram_bot_token_enc = encrypt_token("123456:test-token")
        custom_automation.telegram_bot_webhook_secret = "botsecret"
        custom_automation.telegram_bot_password_hash = get_password_hash("gate-pass")
        await test_session.commit()
        automation_id = custom_automation.id
        FakeTelegramClient.sent = []
        FakeTelegramClient.fail_send = False

        with patch("app.services.custom.telegram_notify_bot_service.httpx.AsyncClient", FakeTelegramClient):
            start = await client.post(
                f"/api/custom/webhooks/telegram/{automation_id}/botsecret",
                json=_bot_message(4242, "/start"),
            )
            assert start.status_code == 200
            wrong = await client.post(
                f"/api/custom/webhooks/telegram/{automation_id}/botsecret",
                json=_bot_message(4242, "nope"),
            )
            assert wrong.status_code == 200
            password = await client.post(
                f"/api/custom/webhooks/telegram/{automation_id}/botsecret",
                json=_bot_message(4242, "gate-pass"),
            )
            assert password.status_code == 200

            subscriber = await test_session.scalar(
                select(CustomBotSubscriber).where(
                    CustomBotSubscriber.custom_automation_id == automation_id,
                    CustomBotSubscriber.telegram_chat_id == 4242,
                )
            )
            assert subscriber is not None
            assert subscriber.status == "subscribed"

            replies = [item.get("text") or "" for item in FakeTelegramClient.sent]
            assert any("Введите пароль" in text for text in replies)
            assert any("Неверный пароль" in text for text in replies)
            assert any(text.startswith("Готово") for text in replies)

            lead = CustomLead(
                custom_automation_id=automation_id,
                source="chat_monitoring",
                contact_type="telegram",
                contact_value="buyer_one",
                dmp_raw_data={"phone": "79001112233"},
                status="qualified",
            )
            test_session.add(lead)
            await test_session.flush()
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            test_session.add(
                CustomLeadMessage(
                    custom_lead_id=lead.id,
                    direction="incoming",
                    text="давайте созвонимся",
                    sent_at=now,
                    created_at=now,
                )
            )
            await test_session.commit()

            FakeTelegramClient.sent = []
            warmed = await dispatch_sales_bot_notification(
                test_session, custom_automation, lead, handoff_reason=HANDOFF_DMP_WARMED
            )
            assert warmed["bot_sent"] == 1
            card = "\n".join(item.get("text") or "" for item in FakeTelegramClient.sent)
            assert "Username: @buyer_one" in card
            assert "Профиль: https://t.me/buyer_one" in card
            assert "давайте созвонимся" in card
            assert "Источник: перехват в чате" in card or "Источник: чат" in card

            raw = CustomLead(
                custom_automation_id=automation_id,
                source="dmp_one",
                contact_type="phone",
                contact_value="79005554433",
                dmp_raw_data={"phone": "79005554433"},
                status="new",
            )
            test_session.add(raw)
            await test_session.commit()
            FakeTelegramClient.sent = []
            cold = await dispatch_sales_bot_notification(
                test_session, custom_automation, raw, handoff_reason=HANDOFF_DMP_NO_REPLY
            )
            assert cold["bot_sent"] == 1
            text = FakeTelegramClient.sent[-1].get("text") or ""
            assert "Источник: DMP.one" in text
            assert "Телефон: +79005554433" in text
            assert "Username" not in text
            assert "Разговор:" not in text
            assert "не ответил" in text

    async def test_qualification_off_sends_dmp_number_immediately(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import CustomBotSubscriber
        from app.services.custom.dmp_one_service import process_dmp_lead
        from app.utils.crypto import encrypt_token

        custom_automation.solution_kind = "seo_saas"
        custom_automation.is_dmp_one_enabled = True
        custom_automation.is_lead_qualification_enabled = False
        custom_automation.telegram_bot_token_enc = encrypt_token("123456:test-token")
        await test_session.commit()
        test_session.add(
            CustomBotSubscriber(
                custom_automation_id=custom_automation.id,
                telegram_chat_id=4243,
                status="subscribed",
            )
        )
        lead = CustomLead(
            custom_automation_id=custom_automation.id,
            source="dmp_one",
            contact_type="phone",
            contact_value="79007776655",
            dmp_raw_data={"phone": "79007776655", "website": "shop.example.com"},
            status="new",
        )
        test_session.add(lead)
        await test_session.commit()
        await test_session.refresh(lead)
        FakeTelegramClient.sent = []
        FakeTelegramClient.fail_send = False
        with patch("app.services.custom.telegram_notify_bot_service.httpx.AsyncClient", FakeTelegramClient), patch(
            "app.services.custom.dmp_one_service.resolve_telegram_for_lead",
            new=AsyncMock(return_value="should_not_run"),
        ) as resolve:
            result = await process_dmp_lead(test_session, custom_automation, lead)
        resolve.assert_not_awaited()
        assert result["status"] == "transferred"
        assert result["bot_sent"] == 1
        text = FakeTelegramClient.sent[-1].get("text") or ""
        assert "Источник: DMP.one" in text
        assert "79007776655" in text

    async def test_sasha_phone_waits_for_the_call_before_the_bot(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import CustomBotSubscriber
        from app.services.custom.dmp_one_service import process_dmp_lead
        from app.utils.crypto import encrypt_token

        custom_automation.solution_kind = "fulfillment"
        custom_automation.is_dmp_one_enabled = True
        custom_automation.is_lead_qualification_enabled = True
        custom_automation.is_sasha_ai_enabled = True
        custom_automation.sasha_auto_push = True
        custom_automation.sasha_upload_url = (
            "https://platform.trysasha.ru/api/upload-contacts-integrations/webhook/test-token"
        )
        custom_automation.telegram_bot_token_enc = encrypt_token("123456:test-token")
        await test_session.commit()
        test_session.add(
            CustomBotSubscriber(
                custom_automation_id=custom_automation.id,
                telegram_chat_id=5151,
                status="subscribed",
            )
        )
        lead = CustomLead(
            custom_automation_id=custom_automation.id,
            source="dmp_one",
            contact_type="phone",
            contact_value="79008887766",
            dmp_raw_data={"phone": "79008887766"},
            status="new",
        )
        test_session.add(lead)
        await test_session.commit()
        await test_session.refresh(lead)
        FakeTelegramClient.sent = []

        async def _uploaded(session, automation, target):
            target.sasha_status = "uploaded"
            await session.commit()
            return {"status": "uploaded", "lead_id": target.id}

        with patch(
            "app.services.custom.sasha_ai_service.maybe_send_lead_to_sasha",
            new=AsyncMock(side_effect=_uploaded),
        ) as send, patch(
            "app.services.custom.telegram_notify_bot_service.httpx.AsyncClient", FakeTelegramClient,
        ), patch(
            "app.services.custom.dmp_one_service.resolve_telegram_for_lead",
            new=AsyncMock(return_value="should_not_run"),
        ) as resolve:
            result = await process_dmp_lead(test_session, custom_automation, lead)
        send.assert_awaited()
        resolve.assert_not_awaited()
        assert result["status"] == "uploaded"
        assert FakeTelegramClient.sent == []
        await test_session.refresh(lead)
        assert lead.sasha_status == "uploaded"
        assert lead.status == "new"

    async def test_sasha_on_without_phone_still_reaches_the_bot(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import CustomBotSubscriber
        from app.services.custom.dmp_one_service import process_dmp_lead
        from app.utils.crypto import encrypt_token

        custom_automation.solution_kind = "fulfillment"
        custom_automation.is_dmp_one_enabled = True
        custom_automation.is_lead_qualification_enabled = False
        custom_automation.is_sasha_ai_enabled = True
        custom_automation.sasha_auto_push = True
        custom_automation.sasha_upload_url = (
            "https://platform.trysasha.ru/api/upload-contacts-integrations/webhook/test-token"
        )
        custom_automation.telegram_bot_token_enc = encrypt_token("123456:test-token")
        await test_session.commit()
        test_session.add(
            CustomBotSubscriber(
                custom_automation_id=custom_automation.id,
                telegram_chat_id=5152,
                status="subscribed",
            )
        )
        lead = CustomLead(
            custom_automation_id=custom_automation.id,
            source="dmp_one",
            contact_type="telegram",
            contact_value="buyer_two",
            full_name="Ольга",
            dmp_raw_data={"telegram": "buyer_two", "name": "Ольга"},
            status="new",
        )
        test_session.add(lead)
        await test_session.commit()
        await test_session.refresh(lead)
        FakeTelegramClient.sent = []
        FakeTelegramClient.fail_send = False

        with patch(
            "app.services.custom.sasha_ai_service.maybe_send_lead_to_sasha",
            new=AsyncMock(side_effect=AssertionError("Sasha must not be called without a phone")),
        ), patch(
            "app.services.custom.telegram_notify_bot_service.httpx.AsyncClient", FakeTelegramClient,
        ):
            result = await process_dmp_lead(test_session, custom_automation, lead)
        assert result["status"] == "transferred"
        assert result["bot_sent"] == 1
        text = FakeTelegramClient.sent[-1].get("text") or ""
        assert "Источник: DMP.one" in text
        assert "Username: @buyer_two" in text
        assert "Имя: Ольга" in text
        assert "Sasha" not in text


_FAKE_SESSION_BYTES = b"SQLite format 3\x00" + b"\x00" * 48


def _qr_login_payload(*, auth_id: str, already_authorized: bool = False, session_string: str = "1Asession"):
    return {
        "auth_id": auth_id,
        "qr_url": "" if already_authorized else "tg://login?token=abc",
        "qr_data_url": "" if already_authorized else "data:image/png;base64,aaa",
        "pending_session_string": session_string,
        "already_authorized": already_authorized,
        "api_id": 2040,
        "api_hash": "testhash",
    }


class TestAccountQrConnect:
    async def test_qr_start_requires_auth(self, client: AsyncClient, custom_automation: CustomAutomation):
        response = await client.post(f"/api/custom/automations/{custom_automation.id}/accounts/qr/start")
        assert response.status_code in (401, 403)

    async def test_qr_already_authorized_creates_account(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
        tmp_path,
        monkeypatch,
    ):
        from app.config import settings
        from app.services.custom import account_connect_service

        account_connect_service._persisted_by_auth_id.clear()
        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        mock_worker = MagicMock()
        mock_worker.check_all_accounts_for_automation = AsyncMock(return_value=[])
        with (
            patch(
                "app.services.custom.account_connect_service.start_qr_login",
                AsyncMock(return_value=_qr_login_payload(auth_id="auth-already", already_authorized=True)),
            ),
            patch(
                "app.services.custom.account_connect_service.get_qr_status",
                AsyncMock(
                    return_value={
                        "status": "success",
                        "session_string": "1Asession",
                        "me": {
                            "telegram_id": 555001,
                            "username": "qruser",
                            "first_name": "Qr",
                            "last_name": "User",
                            "phone_number": "+79991112233",
                        },
                    }
                ),
            ),
            patch(
                "app.services.account_pool_service.string_session_to_sqlite_bytes",
                return_value=_FAKE_SESSION_BYTES,
            ),
            patch("app.router_custom.automation_router.AccountHealthWorker", return_value=mock_worker),
        ):
            response = await client.post(
                f"/api/custom/automations/{custom_automation.id}/accounts/qr/start",
                headers={"Authorization": f"Bearer {client_token}"},
                json={"assign_class": "one_day"},
            )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["already_authorized"] is True
        assert data["account"]["username"] == "qruser"
        assert data["account"]["phone_number"] == "+79991112233"
        assert data["account"]["status"] == "active"
        test_session.expire_all()
        saved = await test_session.scalar(select(SocialAccount).where(SocialAccount.username == "qruser"))
        assert saved is not None
        assert saved.session_file_path

    async def test_qr_status_success_persists_once(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
        tmp_path,
        monkeypatch,
    ):
        from app.config import settings
        from app.services.custom import account_connect_service

        account_connect_service._persisted_by_auth_id.clear()
        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        mock_worker = MagicMock()
        mock_worker.check_all_accounts_for_automation = AsyncMock(return_value=[])
        with (
            patch(
                "app.services.custom.account_connect_service.start_qr_login",
                AsyncMock(return_value=_qr_login_payload(auth_id="auth-poll")),
            ),
            patch(
                "app.services.account_pool_service.string_session_to_sqlite_bytes",
                return_value=_FAKE_SESSION_BYTES,
            ),
            patch("app.router_custom.automation_router.AccountHealthWorker", return_value=mock_worker),
        ):
            start = await client.post(
                f"/api/custom/automations/{custom_automation.id}/accounts/qr/start",
                headers={"Authorization": f"Bearer {client_token}"},
                json={"assign_class": "mid"},
            )
            assert start.status_code == 200, start.text
            auth_token = start.json()["auth_token"]
            assert start.json()["account"] is None
            with patch(
                "app.services.custom.account_connect_service.get_qr_status",
                AsyncMock(
                    return_value={
                        "status": "success",
                        "session_string": "1Asession",
                        "me": {
                            "telegram_id": 555002,
                            "username": "polluser",
                            "phone_number": "+79990001122",
                        },
                    }
                ),
            ):
                first = await client.post(
                    f"/api/custom/automations/{custom_automation.id}/accounts/qr/status",
                    headers={"Authorization": f"Bearer {client_token}"},
                    json={"auth_token": auth_token},
                )
                second = await client.post(
                    f"/api/custom/automations/{custom_automation.id}/accounts/qr/status",
                    headers={"Authorization": f"Bearer {client_token}"},
                    json={"auth_token": auth_token},
                )
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert first.json()["status"] == "success"
        assert first.json()["account"]["username"] == "polluser"
        assert second.json()["account"]["id"] == first.json()["account"]["id"]
        test_session.expire_all()
        count = await test_session.scalar(
            select(func.count(SocialAccount.id)).where(SocialAccount.username == "polluser")
        )
        assert count == 1

    async def test_qr_verify_2fa_creates_account(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
        tmp_path,
        monkeypatch,
    ):
        from app.config import settings
        from app.services.custom import account_connect_service

        account_connect_service._persisted_by_auth_id.clear()
        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        mock_worker = MagicMock()
        mock_worker.check_all_accounts_for_automation = AsyncMock(return_value=[])
        with (
            patch(
                "app.services.custom.account_connect_service.start_qr_login",
                AsyncMock(return_value=_qr_login_payload(auth_id="auth-2fa")),
            ),
            patch(
                "app.services.custom.account_connect_service.get_qr_status",
                AsyncMock(return_value={"status": "need_2fa", "session_string": "1Apending"}),
            ),
            patch(
                "app.services.custom.account_connect_service.complete_qr_2fa",
                AsyncMock(
                    return_value={
                        "session_string": "1Adone",
                        "telegram_id": 555003,
                        "username": "twofauser",
                        "first_name": "Two",
                        "last_name": "Fa",
                        "phone_number": "+79993334455",
                    }
                ),
            ),
            patch(
                "app.services.account_pool_service.string_session_to_sqlite_bytes",
                return_value=_FAKE_SESSION_BYTES,
            ),
            patch("app.router_custom.automation_router.AccountHealthWorker", return_value=mock_worker),
        ):
            start = await client.post(
                f"/api/custom/automations/{custom_automation.id}/accounts/qr/start",
                headers={"Authorization": f"Bearer {client_token}"},
                json={"assign_class": "one_day"},
            )
            assert start.status_code == 200, start.text
            response = await client.post(
                f"/api/custom/automations/{custom_automation.id}/accounts/qr/verify_2fa",
                headers={"Authorization": f"Bearer {client_token}"},
                json={"auth_token": start.json()["auth_token"], "password": "secret-2fa"},
            )
        assert response.status_code == 200, response.text
        assert response.json()["account"]["username"] == "twofauser"
        test_session.expire_all()
        saved = await test_session.scalar(select(SocialAccount).where(SocialAccount.username == "twofauser"))
        assert saved is not None
        assert saved.session_file_path

    async def test_qr_2fa_uses_live_client_and_maps_unregistered_key(self):
        from types import SimpleNamespace

        from app.services import telegram_userbot_auth as tua
        from app.services.telegram_userbot_auth import TelegramUserbotAuthError

        class LiveClient:
            def __init__(self):
                self.disconnected = False
                self.password = None

            async def sign_in(self, password):
                self.password = password

            async def is_user_authorized(self):
                return True

            async def get_me(self):
                return SimpleNamespace(id=9, username="qr2fa", first_name="Q", last_name="", phone="+1")

            async def disconnect(self):
                self.disconnected = True

            class session:
                @staticmethod
                def save():
                    return "1Alivedone"

        live = LiveClient()
        tua._qr_states["live-2fa"] = tua._QrAuthState(
            status="need_2fa",
            session_string="1Apend",
            api_id=2040,
            api_hash="hash",
            client=live,
        )
        result = await tua.complete_qr_2fa(
            auth_id="live-2fa",
            api_id=2040,
            api_hash="hash",
            session_string="1Apend",
            password="cloud-pass",
        )
        assert result["username"] == "qr2fa"
        assert result["session_string"] == "1Alivedone"
        assert live.password == "cloud-pass"
        assert live.disconnected is True
        assert tua._qr_states["live-2fa"].client is None

        class DeadClient:
            async def connect(self):
                return None

            async def sign_in(self, password):
                from telethon.errors import AuthKeyUnregisteredError

                raise AuthKeyUnregisteredError(request=None)

            async def disconnect(self):
                return None

        with patch(
            "app.services.telegram_userbot_auth.create_telegram_client",
            return_value=(DeadClient(), 2040, "hash"),
        ):
            with pytest.raises(TelegramUserbotAuthError, match="QR-сессия истекла") as caught:
                await tua.complete_qr_2fa(
                    api_id=2040,
                    api_hash="hash",
                    session_string="1Astale",
                    password="x",
                )
        assert caught.value.status_code == 422


class TestAccountSmsConnect:
    async def test_sms_verify_without_2fa_password_is_409_not_500(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from telethon.errors import SessionPasswordNeededError
        from app.services.custom import account_connect_service
        from app.services.telegram_userbot_auth import TelegramUserbotAuthError

        token = account_connect_service._create_sms_token(
            automation_id=custom_automation.id,
            api_id=2040,
            api_hash="hash",
            phone_number="+79990001122",
            phone_code_hash="abc",
            pending_session="1Apending",
        )

        class FakeSession:
            def save(self):
                return "1Aaftercode"

        class FakeClient:
            def __init__(self):
                self.session = FakeSession()

            async def connect(self):
                return None

            async def disconnect(self):
                return None

            async def sign_in(self, **kwargs):
                if kwargs.get("password"):
                    return True
                raise SessionPasswordNeededError(request=None)

        monkeypatch.setattr(
            account_connect_service,
            "create_telegram_client",
            lambda **kwargs: (FakeClient(), 2040, "hash"),
        )
        monkeypatch.setattr(
            "app.services.custom.proxy_service.load_telethon_proxy",
            AsyncMock(return_value=(None, None)),
        )

        with pytest.raises(TelegramUserbotAuthError) as caught:
            await account_connect_service.verify_account_sms(
                None,
                custom_automation.id,
                auth_token=token,
                code="12345",
            )
        assert caught.value.status_code == 409
        assert caught.value.extra.get("need_2fa") is True
        assert caught.value.extra.get("auth_token")

        response = await client.post(
            f"/api/custom/automations/{custom_automation.id}/accounts/sms/verify",
            headers={"Authorization": f"Bearer {client_token}"},
            json={"auth_token": token, "code": "12345"},
        )
        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert detail["need_2fa"] is True
        assert "2FA" in detail["message"]
        assert detail["auth_token"]

    async def test_sms_verify_wrong_2fa_password_is_422(self, monkeypatch, custom_automation: CustomAutomation):
        from telethon.errors import PasswordHashInvalidError, SessionPasswordNeededError
        from app.services.custom import account_connect_service
        from app.services.telegram_userbot_auth import TelegramUserbotAuthError

        token = account_connect_service._create_sms_token(
            automation_id=custom_automation.id,
            api_id=2040,
            api_hash="hash",
            phone_number="+79990001122",
            phone_code_hash="abc",
            pending_session="1Apending",
        )

        class FakeSession:
            def save(self):
                return "1Aafter2fa"

        class FakeClient:
            def __init__(self):
                self.session = FakeSession()

            async def connect(self):
                return None

            async def disconnect(self):
                return None

            async def sign_in(self, **kwargs):
                if kwargs.get("password"):
                    raise PasswordHashInvalidError(request=None)
                raise SessionPasswordNeededError(request=None)

        monkeypatch.setattr(
            account_connect_service,
            "create_telegram_client",
            lambda **kwargs: (FakeClient(), 2040, "hash"),
        )
        monkeypatch.setattr(
            "app.services.custom.proxy_service.load_telethon_proxy",
            AsyncMock(return_value=(None, None)),
        )

        with pytest.raises(TelegramUserbotAuthError) as caught:
            await account_connect_service.verify_account_sms(
                None,
                custom_automation.id,
                auth_token=token,
                code="12345",
                password="wrong-cloud",
            )
        assert caught.value.status_code == 422
        assert "облачный пароль" in str(caught.value)
        assert caught.value.extra.get("need_2fa") is True
        assert caught.value.extra.get("auth_token")

    async def test_join_pending_has_custom_automation_symbol(self):
        from app.services.custom import chat_join_service

        assert chat_join_service.CustomAutomation is CustomAutomation


class TestAccountHealthSpamblockAndDelete:
    async def test_spambot_parser(self):
        from app.services.custom.telegram_error_handler import parse_spambot_reply

        assert parse_spambot_reply("Good news, no limits are currently applied to your account.") is False
        assert parse_spambot_reply("Ваш аккаунт свободен от каких-либо ограничений.") is False
        assert parse_spambot_reply(
            "I'm afraid some Telegram users found your messages annoying and have reported them as spam. Your account is now limited."
        ) is True
        assert parse_spambot_reply("На ваш аккаунт наложены некоторые ограничения.") is True
        assert parse_spambot_reply("Restrictions have been lifted from your account.") is False
        assert parse_spambot_reply("Ограничения сняты.") is False
        assert parse_spambot_reply("") is None
        assert parse_spambot_reply("hello") is None

    async def test_spambot_newest_first_and_appeal_buttons(self):
        from app.services.custom.telegram_error_handler import (
            is_spambot_appeal_button,
            spambot_verdict_from_messages,
        )
        from app.services.custom.module_delays import DELAY_MAX_SECONDS

        assert DELAY_MAX_SECONDS == 90 * 60
        from app.services.custom.neurochatting_module_service import normalize_chat_settings
        from app.services.custom.masspriming_module_service import normalize_prime_settings

        chatting = normalize_chat_settings({"delay_before_min": 5400, "delay_before_max": 5400})
        priming = normalize_prime_settings({"delay_min": 5400, "delay_max": 5400})
        assert chatting["delay_before_min"] == DELAY_MAX_SECONDS
        assert chatting["delay_before_max"] == DELAY_MAX_SECONDS
        assert priming["delay_min"] == DELAY_MAX_SECONDS
        assert priming["delay_max"] == DELAY_MAX_SECONDS
        assert (
            spambot_verdict_from_messages(
                [
                    "Good news, no limits are currently applied to your account.",
                    "Your account is now limited.",
                ]
            )
            is False
        )
        assert (
            spambot_verdict_from_messages(
                [
                    "Your account is now limited.",
                    "Good news, no limits are currently applied to your account.",
                ]
            )
            is True
        )
        assert is_spambot_appeal_button("This is a mistake")
        assert is_spambot_appeal_button("Это ошибка")
        assert is_spambot_appeal_button("Submit a complaint")
        assert not is_spambot_appeal_button("Cancel")

    async def test_channel_ban_does_not_mark_account_banned(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.telegram_error_handler import update_account_after_telegram_error

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000011",
            username="chatban",
            encrypted_session="x",
            session_file_path="sessions/chatban.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        kind = await update_account_after_telegram_error(
            test_session, account, Exception("USER_BANNED_IN_CHANNEL")
        )
        assert kind == "unknown_warning"
        await test_session.refresh(account)
        assert account.is_banned is False
        assert account.is_active is True
        assert account.is_channel_banned is False
        assert account.restriction_kind == "write_warning"

    async def test_frozen_account_is_not_spamblock_or_session(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class
        from app.services.custom.rotation_service import select_account_for_action
        from app.services.custom.telegram_error_handler import update_account_after_telegram_error

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000061",
            username="frozenuser",
            encrypted_session="x",
            session_file_path="sessions/frozenuser.session",
            is_active=True,
            is_banned=False,
            account_class=AccountClass.ONE_DAY.value,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        kind = await update_account_after_telegram_error(
            test_session,
            account,
            Exception(
                "You tried to use a method that is not available for frozen accounts "
                "(caused by UpdateProfileRequest)"
            ),
        )
        assert kind == "frozen"
        await test_session.refresh(account)
        assert account.is_frozen is True
        assert account.is_active is True
        assert account.is_banned is False
        assert account.is_spamblocked is False
        selected = await select_account_for_action(test_session, custom_automation.id, "commenting")
        assert selected is None

    async def test_revoked_session_marked_inactive(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        tmp_path,
        monkeypatch,
    ):
        from app.config import settings
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_health_worker import AccountHealthWorker
        from app.services.custom.telegram_error_handler import SessionInvalidError

        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        session_rel = Path("sessions") / str(custom_automation.id) / "revoked.session"
        session_file = tmp_path / session_rel
        session_file.parent.mkdir(parents=True, exist_ok=True)
        session_file.write_bytes(b"SQLite format 3\x00" + b"\x00" * 32)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000012",
            username="revokeduser",
            encrypted_session="x",
            session_file_path=str(session_rel).replace("\\", "/"),
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        account_id = account.id

        class _FakeClient:
            async def __aenter__(self):
                raise SessionInvalidError("Session is not authorized")

            async def __aexit__(self, *args):
                return False

        fake = _FakeClient()
        mock_cls = MagicMock()
        mock_cls.return_value = fake
        mock_cls.for_account.return_value = fake
        with patch(
            "app.services.custom.account_health_worker.TelegramAccountClient",
            mock_cls,
        ), patch(
            "app.services.custom.account_health_worker.asyncio.sleep",
            new=AsyncMock(),
        ):
            result = await AccountHealthWorker().process_account(
                test_session, custom_automation.id, account_id
            )
        assert result["status"] == "session_invalid"
        test_session.expire_all()
        saved = await test_session.get(SocialAccount, account_id)
        assert saved.is_active is False
        assert saved.is_banned is False

    async def test_delete_account(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
    ):
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000013",
            username="todelete",
            encrypted_session="x",
            session_file_path="sessions/todelete.session",
            is_active=True,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        account_id = account.id
        response = await client.delete(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account_id}",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 204, response.text
        test_session.expire_all()
        assert await test_session.get(SocialAccount, account_id) is None

    async def test_manual_spamblock_check_marks_account(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
    ):
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000014",
            username="spamcheck",
            encrypted_session="x",
            session_file_path="sessions/spamcheck.session",
            is_active=True,
            is_spamblocked=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        account_id = account.id
        automation_id = custom_automation.id

        class _FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def check_spamblock(self, *, force=False):
                del force
                return {"spamblocked": True, "source": "spambot", "raw": "Your account is now limited."}

            async def appeal_temporary_spamblock(self):
                return {"spamblocked": True, "source": "spambot_appeal", "appealed": True, "raw": "Your account is now limited."}

        fake = _FakeClient()
        mock_cls = MagicMock()
        mock_cls.for_account.return_value = fake
        with patch("app.services.custom.account_health_worker.TelegramAccountClient", mock_cls):
            response = await client.post(
                f"/api/custom/automations/{automation_id}/accounts/{account_id}/spamblock-check",
                headers={"Authorization": f"Bearer {client_token}"},
            )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["spamblocked"] is True
        assert data["account"]["is_spamblocked"] is True
        assert "лимит" in data["detail"].lower() or "спамблок" in data["detail"].lower()
        test_session.expire_all()
        saved = await test_session.get(SocialAccount, account_id)
        assert saved.is_spamblocked is True
        assert saved.spamblock_checked_at is not None

    async def test_manual_spamblock_check_clears_flag(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
    ):
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000015",
            username="cleanspam",
            encrypted_session="x",
            session_file_path="sessions/cleanspam.session",
            is_active=True,
            is_spamblocked=True,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        account_id = account.id
        automation_id = custom_automation.id

        class _FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def check_spamblock(self, *, force=False):
                del force
                return {
                    "spamblocked": False,
                    "source": "spambot",
                    "raw": "Good news, no limits are currently applied to your account.",
                    "classification": {"kind": "none", "blocked": False, "until": None, "detail": "ok"},
                }

        fake = _FakeClient()
        mock_cls = MagicMock()
        mock_cls.for_account.return_value = fake
        with patch("app.services.custom.account_health_worker.TelegramAccountClient", mock_cls):
            response = await client.post(
                f"/api/custom/automations/{automation_id}/accounts/{account_id}/spamblock-check",
                headers={"Authorization": f"Bearer {client_token}"},
            )
        assert response.status_code == 200, response.text
        assert response.json()["spamblocked"] is False
        assert response.json()["account"]["is_spamblocked"] is False
        test_session.expire_all()
        saved = await test_session.get(SocialAccount, account_id)
        assert saved.is_spamblocked is False

    async def test_manual_spamblock_check_requires_session(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
    ):
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000016",
            username="nosession",
            encrypted_session="x",
            session_file_path=None,
            is_active=True,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        response = await client.post(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}/spamblock-check",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 422

    async def test_manual_spamblock_check_session_error_is_not_500(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
    ):
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.telegram_error_handler import SessionInvalidError

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000017",
            username="spamcrash",
            encrypted_session="x",
            session_file_path="sessions/spamcrash.session",
            is_active=True,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        account_id = account.id
        automation_id = custom_automation.id

        class _BoomClient:
            async def __aenter__(self):
                raise SessionInvalidError("session dead")

            async def __aexit__(self, *args):
                return False

        mock_cls = MagicMock()
        mock_cls.for_account.return_value = _BoomClient()
        with patch("app.services.custom.account_health_worker.TelegramAccountClient", mock_cls):
            response = await client.post(
                f"/api/custom/automations/{automation_id}/accounts/{account_id}/spamblock-check",
                headers={"Authorization": f"Bearer {client_token}"},
            )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["detail"]
        assert data["account"]["id"] == account_id


class TestAccountProfile:
    async def test_account_list_includes_avatar_and_bio(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
    ):
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000040",
            username="face",
            display_name="Иван Тестов",
            bio="Короткое био",
            current_bio="Короткое био",
            avatar_file_path="avatars/1/40.jpg",
            avatar_url="/media/avatars/1/40.jpg",
            encrypted_session="x",
            session_file_path="sessions/face.session",
            is_active=True,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        response = await client.get(
            f"/api/custom/automations/{custom_automation.id}/accounts",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 200, response.text
        item = next(row for row in response.json()["items"] if row["id"] == account.id)
        assert item["display_name"] == "Иван Тестов"
        assert item["bio"] == "Короткое био"
        assert item["avatar_url"] == "/media/avatars/1/40.jpg"

    async def test_patch_display_name(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
    ):
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000041",
            username="rename",
            display_name="Старое",
            encrypted_session="x",
            session_file_path="sessions/rename.session",
            is_active=True,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()

        async def fake_update(session, automation_id, social_account, display_name):
            social_account.display_name = display_name
            return display_name

        with patch(
            "app.router_custom.automation_router.update_account_display_name",
            fake_update,
        ):
            response = await client.patch(
                f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}",
                headers={"Authorization": f"Bearer {client_token}"},
                json={"display_name": "Новое Имя"},
            )
        assert response.status_code == 200, response.text
        assert response.json()["display_name"] == "Новое Имя"

    async def test_patch_bio(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
    ):
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000042",
            username="bioedit",
            display_name="Имя",
            bio="Старое",
            current_bio="Старое",
            encrypted_session="x",
            session_file_path="sessions/bioedit.session",
            is_active=True,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()

        async def fake_bio(session, automation_id, social_account, bio):
            social_account.bio = bio
            social_account.current_bio = bio
            return bio

        with patch(
            "app.router_custom.automation_router.update_account_bio",
            fake_bio,
        ):
            response = await client.patch(
                f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}",
                headers={"Authorization": f"Bearer {client_token}"},
                json={"bio": "Новое описание"},
            )
        assert response.status_code == 200, response.text
        assert response.json()["bio"] == "Новое описание"

    async def test_bulk_worker_exposes_process_accounts(self):
        from app.services.custom.bulk_profile_service import BulkProfileUpdateWorker

        assert callable(BulkProfileUpdateWorker().process_accounts)

    async def test_restore_encrypted_session_and_copy(self, tmp_path):
        from app.services.account_pool_service import encrypt_session_bytes
        from app.services.custom.telegram_account_client import (
            copy_session_bundle,
            restore_encrypted_session_file,
            session_file_has_auth_key,
        )

        payload = encrypt_session_bytes(b"SQLite format 3\x00" + b"\x00" * 64)
        dest = tmp_path / "account.session"
        wal = Path(str(dest) + "-wal")
        wal.write_bytes(b"stale")
        assert restore_encrypted_session_file(payload, dest) is True
        assert dest.read_bytes().startswith(b"SQLite format 3\x00")
        assert not wal.exists()
        other = tmp_path / "copy.session"
        copy_session_bundle(dest, other)
        assert other.is_file()
        assert session_file_has_auth_key(dest) is False


class TestAccountAuthorizations:
    async def test_serialize_and_list_terminate(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
        monkeypatch,
    ):
        from types import SimpleNamespace
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom import account_authorizations_service as svc
        from app.services.custom.account_authorizations_service import serialize_authorization

        current = serialize_authorization(SimpleNamespace(
            hash=0, current=True, device_model="UBT", platform="Desktop",
            app_name="Telegram Desktop", app_version="5.0", ip="1.1.1.1",
            country="FI", region="Uusimaa", date_created=1700000000, date_active=1700000100,
        ))
        extra = serialize_authorization(SimpleNamespace(
            hash=9911, current=False, device_model="iPhone", platform="iOS",
            app_name="Telegram iOS", app_version="10", ip="8.8.8.8",
            country="RU", region="Moscow", date_created=1700000000, date_active=1700000200,
        ))
        assert current["can_terminate"] is False
        assert extra["can_terminate"] is True
        assert extra["place"] == "RU, Moscow"

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000991",
            username="sesslist",
            encrypted_session="x",
            session_file_path="sessions/sesslist.session",
            is_active=True,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()

        auths = [
            SimpleNamespace(hash=0, current=True, device_model="UBT", platform="Desktop",
                            app_name="UBT", app_version="1", ip="1.1.1.1", country="FI",
                            region="", date_created=1, date_active=2),
            SimpleNamespace(hash=9911, current=False, device_model="iPhone", platform="iOS",
                            app_name="Telegram", app_version="10", ip="8.8.8.8", country="RU",
                            region="Moscow", date_created=1, date_active=2),
        ]

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def __call__(self, request):
                name = type(request).__name__
                if name == "GetAuthorizationsRequest":
                    return SimpleNamespace(authorizations=list(auths))
                if name == "ResetAuthorizationRequest":
                    assert int(request.hash) == 9911
                    auths[:] = [item for item in auths if int(item.hash) != 9911]
                    return True
                raise AssertionError(name)

        monkeypatch.setattr(svc.TelegramAccountClient, "for_account", lambda *_args, **_kwargs: FakeClient())

        listed = await client.get(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}/authorizations",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["count"] == 2
        assert body["account"]["telegram_session_count"] == 2
        hashes = {item["hash"] for item in body["items"]}
        assert hashes == {"0", "9911"}

        blocked = await client.delete(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}/authorizations/0",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert blocked.status_code == 422

        removed = await client.delete(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}/authorizations/9911",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert removed.status_code == 200, removed.text
        assert removed.json()["count"] == 1
        assert removed.json()["items"][0]["current"] is True

        paused = await client.post(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}/session-guard/pause?minutes=15",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert paused.status_code == 200, paused.text
        assert paused.json()["paused_until"]
        await test_session.refresh(account)
        assert account.session_guard_paused_until is not None

        adopted = await client.post(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}/session-guard/adopt",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert adopted.status_code == 200, adopted.text
        await test_session.refresh(account)
        assert account.session_guard_paused_until is None
        assert account.known_auth_hashes == ["0"]

    async def test_intercept_pool_stays_out_of_farm_until_adopt(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
        monkeypatch,
    ):
        from datetime import datetime
        from types import SimpleNamespace

        from app.services.account_pool_service import get_or_create_default_pool, get_or_create_intercept_pool
        from app.services.custom import account_session_guard_service as guard_svc

        farm = await get_or_create_default_pool(test_session, custom_automation.id)
        intercept = await get_or_create_intercept_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000993",
            username="stolen",
            encrypted_session="x",
            session_file_path="sessions/stolen.session",
            is_active=True,
            origin="intercept",
            intercept_reauthorized_at=datetime.utcnow().replace(tzinfo=None),
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=intercept.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()

        farm_list = await client.get(
            f"/api/custom/automations/{custom_automation.id}/accounts",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        intercept_list = await client.get(
            f"/api/custom/automations/{custom_automation.id}/accounts?pool=intercept",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert farm_list.status_code == 200
        assert intercept_list.status_code == 200
        assert account.id not in {item["id"] for item in farm_list.json()["items"]}
        assert account.id in {item["id"] for item in intercept_list.json()["items"]}

        auths = [
            SimpleNamespace(hash=0, current=True, device_model="UBT", platform="Desktop",
                            app_name="UBT", app_version="1", ip="1.1.1.1", country="FI",
                            region="", date_created=1, date_active=2),
        ]

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def __call__(self, request):
                if type(request).__name__ == "GetAuthorizationsRequest":
                    return SimpleNamespace(authorizations=list(auths))
                raise AssertionError(type(request).__name__)

        monkeypatch.setattr(guard_svc.TelegramAccountClient, "for_account", lambda *_args, **_kwargs: FakeClient())

        adopted = await client.post(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}/session-guard/adopt",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert adopted.status_code == 200, adopted.text
        await test_session.refresh(account)
        assert account.origin == "farm"
        farm_after = await client.get(
            f"/api/custom/automations/{custom_automation.id}/accounts",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        intercept_after = await client.get(
            f"/api/custom/automations/{custom_automation.id}/accounts?pool=intercept",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert account.id in {item["id"] for item in farm_after.json()["items"]}
        assert account.id not in {item["id"] for item in intercept_after.json()["items"]}

    async def test_intercept_adopt_waits_for_reauth(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
    ):
        from app.services.account_pool_service import get_or_create_intercept_pool

        intercept = await get_or_create_intercept_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000994",
            username="held",
            encrypted_session="x",
            session_file_path="sessions/held.session",
            is_active=True,
            origin="intercept",
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=intercept.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()

        listing = await client.get(
            f"/api/custom/automations/{custom_automation.id}/accounts?pool=intercept",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert listing.status_code == 200
        item = next(row for row in listing.json()["items"] if row["id"] == account.id)
        assert item["intercept_stage"] == "hold"
        assert "Холд 24 часа" in item["intercept_labels"]
        assert item["intercept_can_adopt"] is False

        adopted = await client.post(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}/session-guard/adopt",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert adopted.status_code == 422

    async def test_list_authorizations_without_session(
        self,
        client: AsyncClient,
        client_token: str,
        custom_automation: CustomAutomation,
        test_session: AsyncSession,
    ):
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000992",
            username="nosess",
            encrypted_session="",
            session_file_path=None,
            is_active=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        response = await client.get(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}/authorizations",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 422


class TestAccountRolesWarmupAndLab:
    async def _add_account(
        self,
        session: AsyncSession,
        automation: CustomAutomation,
        *,
        account_class: str,
        username: str,
        phone: str,
        roles=None,
        warmup_status: str = "idle",
    ) -> SocialAccount:
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(session, automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number=phone,
            username=username,
            display_name=username,
            account_class=account_class,
            encrypted_session="mock_encrypted_session",
            session_file_path=f"sessions/{username}.session",
            is_active=True,
            is_banned=False,
        )
        session.add(account)
        await session.flush()
        session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=account_class,
                custom_automation_id=automation.id,
                roles=list(roles or []),
                warmup_status=warmup_status,
            )
        )
        await session.commit()
        await session.refresh(account)
        return account

    async def test_live_account_is_eligible_for_task_actions(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.rotation_service import select_account_for_action

        await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.ONE_DAY.value,
            username="task_acc",
            phone="+79991000001",
            roles=["shilling"],
        )
        shill = await select_account_for_action(test_session, custom_automation.id, "shilling")
        comment = await select_account_for_action(test_session, custom_automation.id, "commenting")
        assert shill is not None and shill.username == "task_acc"
        assert comment is not None and comment.username == "task_acc"

    async def test_empty_roles_still_run_tasks(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.rotation_service import select_account_for_action

        account = await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.ONE_DAY.value,
            username="class_neuro",
            phone="+79991000002",
            roles=[],
        )
        assert await select_account_for_action(test_session, custom_automation.id, "commenting") is not None
        assert await select_account_for_action(test_session, custom_automation.id, "shilling") is not None
        assert await select_account_for_action(test_session, custom_automation.id, "dm") is not None
        joined = await select_account_for_action(
            test_session, custom_automation.id, "prepare_join", consume_quota=False
        )
        assert joined is not None
        assert joined.id == account.id

    async def test_warmup_blocks_production_but_allows_join(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.rotation_service import select_account_for_action

        await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.ONE_DAY.value,
            username="warming_acc",
            phone="+79991000003",
            roles=["neurocommenting"],
            warmup_status="rest",
        )
        assert await select_account_for_action(test_session, custom_automation.id, "commenting") is None
        joined = await select_account_for_action(
            test_session, custom_automation.id, "prepare_join", consume_quota=False
        )
        assert joined is not None

    async def test_account_api_has_no_roles_or_class(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        account = await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.MID.value,
            username="role_patch",
            phone="+79991000004",
        )
        headers = {"Authorization": f"Bearer {client_token}"}
        refused = await client.patch(
            f"/api/custom/automations/{custom_automation.id}/accounts/{account.id}",
            headers=headers,
            json={"roles": ["neurocommenting", "dmp", "shilling"]},
        )
        assert refused.status_code == 400, refused.text
        listed = await client.get(
            f"/api/custom/automations/{custom_automation.id}/accounts",
            headers=headers,
        )
        assert listed.status_code == 200, listed.text
        item = next(row for row in listed.json()["items"] if row["id"] == account.id)
        assert "roles" not in item
        assert "assigned_class" not in item

    async def test_fixed_shilling_phrases_from_prompt(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import CustomPrompt, PromptType
        from app.services.custom.shilling_service import encode_shilling_lines, generate_shilling_dialogue

        prompt = await test_session.scalar(
            select(CustomPrompt).where(
                CustomPrompt.custom_automation_id == custom_automation.id,
                CustomPrompt.prompt_type == PromptType.SHILLING.value,
            )
        )
        prompt.content = encode_shilling_lines("Это вопрос?", "Это ответ.")
        await test_session.commit()
        setup, reply = await generate_shilling_dialogue(
            test_session, custom_automation, chat_title="Demo"
        )
        assert setup == "Это вопрос?"
        assert reply == "Это ответ."

    async def test_default_shilling_prompt_is_json_pair(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import CustomPrompt, PromptType
        from app.services.custom.shilling_service import generate_shilling_dialogue, parse_shilling_lines

        row = await test_session.scalar(
            select(CustomPrompt).where(
                CustomPrompt.custom_automation_id == custom_automation.id,
                CustomPrompt.prompt_type == PromptType.SHILLING.value,
            )
        )
        setup, reply = parse_shilling_lines(row.content)
        assert setup
        assert reply
        generated = await generate_shilling_dialogue(test_session, custom_automation, chat_title="x")
        assert generated == (setup, reply)

    async def test_process_shilling_skips_lab_chat(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.shilling_service import process_shilling_chat

        chat = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            external_chat_id="lab-shill",
            title="Lab chat",
            chat_type="chat",
            mode="shilling",
            source="test",
            join_status="joined",
            is_active=True,
        )
        test_session.add(chat)
        await test_session.commit()
        custom_automation.is_shilling_enabled = True
        result = await process_shilling_chat(test_session, custom_automation, chat)
        assert result["status"] == "skipped"
        assert result["reason"] == "lab"

    async def test_join_rate_limit_is_three_to_five_minutes(self):
        from app.services.custom.chat_join_service import (
            JOIN_DELAY_MAX_SECONDS,
            JOIN_DELAY_MIN_SECONDS,
            _sleep_between_joins,
        )

        delays = []

        async def sleeper(seconds):
            delays.append(seconds)

        with patch("app.services.custom.chat_join_service.random.uniform", return_value=97):
            await _sleep_between_joins(rate_limit=True, sleeper=sleeper)
            await _sleep_between_joins(rate_limit=False, sleeper=sleeper)
        assert delays == [97]
        assert JOIN_DELAY_MIN_SECONDS == 3600
        assert JOIN_DELAY_MAX_SECONDS == 18000

    async def test_join_loaded_skips_lab_and_can_disable_delay(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.chat_join_service import join_loaded_chats_for_accounts

        await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.ONE_DAY.value,
            username="joiner",
            phone="+79991000005",
        )
        lab = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            external_chat_id="lab-join",
            title="Lab channel",
            chat_type="channel",
            mode="neurocommenting",
            source="test",
            join_status="pending",
            is_active=True,
        )
        prod = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            external_chat_id="prod-join",
            title="Prod chat",
            chat_type="chat",
            mode="monitoring",
            source="manual",
            join_status="pending",
            is_active=True,
        )
        test_session.add_all([lab, prod])
        await test_session.commit()
        delays = []

        async def sleeper(seconds):
            delays.append(seconds)

        async def fake_join(session, chat_target, account):
            return {"status": "joined", "joined_at": None, "joined_by_account_id": account.id}

        with patch(
            "app.services.custom.chat_join_service._try_join_chat",
            new=AsyncMock(side_effect=fake_join),
        ):
            with patch(
                "app.services.custom.chat_join_service._reset_lab_join_queue",
                new=AsyncMock(return_value=0),
            ):
                skipped = await join_loaded_chats_for_accounts(
                    test_session, custom_automation.id, rate_limit=False, sleeper=sleeper
                )
                assert skipped["chats"] == 1
                assert skipped["joined_pairs"] >= 1
                assert delays == []
                included = await join_loaded_chats_for_accounts(
                    test_session,
                    custom_automation.id,
                    include_lab=True,
                    rate_limit=False,
                    sleeper=sleeper,
                )
        assert included["chats"] == 2
        assert included["joined_pairs"] >= 1

    async def test_warmup_enrolls_only_after_flag(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.account_pool_service import _create_social_account, get_or_create_default_pool

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        custom_automation.account_warmup_enabled = False
        await test_session.commit()
        first = await _create_social_account(
            test_session,
            custom_automation.id,
            pool.id,
            provider="telegram",
            phone_number="+79991000006",
            username="before_flag",
            display_name="before_flag",
            encrypted_session="x",
            session_file_path="sessions/before_flag.session",
        )
        await test_session.commit()
        first_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == first.id)
        )
        assert first_pool.warmup_status == "idle"

        custom_automation.account_warmup_enabled = True
        await test_session.commit()
        second = await _create_social_account(
            test_session,
            custom_automation.id,
            pool.id,
            provider="telegram",
            phone_number="+79991000007",
            username="after_flag",
            display_name="after_flag",
            encrypted_session="x",
            session_file_path="sessions/after_flag.session",
        )
        await test_session.commit()
        second_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == second.id)
        )
        assert second_pool.warmup_status == "rest"
        await test_session.refresh(first_pool)
        assert first_pool.warmup_status == "idle"

    async def test_warmup_due_next_moscow_day(self):
        from datetime import date, datetime, timezone

        from app.services.custom.account_warmup_service import _due_for_dialog

        pool = PoolAccount(
            custom_automation_id=1,
            account_pool_id=1,
            social_account_id=1,
            warmup_status="rest",
            warmup_started_at=datetime(2026, 9, 1, 12, 0),
        )
        with patch(
            "app.services.custom.account_warmup_service._moscow_date",
            side_effect=lambda value=None: date(2026, 9, 1) if value is None else date(2026, 9, 1),
        ):
            assert _due_for_dialog(pool) is False
        with patch(
            "app.services.custom.account_warmup_service._moscow_date",
            side_effect=lambda value=None: date(2026, 9, 2) if value is None else date(2026, 9, 1),
        ):
            assert _due_for_dialog(pool) is True
        pool.warmup_status = "warming"
        pool.warmup_last_dialog_at = datetime(2026, 9, 2, 12, 0, tzinfo=timezone.utc).replace(tzinfo=None)
        with patch(
            "app.services.custom.account_warmup_service._moscow_date",
            side_effect=lambda value=None: date(2026, 9, 3) if value is None else date(2026, 9, 2),
        ):
            assert _due_for_dialog(pool) is True

    async def test_client_cannot_open_test_or_warmup(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        client_token: str,
        admin_token: str,
    ):
        headers = {"Authorization": f"Bearer {client_token}"}
        admin = {"Authorization": f"Bearer {admin_token}"}
        denied = await client.get(f"/api/custom/automations/{custom_automation.id}/test", headers=headers)
        assert denied.status_code == 401
        start = await client.post(
            f"/api/custom/automations/{custom_automation.id}/accounts/warmup/start",
            headers=headers,
        )
        assert start.status_code == 401
        opened = await client.get(f"/api/custom/automations/{custom_automation.id}/test", headers=admin)
        assert opened.status_code == 200
        started = await client.post(
            f"/api/custom/automations/{custom_automation.id}/accounts/warmup/start",
            headers=admin,
        )
        assert started.status_code == 200
        assert started.json()["account_warmup_enabled"] is True

    async def test_client_cannot_change_warmup_usernames(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
        admin_token: str,
    ):
        custom_automation.account_warmup_usernames = ["secret_peer"]
        custom_automation.account_warmup_messages = ["Привет", "Как дела?"]
        await test_session.commit()
        patched = await client.patch(
            f"/api/custom/automations/{custom_automation.id}/settings",
            headers={"Authorization": f"Bearer {client_token}"},
            json={"account_warmup_usernames": ["hacked"]},
        )
        assert patched.status_code == 200
        client_view = patched.json()
        assert client_view.get("account_warmup_usernames") in ([], None)
        admin_view = await client.get(
            f"/api/custom/automations/{custom_automation.id}/settings",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert admin_view.status_code == 200
        assert admin_view.json()["account_warmup_usernames"] == ["secret_peer"]

    async def test_lab_chats_are_hidden_from_chat_list(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        test_session.add_all(
            [
                ChatTarget(
                    custom_automation_id=custom_automation.id,
                    provider="telegram",
                    external_chat_id="hidden-lab",
                    title="Lab hidden",
                    chat_type="channel",
                    mode="neurocommenting",
                    source="test",
                    join_status="joined",
                    is_active=True,
                ),
                ChatTarget(
                    custom_automation_id=custom_automation.id,
                    provider="telegram",
                    external_chat_id="visible-prod",
                    title="Visible prod",
                    chat_type="chat",
                    mode="monitoring",
                    source="manual",
                    join_status="joined",
                    is_active=True,
                ),
            ]
        )
        await test_session.commit()
        response = await client.get(
            f"/api/custom/automations/{custom_automation.id}/chats",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "Lab hidden" not in titles
        assert "Visible prod" in titles

    async def test_admin_can_save_lab_targets(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        admin_token: str,
    ):
        async def fake_create(session, automation_id, raw_link, mode=None):
            chat_type = "channel" if (mode or "") == "neurocommenting" else "chat"
            chat = ChatTarget(
                custom_automation_id=automation_id,
                provider="telegram",
                invite_link=raw_link,
                title=raw_link,
                chat_type=chat_type,
                mode=mode or "inactive",
                source="manual",
                join_status="pending",
                is_active=True,
            )
            session.add(chat)
            await session.commit()
            await session.refresh(chat)
            return chat

        class _Entity:
            def __init__(self, username, *, broadcast=False):
                self.id = abs(hash(username)) % 10_000_000
                self.title = username
                self.username = username
                self.broadcast = broadcast
                self.megagroup = not broadcast

        async def fake_preview(session, automation_id, parsed):
            return _Entity(parsed.value, broadcast=True)

        with patch("app.services.custom.test_lab_service.create_chat_from_link", fake_create):
            with patch("app.services.custom.test_lab_service.preview_chat_entity", fake_preview):
                response = await client.patch(
                    f"/api/custom/automations/{custom_automation.id}/test",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={"channel_username": "@demochan", "chat_username": "@demochat"},
                )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["channel_username"] == "demochan"
        assert data["chat_username"] == "demochat"
        assert data["channel"] is not None
        assert data["chat"] is not None

    async def test_join_saves_targets_and_returns_status(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        admin_token: str,
    ):
        async def fake_create(session, automation_id, raw_link, mode=None):
            chat_type = "channel" if (mode or "") == "neurocommenting" else "chat"
            chat = ChatTarget(
                custom_automation_id=automation_id,
                provider="telegram",
                invite_link=raw_link,
                title=raw_link,
                chat_type=chat_type,
                mode=mode or "inactive",
                source="test",
                join_status="pending",
                is_active=True,
            )
            session.add(chat)
            await session.commit()
            await session.refresh(chat)
            return chat

        class _Entity:
            def __init__(self, username, *, broadcast=False):
                self.id = abs(hash(username)) % 10_000_000
                self.title = username
                self.username = username
                self.broadcast = broadcast
                self.megagroup = not broadcast

        async def fake_preview(session, automation_id, parsed):
            return _Entity(parsed.value, broadcast=True)

        with patch("app.services.custom.test_lab_service.create_chat_from_link", fake_create):
            with patch("app.services.custom.test_lab_service.preview_chat_entity", fake_preview):
                with patch(
                    "app.services.custom.test_lab_service.join_loaded_chats_for_accounts",
                    new=AsyncMock(
                        return_value={
                            "joined_chats": 2,
                            "chats": 2,
                            "joined_pairs": 4,
                            "full_targets": 2,
                            "accounts": 2,
                            "attempts": 4,
                            "per_target": [
                                {"title": "demochan", "joined": 2, "total": 2},
                                {"title": "demochat", "joined": 2, "total": 2},
                            ],
                        }
                    ),
                ):
                    response = await client.post(
                        f"/api/custom/automations/{custom_automation.id}/test/join",
                        headers={"Authorization": f"Bearer {admin_token}"},
                        json={"channel_username": "@demochan", "chat_username": "@demochat"},
                    )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["ok"] is True
        assert data["status"] == "success"
        assert "аккаунтов" in data["detail"]

    async def test_join_returns_error_when_chat_not_found(
        self,
        client: AsyncClient,
        custom_automation: CustomAutomation,
        admin_token: str,
    ):
        async def fake_create(session, automation_id, raw_link, mode=None):
            if "badchat" in str(raw_link).lower():
                raise ValueError("Такого чата или канала нет")
            chat_type = "channel" if (mode or "") == "neurocommenting" else "chat"
            chat = ChatTarget(
                custom_automation_id=automation_id,
                provider="telegram",
                invite_link=raw_link,
                title=raw_link,
                chat_type=chat_type,
                mode=mode or "inactive",
                source="test",
                join_status="pending",
                is_active=True,
            )
            session.add(chat)
            await session.commit()
            await session.refresh(chat)
            return chat

        with patch("app.services.custom.test_lab_service.preview_chat_entity", new=AsyncMock(return_value=object())), patch(
            "app.services.custom.test_lab_service.create_chat_from_link", new=AsyncMock(side_effect=fake_create)
        ):
            response = await client.post(
                f"/api/custom/automations/{custom_automation.id}/test/join",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"channel_username": "@goodchan", "chat_username": "@badchat"},
            )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["ok"] is False
        assert data["status"] == "error"
        assert "badchat" in data["detail"].lower()

    async def test_channel_watch_reacts_to_new_post(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from types import SimpleNamespace

        from app.services.custom.test_lab_service import (
            CHANNEL_ACTIVITY_NEURO,
            reset_channel_watches,
            start_channel_activity,
        )

        reset_channel_watches()
        custom_automation.test_channel_username = "demochan"
        channel = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="@demochan",
            title="Demo channel",
            chat_type="channel",
            mode="neurocommenting",
            source="test",
            join_status="joined",
            is_active=True,
        )
        test_session.add(channel)
        await test_session.commit()
        await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.ONE_DAY.value,
            username="neuro_watch",
            phone="+79991000008",
            roles=["neurocommenting"],
        )

        posts = [SimpleNamespace(id=1, text="old post")]

        async def fake_list_posts(_session, _automation, _channel, limit=20):
            return posts[:limit]

        async def fake_react(session, automation, chat, post, activity):
            return {
                "ok": True,
                "status": "success",
                "detail": "Комментарий оставлен.",
                "post_id": int(post.id),
            }

        class SessionMaker:
            def __init__(self, session):
                self.session = session

            def __call__(self):
                return self

            async def __aenter__(self):
                return self.session

            async def __aexit__(self, *_args):
                return False

        with patch(
            "app.services.custom.test_lab_service._list_channel_posts",
            new=AsyncMock(side_effect=fake_list_posts),
        ), patch(
            "app.services.custom.test_lab_service._lab_target_ready",
            new=AsyncMock(return_value=(True, 1, 1)),
        ):
            started = await start_channel_activity(
                test_session,
                custom_automation,
                CHANNEL_ACTIVITY_NEURO,
                wait_seconds=2,
                poll_seconds=1,
                spawn=False,
            )
            assert started["status"] == "waiting"
            posts.append(SimpleNamespace(id=2, text="fresh post"))
            with patch(
                "app.services.custom.test_lab_service._react_to_post",
                new=AsyncMock(side_effect=fake_react),
            ), patch(
                "app.alembic.database.async_session_maker",
                SessionMaker(test_session),
            ):
                from app.services.custom.test_lab_service import _run_channel_watch

                await _run_channel_watch(
                    custom_automation.id,
                    channel.id,
                    CHANNEL_ACTIVITY_NEURO,
                    wait_seconds=2,
                    poll_seconds=1,
                    list_posts=fake_list_posts,
                    sleeper=AsyncMock(),
                )
        from app.services.custom.test_lab_service import current_channel_watch

        watch = current_channel_watch(custom_automation.id)
        assert watch is not None
        assert watch["status"] == "success"
        assert watch["ok"] is True
        assert watch["post_id"] == 2
        reset_channel_watches()

    async def test_channel_watch_times_out(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from types import SimpleNamespace

        from app.services.custom.test_lab_service import (
            CHANNEL_ACTIVITY_SHILLING,
            reset_channel_watches,
            start_channel_activity,
            _run_channel_watch,
        )

        reset_channel_watches()
        custom_automation.test_channel_username = "demochan"
        channel = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="@demochan",
            title="Demo channel",
            chat_type="channel",
            mode="neurocommenting",
            source="test",
            join_status="joined",
            is_active=True,
        )
        test_session.add(channel)
        await test_session.commit()
        await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.SHILLING.value,
            username="shill_a",
            phone="+79991000009",
            roles=["shilling"],
        )
        await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.SHILLING.value,
            username="shill_b",
            phone="+79991000010",
            roles=["shilling"],
        )

        posts = [SimpleNamespace(id=1, text="only post")]

        async def fake_list_posts(_session, _automation, _channel, limit=20):
            return posts[:limit]

        class SessionMaker:
            def __init__(self, session):
                self.session = session

            def __call__(self):
                return self

            async def __aenter__(self):
                return self.session

            async def __aexit__(self, *_args):
                return False

        with patch(
            "app.services.custom.test_lab_service._list_channel_posts",
            new=AsyncMock(side_effect=fake_list_posts),
        ), patch(
            "app.alembic.database.async_session_maker",
            SessionMaker(test_session),
        ), patch(
            "app.services.custom.test_lab_service._lab_target_ready",
            new=AsyncMock(return_value=(True, 2, 2)),
        ):
            await start_channel_activity(
                test_session,
                custom_automation,
                CHANNEL_ACTIVITY_SHILLING,
                wait_seconds=1,
                poll_seconds=1,
                spawn=False,
            )
            await _run_channel_watch(
                custom_automation.id,
                channel.id,
                CHANNEL_ACTIVITY_SHILLING,
                wait_seconds=1,
                poll_seconds=1,
                list_posts=fake_list_posts,
                sleeper=AsyncMock(),
            )
        from app.services.custom.test_lab_service import current_channel_watch

        watch = current_channel_watch(custom_automation.id)
        assert watch is not None
        assert watch["status"] == "timeout"
        assert watch["ok"] is False
        reset_channel_watches()

    async def test_neurocommenting_prompt_render_keeps_json_schema(self):
        from app.services.custom.neurocommenting_service import DEFAULT_NEUROCOMMENTING_PROMPT
        from app.services.custom.prompt_service import render_prompt

        rendered = render_prompt(
            DEFAULT_NEUROCOMMENTING_PROMPT,
            {"post_text": "Тестовый пост", "chat_title": "Канал"},
        )
        assert "Тестовый пост" in rendered
        assert "Канал" in rendered
        assert '"comment"' in rendered

    async def test_seo_trigger_prompt_render_keeps_json_schema(self):
        from app.alembic.prompt_data.seo_saas_prompts import SEO_SAAS_PROMPTS
        from app.services.custom.chat_monitoring_service import _response_text_from_llm
        from app.services.custom.prompt_service import render_prompt

        rendered = render_prompt(
            SEO_SAAS_PROMPTS["chat_monitoring_trigger"]["content"],
            {"text": "Нужно сео продвижение, кто может помочь?"},
        )
        assert "Нужно сео продвижение" in rendered
        assert '"is_lead"' in rendered
        assert _response_text_from_llm('{"message": "Могу подсказать по SEO"}') == "Могу подсказать по SEO"
        assert _response_text_from_llm("Просто текст") == "Просто текст"

    async def test_serialize_lab_finds_channel_by_mode_not_only_broadcast_type(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.custom.test_lab_service import list_lab_chats, serialize_lab

        custom_automation.test_channel_username = "seojarvistest"
        custom_automation.test_chat_username = "seojarvistestchat"
        test_session.add(
            ChatTarget(
                custom_automation_id=custom_automation.id,
                provider="telegram",
                invite_link="https://t.me/seojarvistest",
                title="SEO Jarvis Test",
                chat_type="chat",
                mode="neurocommenting",
                source="test",
                join_status="joined",
                is_active=True,
            )
        )
        test_session.add(
            ChatTarget(
                custom_automation_id=custom_automation.id,
                provider="telegram",
                invite_link="https://t.me/seojarvistestchat",
                title="SEO Jarvis Chat",
                chat_type="chat",
                mode="shilling",
                source="test",
                join_status="joined",
                is_active=True,
            )
        )
        await test_session.commit()
        chats = await list_lab_chats(test_session, custom_automation.id)
        data = serialize_lab(custom_automation, chats)
        assert data["channel"] is not None
        assert data["chat"] is not None
        assert "seojarvistest" in (data["channel"]["username"] or "")
        assert data["channel"]["join_status"] == "joined"

    async def test_simulate_dmp_does_not_duplicate_lead_id(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.custom.test_lab_service import simulate_dmp

        await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.TRUSTED.value,
            username="dmp_sender",
            phone="+79991000011",
            roles=["dmp"],
        )
        target = await self._add_account(
            test_session,
            custom_automation,
            account_class=AccountClass.ONE_DAY.value,
            username="dmp_target",
            phone="+79991000012",
            roles=[],
        )

        async def fake_process(_session, _automation, lead):
            return {"lead_id": lead.id, "status": "warming", "outreach": True}

        with patch(
            "app.services.custom.test_lab_service.process_dmp_lead",
            new=AsyncMock(side_effect=fake_process),
        ):
            result = await simulate_dmp(test_session, custom_automation, target.phone_number)

        assert result["ok"] is True
        assert result["status"] == "success"
        assert result["lead_id"] is not None
        assert "DMP выполнен" in result["detail"]

    async def test_scheduler_starts_test_watch_when_channel_set(self):
        from types import SimpleNamespace

        from app.services.custom.scheduler_manager import CustomAutomationScheduler

        jobs = CustomAutomationScheduler._enabled_jobs(
            SimpleNamespace(
                is_chat_monitoring_enabled=False,
                is_neurocommenting_enabled=False,
                is_digital_footprint_enabled=False,
                is_dmp_one_enabled=False,
                is_amocrm_enabled=False,
                is_shilling_enabled=False,
                test_channel_username="demochan",
            )
        )
        assert "test_watch" in jobs
        assert "account_warmup" not in jobs

    async def test_prompt_patch_saves_shilling_pair(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        from app.alembic.models import CustomPrompt, PromptType

        prompt = await test_session.scalar(
            select(CustomPrompt).where(
                CustomPrompt.custom_automation_id == custom_automation.id,
                CustomPrompt.prompt_type == PromptType.SHILLING.value,
            )
        )
        response = await client.patch(
            f"/api/custom/automations/{custom_automation.id}/prompts/{prompt.id}",
            headers={"Authorization": f"Bearer {client_token}"},
            json={"shilling_setup": "Кто пробовал?", "shilling_reply": "Я пользуюсь."},
        )
        assert response.status_code == 200, response.text
        assert response.json()["shilling_setup"] == "Кто пробовал?"
        assert response.json()["shilling_reply"] == "Я пользуюсь."


class TestAccountProxies:
    async def _add_account(
        self,
        session: AsyncSession,
        automation: CustomAutomation,
        *,
        username: str,
        phone: str,
    ) -> SocialAccount:
        from app.services.account_pool_service import get_or_create_default_pool

        pool = await get_or_create_default_pool(session, automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number=phone,
            username=username,
            display_name=username,
            account_class=AccountClass.ONE_DAY.value,
            encrypted_session="mock_encrypted_session",
            session_file_path=f"sessions/{username}.session",
            is_active=True,
            is_banned=False,
        )
        session.add(account)
        await session.flush()
        session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=automation.id,
                roles=["neurocommenting"],
            )
        )
        await session.commit()
        await session.refresh(account)
        return account

    async def test_parse_proxy_formats(self):
        from app.services.custom.proxy_service import parse_proxy_line, parse_proxy_list

        url = parse_proxy_line("socks5://user:p%40ss@10.0.0.1:1080")
        assert url["scheme"] == "socks5"
        assert url["host"] == "10.0.0.1"
        assert url["port"] == 1080
        assert url["username"] == "user"
        assert url["password"] == "p@ss"

        colon = parse_proxy_line("11.0.0.2:1080:login:secret:extra")
        assert colon["host"] == "11.0.0.2"
        assert colon["username"] == "login"
        assert colon["password"] == "secret:extra"

        at = parse_proxy_line("login:secret@12.0.0.3:9050")
        assert at["host"] == "12.0.0.3"
        assert at["port"] == 9050

        plain = parse_proxy_line("13.0.0.4:1080")
        assert plain["username"] is None
        assert plain["scheme"] == "socks5"

        http = parse_proxy_line("http://sample_user:sample_pass@10.4.4.10:11625")
        assert http["scheme"] == "http"
        assert http["host"] == "10.4.4.10"
        assert http["port"] == 11625
        assert http["username"] == "sample_user"
        assert http["ip_version"] == 4

        socks = parse_proxy_line("socks5://sample_user:sample_pass@10.4.4.10:21625")
        assert socks["scheme"] == "socks5"
        assert socks["port"] == 21625

        tagged = parse_proxy_line("login:secret@12.0.0.3:9050 FI")
        assert tagged["country_code"] == "FI"
        assert tagged["region"] == "europe"

        colon_country = parse_proxy_line("11.0.0.2:1080:login:secret:DE")
        assert colon_country["country_code"] == "DE"
        assert colon_country["password"] == "secret"

        named_country = parse_proxy_line("11.0.0.2:1080:login:secret:Finland")
        assert named_country["country_code"] == "FI"
        assert named_country["password"] == "secret"

        v6 = parse_proxy_line("socks5://u:p@[2001:db8::1]:1080")
        assert v6["host"] == "2001:db8::1"
        assert v6["ip_version"] == 6

        items, errors = parse_proxy_list(
            "# comment\n\n10.0.0.1:1080\n10.0.0.1:1080\nbad line\n11.0.0.2:1080:u:p\n"
        )
        assert [item["host"] for item in items] == ["10.0.0.1", "11.0.0.2"]
        assert len(errors) == 1

    async def test_vendor_socks_port_bump_and_geo_assign(self, monkeypatch):
        from app.services.custom import proxy_service as ps
        from app.services.custom.proxy_geo import country_from_phone, proxy_fit_score
        from app.services.custom.proxy_service import (
            apply_vendor_socks_port,
            parse_proxy_line,
            vendor_socks5_port,
        )

        assert vendor_socks5_port(11625) == 21625
        assert vendor_socks5_port(10001) == 20001
        assert vendor_socks5_port(21625) is None
        assert vendor_socks5_port(1080) is None

        async def fake_probe(_host, port, **_kwargs):
            return port == 21625

        monkeypatch.setattr(ps, "probe_socks5_handshake", fake_probe)
        bumped = await apply_vendor_socks_port(
            parse_proxy_line("socks5://u:p@139.144.4.230:11625")
        )
        assert bumped["port"] == 21625
        http_kept = await apply_vendor_socks_port(
            parse_proxy_line("http://u:p@139.144.4.230:11625")
        )
        assert http_kept["scheme"] == "http"
        assert http_kept["port"] == 11625

        from app.services.custom.proxy_geo import geo_distance_km, proxy_fit_key

        assert country_from_phone("+358401234567") == "FI"
        assert country_from_phone("+79991234567") == "RU"
        assert country_from_phone("89161234567") == "RU"
        assert country_from_phone("+12025551234") == "US"
        assert proxy_fit_score("RU", "FI") == 1
        assert proxy_fit_score("RU", "US") == 3
        assert proxy_fit_score("US", "US") == 0
        assert proxy_fit_key("RU", "FI") < proxy_fit_key("RU", "IN")
        assert proxy_fit_key("RU", None) < proxy_fit_key("RU", "IN")
        assert geo_distance_km("RU", "FI") < geo_distance_km("RU", "IN")

    async def test_geo_prefers_same_country_then_region(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import CustomProxy, PoolAccount
        from app.services.custom.proxy_service import replace_proxy_list

        ru = await self._add_account(test_session, custom_automation, username="geo_ru", phone="+79991111111")
        us = await self._add_account(test_session, custom_automation, username="geo_us", phone="+12025550100")
        await replace_proxy_list(
            test_session,
            custom_automation,
            "10.3.3.1:1080 FI\n10.3.3.2:1080 US",
            default_country=None,
        )
        await test_session.commit()
        proxies = {
            row.country_code: row.id
            for row in (
                await test_session.execute(
                    select(CustomProxy).where(CustomProxy.custom_automation_id == custom_automation.id)
                )
            ).scalars().all()
        }
        assert set(proxies) == {"FI", "US"}
        ru_pool = await test_session.scalar(select(PoolAccount).where(PoolAccount.social_account_id == ru.id))
        us_pool = await test_session.scalar(select(PoolAccount).where(PoolAccount.social_account_id == us.id))
        assert ru_pool.proxy_id == proxies["FI"]
        assert us_pool.proxy_id == proxies["US"]

        await replace_proxy_list(test_session, custom_automation, "10.4.4.1:1080", default_country="FI")
        await test_session.commit()
        tagged = await test_session.scalar(
            select(CustomProxy).where(CustomProxy.host == "10.4.4.1")
        )
        assert tagged.country_code == "FI"
        assert tagged.region == "europe"

    async def test_auto_picks_finland_not_idle_india_for_ru(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from unittest.mock import AsyncMock

        from app.alembic.models import CustomProxy, PoolAccount
        from app.services.custom import proxy_service as ps
        from app.services.custom.proxy_service import (
            assign_proxy_to_new_account,
            pick_least_loaded_proxy,
            rebind_account_proxy_if_far,
            replace_proxy_list,
            resolve_connect_proxy,
        )

        monkeypatch.setattr(ps, "probe_proxy_tcp", AsyncMock(return_value=True))
        monkeypatch.setattr(ps, "_drop_live_session", AsyncMock())

        ru = await self._add_account(
            test_session, custom_automation, username="geo_load_ru", phone="+79991112233"
        )
        await replace_proxy_list(
            test_session,
            custom_automation,
            "10.9.9.1:1080 IN\n10.9.9.2:1080 FI",
        )
        await test_session.commit()
        by_country = {
            row.country_code: row
            for row in (
                await test_session.execute(
                    select(CustomProxy).where(CustomProxy.custom_automation_id == custom_automation.id)
                )
            ).scalars().all()
        }
        ru_pool = await test_session.scalar(select(PoolAccount).where(PoolAccount.social_account_id == ru.id))
        assert ru_pool.proxy_id == by_country["FI"].id
        assert set(ru_pool.proxy_set_ids or []) == {by_country["FI"].id, by_country["IN"].id}

        from datetime import datetime

        from app.services.custom.proxy_service import proxy_fingerprint

        now = datetime.utcnow()
        for host, country in (("10.9.9.3", "FI"), ("10.9.9.4", "US")):
            test_session.add(
                CustomProxy(
                    custom_automation_id=custom_automation.id,
                    scheme="socks5",
                    host=host,
                    port=1080,
                    fingerprint=proxy_fingerprint("socks5", host, 1080, None),
                    country_code=country,
                    is_dedicated=False,
                    is_active=True,
                    is_healthy=True,
                    created_at=now,
                    updated_at=now,
                )
            )
        await test_session.commit()

        _proxy_id, payload = await resolve_connect_proxy(
            test_session, custom_automation.id, phone="+79994445566"
        )
        assert payload["addr"] == "10.9.9.3"
        dominant = await pick_least_loaded_proxy(test_session, custom_automation.id)
        assert dominant.host == "10.9.9.3"
        assert dominant.country_code == "FI"

        free_rows = (
            await test_session.execute(
                select(CustomProxy).where(CustomProxy.host.in_(["10.9.9.3", "10.9.9.4"]))
            )
        ).scalars().all()
        for row in free_rows:
            await test_session.delete(row)
        await test_session.commit()

        extra = await self._add_account(
            test_session, custom_automation, username="geo_unlocked", phone="+79997778899"
        )
        extra_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == extra.id)
        )
        chosen = await assign_proxy_to_new_account(
            test_session,
            extra_pool,
            extra,
            preferred_proxy_id=by_country["IN"].id,
            lock_preferred=False,
        )
        assert chosen is None
        assert extra_pool.proxy_id is None

        from app.services.custom.proxy_service import bind_account_proxy

        bind_account_proxy(ru_pool, ru, by_country["IN"])
        await test_session.flush()
        moved = await rebind_account_proxy_if_far(test_session, ru_pool, ru)
        assert moved is not None
        assert moved.country_code == "FI"

    async def test_busy_socket_keeps_live_proxy_out_of_other_set(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from datetime import datetime
        from unittest.mock import AsyncMock

        from app.alembic.models import CustomProxy, PoolAccount
        from app.services.custom import proxy_service as ps
        from app.services.custom.proxy_service import (
            bind_account_proxy,
            pick_least_loaded_proxy,
            proxy_fingerprint,
            replace_proxy_list,
            resolve_connect_proxy,
        )

        monkeypatch.setattr(ps, "probe_proxy_tcp", AsyncMock(return_value=True))
        await replace_proxy_list(
            test_session,
            custom_automation,
            "10.9.9.1:1080 IN\n10.9.9.2:1080 FI",
        )
        await test_session.commit()
        sitting = await self._add_account(
            test_session, custom_automation, username="busy_a", phone="+79991110001"
        )
        other = await self._add_account(
            test_session, custom_automation, username="busy_b", phone="+79991110002"
        )
        by_country = {
            row.country_code: row
            for row in (
                await test_session.execute(
                    select(CustomProxy).where(CustomProxy.custom_automation_id == custom_automation.id)
                )
            ).scalars().all()
        }
        india = by_country["IN"]
        finland = by_country["FI"]
        sitting_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == sitting.id)
        )
        bind_account_proxy(sitting_pool, sitting, india)
        sitting_pool.proxy_set_ids = []
        await test_session.commit()

        async def drop(account):
            return account.id != sitting.id

        monkeypatch.setattr(ps, "_drop_live_session", drop)
        await replace_proxy_list(
            test_session,
            custom_automation,
            "10.9.9.1:1080 IN\n10.9.9.2:1080 FI",
        )
        await test_session.flush()
        await test_session.refresh(sitting_pool)
        other_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == other.id)
        )
        assert sitting_pool.proxy_id == india.id
        assert list(sitting_pool.proxy_set_ids or []) == []
        assert india.id not in set(other_pool.proxy_set_ids or [])
        assert other_pool.proxy_id == finland.id

        now = datetime.utcnow()
        backup = CustomProxy(
            custom_automation_id=custom_automation.id,
            scheme="socks5",
            host="10.7.7.1",
            port=1080,
            fingerprint=proxy_fingerprint("socks5", "10.7.7.1", 1080, None),
            country_code="IN",
            is_dedicated=False,
            is_active=True,
            is_healthy=True,
            created_at=now,
            updated_at=now,
        )
        free_fi = CustomProxy(
            custom_automation_id=custom_automation.id,
            scheme="socks5",
            host="10.7.7.2",
            port=1080,
            fingerprint=proxy_fingerprint("socks5", "10.7.7.2", 1080, None),
            country_code="FI",
            is_dedicated=False,
            is_active=True,
            is_healthy=True,
            created_at=now,
            updated_at=now,
        )
        free_us = CustomProxy(
            custom_automation_id=custom_automation.id,
            scheme="socks5",
            host="10.7.7.3",
            port=1080,
            fingerprint=proxy_fingerprint("socks5", "10.7.7.3", 1080, None),
            country_code="US",
            is_dedicated=False,
            is_active=True,
            is_healthy=True,
            created_at=now,
            updated_at=now,
        )
        test_session.add(backup)
        test_session.add(free_fi)
        test_session.add(free_us)
        await test_session.flush()
        other_pool.proxy_set_ids = [other_pool.proxy_id, backup.id]
        await test_session.flush()

        picked = await pick_least_loaded_proxy(test_session, custom_automation.id)
        assert picked.id == free_fi.id
        _proxy_id, payload = await resolve_connect_proxy(
            test_session, custom_automation.id, phone="+79990001122"
        )
        assert payload["addr"] == "10.7.7.2"
        assert _proxy_id != backup.id
        assert _proxy_id != india.id
        held_set = list(other_pool.proxy_set_ids)
        explicit_id, explicit_payload = await resolve_connect_proxy(
            test_session, custom_automation.id, proxy_id=backup.id
        )
        await test_session.refresh(other_pool)
        assert explicit_id == backup.id
        assert explicit_payload["addr"] == backup.host
        assert list(other_pool.proxy_set_ids) == held_set
        line_id, _line_payload = await resolve_connect_proxy(
            test_session, custom_automation.id, proxy_line="10.7.7.1:1080"
        )
        await test_session.refresh(other_pool)
        assert line_id == backup.id
        assert list(other_pool.proxy_set_ids) == held_set

    async def test_untagged_proxy_beats_far_india_for_ru(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import CustomProxy, PoolAccount
        from app.services.custom.proxy_service import replace_proxy_list

        ru = await self._add_account(
            test_session, custom_automation, username="geo_untagged_ru", phone="+79991110000"
        )
        await replace_proxy_list(
            test_session,
            custom_automation,
            "10.11.11.1:1080 IN\n10.11.11.2:1080",
        )
        await test_session.commit()
        ru_pool = await test_session.scalar(select(PoolAccount).where(PoolAccount.social_account_id == ru.id))
        chosen = await test_session.get(CustomProxy, ru_pool.proxy_id)
        assert chosen.host == "10.11.11.2"
        assert chosen.country_code is None

    async def test_proxy_purity_stats_from_reuse(self):
        from app.services.custom.proxy_service import proxy_purity_stats

        empty = proxy_purity_stats(accounts_with_proxy=0, distribution=[])
        assert empty["proxy_purity"] == 100
        one_each = proxy_purity_stats(
            accounts_with_proxy=5,
            distribution=[{"account_count": 1} for _ in range(5)],
        )
        assert one_each["proxy_purity"] == 100
        shared = proxy_purity_stats(
            accounts_with_proxy=5,
            distribution=[{"account_count": 2}, {"account_count": 3}, {"account_count": 0}],
        )
        assert shared["proxy_purity"] == 40
        assert shared["proxy_unique_used"] == 2
        assert shared["proxy_peak_load"] == 3
        piled = proxy_purity_stats(
            accounts_with_proxy=10,
            distribution=[{"account_count": 10}, {"account_count": 0}],
        )
        assert piled["proxy_purity"] == 10

    async def test_settings_roundtrip_even_distribution(
        self,
        client: AsyncClient,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        client_token: str,
    ):
        from app.alembic.models import CustomProxy

        for index in range(5):
            await self._add_account(
                test_session,
                custom_automation,
                username=f"proxy_acc_{index}",
                phone=f"+7999200000{index}",
            )
        headers = {"Authorization": f"Bearer {client_token}"}
        response = await client.patch(
            f"/api/custom/automations/{custom_automation.id}/settings",
            headers=headers,
            json={"proxy_list_text": "10.1.1.1:1080\n10.1.1.2:1080:user:pass"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["proxy_count"] == 2
        assert data["accounts_with_proxy"] == 2
        counts = sorted(item["account_count"] for item in data["proxy_distribution"])
        assert counts == [1, 1]
        assert data["proxy_purity"] == 100
        assert data["proxy_unique_used"] == 2
        assert data["proxy_peak_load"] == 1
        assert "10.1.1.1:1080" in (data["proxy_list_text"] or "")

        automation_id = custom_automation.id
        test_session.expire_all()
        proxies = (
            await test_session.execute(
                select(CustomProxy).where(CustomProxy.custom_automation_id == automation_id)
            )
        ).scalars().all()
        assert len(proxies) == 2
        links = (
            await test_session.execute(
                select(PoolAccount).where(PoolAccount.custom_automation_id == automation_id)
            )
        ).scalars().all()
        assigned = [row.proxy_id for row in links if row.proxy_id]
        assert len(assigned) == 2
        assert set(assigned) == {proxies[0].id, proxies[1].id}
        owned = [set(row.proxy_set_ids or []) for row in links if row.proxy_set_ids]
        assert len(owned) == 2
        assert owned[0].isdisjoint(owned[1])

        listed = await client.get(
            f"/api/custom/automations/{automation_id}/accounts",
            headers=headers,
        )
        assert listed.status_code == 200
        labels = {item["proxy_label"] for item in listed.json()["items"] if item.get("proxy_label")}
        assert labels == {"socks5://10.1.1.1:1080", "socks5://10.1.1.2:1080"}
        assert all(item.get("proxy_problem") is False for item in listed.json()["items"])

        invalid = await client.patch(
            f"/api/custom/automations/{automation_id}/settings",
            headers=headers,
            json={"proxy_list_text": "not-a-proxy"},
        )
        assert invalid.status_code == 422

    async def test_new_account_gets_least_loaded_proxy(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.account_pool_service import _create_social_account, get_or_create_default_pool
        from app.services.custom.proxy_service import replace_proxy_list, telethon_proxy_from_account

        await self._add_account(
            test_session,
            custom_automation,
            username="seed_0",
            phone="+79993000000",
        )
        await replace_proxy_list(
            test_session,
            custom_automation,
            "\n".join(f"10.2.2.{index}:1080" for index in range(1, 6)),
        )
        await test_session.commit()
        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        seed_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.custom_automation_id == custom_automation.id)
        )
        seed_set = set(seed_pool.proxy_set_ids or [])
        assert len(seed_set) == 4
        created = await _create_social_account(
            test_session,
            custom_automation.id,
            pool.id,
            provider="telegram",
            phone_number="+79993000009",
            username="new_proxy_acc",
            display_name="new_proxy_acc",
            encrypted_session="mock_encrypted_session",
            session_file_path="sessions/new_proxy_acc.session",
        )
        await test_session.commit()
        await test_session.refresh(created)
        payload = created.telegram_proxy or {}
        assert payload.get("host", "").startswith("10.2.2.")
        telethon = telethon_proxy_from_account(created)
        assert telethon is not None
        assert telethon["proxy_type"] == "socks5"
        assert telethon["addr"] == payload["host"]
        assert telethon["port"] == 1080
        created_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == created.id)
        )
        assert set(created_pool.proxy_set_ids or []).isdisjoint(seed_set)
        assert created_pool.proxy_id not in seed_set

    async def test_dedicated_proxy_survives_pool_replace(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import CustomProxy
        from app.services.custom.proxy_service import (
            bind_account_proxy,
            proxy_settings_payload,
            replace_proxy_list,
            resolve_account_proxy_choice,
        )

        account = await self._add_account(
            test_session,
            custom_automation,
            username="dedicated_acc",
            phone="+79994000001",
        )
        dedicated = await resolve_account_proxy_choice(
            test_session,
            custom_automation.id,
            proxy_line="10.9.9.9:1080:user:secret",
        )
        assert dedicated.is_dedicated is True
        pool_account = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == account.id)
        )
        bind_account_proxy(pool_account, account, dedicated)
        await test_session.commit()

        await replace_proxy_list(test_session, custom_automation, "10.1.1.1:1080")
        await test_session.commit()

        kept = await test_session.get(CustomProxy, dedicated.id)
        assert kept is not None
        assert kept.is_dedicated is True
        await test_session.refresh(pool_account)
        assert pool_account.proxy_id == dedicated.id

        payload = await proxy_settings_payload(test_session, custom_automation)
        assert payload["proxy_count"] == 1
        assert payload["accounts_with_proxy"] == 1
        assert payload["proxy_distribution"][0]["host"] == "10.1.1.1"

    async def test_upload_choice_is_primary_and_keeps_a_free_backup(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.custom.proxy_service import (
            assign_proxy_to_new_account,
            replace_proxy_list,
            resolve_account_proxy_choice,
        )

        lines = "\n".join(f"10.8.1.{index}:1080" for index in range(1, 5))
        await replace_proxy_list(test_session, custom_automation, lines)
        await test_session.commit()
        owner = await self._add_account(
            test_session, custom_automation, username="upload_owner", phone="+79997000001"
        )
        other = await self._add_account(
            test_session, custom_automation, username="upload_other", phone="+79997000002"
        )
        dedicated = await resolve_account_proxy_choice(
            test_session,
            custom_automation.id,
            proxy_line="10.9.8.8:1080:user:secret",
        )
        assert dedicated.is_dedicated is True
        owner_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == owner.id)
        )
        chosen = await assign_proxy_to_new_account(
            test_session,
            owner_pool,
            owner,
            preferred_proxy_id=dedicated.id,
            lock_preferred=True,
        )
        assert chosen is not None
        assert chosen.id == dedicated.id
        assert owner_pool.proxy_id == dedicated.id
        assert owner_pool.proxy_set_ids[0] == dedicated.id
        assert len(owner_pool.proxy_set_ids) == 3
        assert owner_pool.proxy_problem is False
        owner_set = set(owner_pool.proxy_set_ids)
        assert dedicated.id in owner_set
        assert len(owner_set) == 3

        other_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == other.id)
        )
        other_chosen = await assign_proxy_to_new_account(test_session, other_pool, other)
        assert other_chosen is not None
        assert set(other_pool.proxy_set_ids or []).isdisjoint(owner_set)
        assert other_pool.proxy_id not in owner_set

        saved = list(owner_pool.proxy_set_ids)
        await test_session.commit()
        await replace_proxy_list(test_session, custom_automation, lines)
        await test_session.commit()
        await test_session.refresh(owner_pool)
        assert list(owner_pool.proxy_set_ids) == saved
        assert owner_pool.proxy_id == dedicated.id

    async def test_upload_keeps_set_when_socket_busy(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from app.alembic.models import CustomProxy
        from app.services.custom import proxy_service as ps
        from app.services.custom.proxy_service import (
            assign_proxy_to_new_account,
            bind_account_proxy,
            replace_proxy_list,
            resolve_account_proxy_choice,
        )

        lines = "\n".join(f"10.8.2.{index}:1080" for index in range(1, 5))
        await replace_proxy_list(test_session, custom_automation, lines)
        await test_session.commit()
        owner = await self._add_account(
            test_session, custom_automation, username="upload_busy", phone="+79997000011"
        )
        other = await self._add_account(
            test_session, custom_automation, username="upload_busy_other", phone="+79997000012"
        )
        rows = (
            await test_session.execute(
                select(CustomProxy)
                .where(CustomProxy.custom_automation_id == custom_automation.id)
                .order_by(CustomProxy.host.asc())
            )
        ).scalars().all()
        current, backup, *_free = rows
        owner_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == owner.id)
        )
        bind_account_proxy(owner_pool, owner, current)
        owner_pool.proxy_set_ids = [current.id, backup.id]
        owner_pool.proxy_problem = False
        await test_session.commit()

        fresh = await resolve_account_proxy_choice(
            test_session,
            custom_automation.id,
            proxy_line="10.9.7.7:1080:user:secret",
        )

        async def drop(account):
            return account.id != owner.id

        monkeypatch.setattr(ps, "_drop_live_session", drop)
        chosen = await assign_proxy_to_new_account(
            test_session,
            owner_pool,
            owner,
            preferred_proxy_id=fresh.id,
            lock_preferred=True,
        )
        assert chosen is None
        assert owner_pool.proxy_id == current.id
        assert list(owner_pool.proxy_set_ids) == [current.id, backup.id]
        assert fresh.id not in set(owner_pool.proxy_set_ids)
        assert owner_pool.proxy_problem is False
        assert (owner.telegram_proxy or {}).get("host") == current.host

        other_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == other.id)
        )
        other_chosen = await assign_proxy_to_new_account(test_session, other_pool, other)
        assert other_chosen is not None
        assert set(other_pool.proxy_set_ids or []).isdisjoint({current.id, backup.id})
        assert other_pool.proxy_id not in {current.id, backup.id}

    async def test_factory_proxy_stays_out_of_telegram_set(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from datetime import datetime
        from unittest.mock import AsyncMock

        from app.alembic.models import CustomContentFactoryAccount, CustomProxy
        from app.services.custom import proxy_service as ps
        from app.services.custom.proxy_service import (
            assign_proxy_to_new_account,
            pick_least_loaded_proxy,
            replace_proxy_list,
            resolve_connect_proxy,
        )

        monkeypatch.setattr(ps, "probe_proxy_tcp", AsyncMock(return_value=True))
        lines = "\n".join(f"10.6.1.{index}:1080" for index in range(1, 5))
        await replace_proxy_list(test_session, custom_automation, lines)
        await test_session.commit()
        rows = (
            await test_session.execute(
                select(CustomProxy)
                .where(CustomProxy.custom_automation_id == custom_automation.id)
                .order_by(CustomProxy.host.asc())
            )
        ).scalars().all()
        factory_proxy = rows[0]
        now = datetime.utcnow()
        factory = CustomContentFactoryAccount(
            custom_automation_id=custom_automation.id,
            platform="youtube",
            display_name="yt",
            handle="yt",
            external_id="yt-1",
            proxy_id=factory_proxy.id,
            created_at=now,
            updated_at=now,
        )
        test_session.add(factory)
        await test_session.commit()

        picked = await pick_least_loaded_proxy(test_session, custom_automation.id)
        assert picked is not None
        assert picked.id != factory_proxy.id
        _proxy_id, payload = await resolve_connect_proxy(
            test_session, custom_automation.id, phone="+79998000001"
        )
        assert payload["addr"] != factory_proxy.host
        explicit_id, explicit_payload = await resolve_connect_proxy(
            test_session, custom_automation.id, proxy_line=f"{factory_proxy.host}:{factory_proxy.port}"
        )
        await test_session.refresh(factory)
        assert explicit_id == factory_proxy.id
        assert explicit_payload["addr"] == factory_proxy.host
        assert factory.proxy_id == factory_proxy.id

        owner = await self._add_account(
            test_session, custom_automation, username="tg_beside_factory", phone="+79998000002"
        )
        owner_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == owner.id)
        )
        chosen = await assign_proxy_to_new_account(test_session, owner_pool, owner)
        assert chosen is not None
        assert chosen.id != factory_proxy.id
        assert factory_proxy.id not in set(owner_pool.proxy_set_ids or [])
        assert owner_pool.proxy_id != factory_proxy.id
        assert owner_pool.proxy_problem is False
        assert 2 <= len(owner_pool.proxy_set_ids) <= 4

        await replace_proxy_list(test_session, custom_automation, lines)
        await test_session.commit()
        await test_session.refresh(owner_pool)
        await test_session.refresh(factory)
        assert factory_proxy.id not in set(owner_pool.proxy_set_ids or [])
        assert owner_pool.proxy_id != factory_proxy.id

        factory.proxy_id = None
        await test_session.commit()
        await test_session.refresh(owner_pool)
        other = await self._add_account(
            test_session, custom_automation, username="tg_after_factory", phone="+79998000003"
        )
        other_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == other.id)
        )
        freed = await assign_proxy_to_new_account(test_session, other_pool, other)
        assert freed is not None
        assert freed.id == factory_proxy.id
        assert factory_proxy.id in set(other_pool.proxy_set_ids or [])
        assert factory_proxy.id not in set(owner_pool.proxy_set_ids or [])

    async def test_dead_proxy_rotates_to_next_living(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from datetime import timedelta

        from app.alembic.models import CustomProxy
        from app.services.custom import proxy_service
        from app.services.custom.proxy_service import recover_dead_proxy, replace_proxy_list

        proxy_service._last_rotate_at.clear()
        monkeypatch.setattr(proxy_service, "_ROTATE_GAP", timedelta(0))

        async def probe(host, port, timeout=4.0):
            return host != "10.4.4.1"

        monkeypatch.setattr(proxy_service, "probe_proxy_tcp", probe)

        account = await self._add_account(
            test_session,
            custom_automation,
            username="rotate_acc",
            phone="+79995000001",
        )
        await replace_proxy_list(test_session, custom_automation, "10.4.4.1:1080\n10.4.4.2:1080")
        await test_session.commit()
        await test_session.refresh(account)
        assert (account.telegram_proxy or {}).get("host") == "10.4.4.1"

        chosen = await recover_dead_proxy(test_session, account)
        await test_session.commit()
        assert chosen is not None
        assert chosen.host == "10.4.4.2"
        await test_session.refresh(account)
        assert (account.telegram_proxy or {}).get("host") == "10.4.4.2"
        dead = (
            await test_session.execute(
                select(CustomProxy).where(
                    CustomProxy.custom_automation_id == custom_automation.id,
                    CustomProxy.host == "10.4.4.1",
                )
            )
        ).scalar_one()
        assert dead.is_healthy is False

    async def test_dead_proxy_skips_unhealthy_peer(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from datetime import timedelta

        from app.services.custom import proxy_service
        from app.services.custom.proxy_service import recover_dead_proxy, replace_proxy_list

        proxy_service._last_rotate_at.clear()
        monkeypatch.setattr(proxy_service, "_ROTATE_GAP", timedelta(0))

        async def probe(host, port, timeout=4.0):
            return host == "10.6.6.3"

        monkeypatch.setattr(proxy_service, "probe_proxy_tcp", probe)

        account = await self._add_account(
            test_session,
            custom_automation,
            username="skip_dead_peer",
            phone="+79995000003",
        )
        await replace_proxy_list(
            test_session, custom_automation, "10.6.6.1:1080\n10.6.6.2:1080\n10.6.6.3:1080"
        )
        await test_session.commit()
        await test_session.refresh(account)
        assert (account.telegram_proxy or {}).get("host") == "10.6.6.1"

        chosen = await recover_dead_proxy(test_session, account)
        await test_session.commit()
        assert chosen is not None
        assert chosen.host == "10.6.6.3"
        await test_session.refresh(account)
        assert (account.telegram_proxy or {}).get("host") == "10.6.6.3"

    async def test_dead_proxy_stays_when_no_living_peer(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from datetime import timedelta

        from app.services.custom import proxy_service
        from app.services.custom.proxy_service import recover_dead_proxy, replace_proxy_list

        proxy_service._last_rotate_at.clear()
        monkeypatch.setattr(proxy_service, "_ROTATE_GAP", timedelta(0))

        async def probe(host, port, timeout=4.0):
            return False

        monkeypatch.setattr(proxy_service, "probe_proxy_tcp", probe)

        account = await self._add_account(
            test_session,
            custom_automation,
            username="lonely_proxy_acc",
            phone="+79995000002",
        )
        await replace_proxy_list(test_session, custom_automation, "10.5.5.1:1080")
        await test_session.commit()
        chosen = await recover_dead_proxy(test_session, account)
        assert chosen is None

    async def test_connect_auto_skips_dead_pool_proxy(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from app.services.custom import proxy_service
        from app.services.custom.proxy_service import ProxyChoiceError, replace_proxy_list, resolve_connect_proxy

        async def probe(host, port, timeout=4.0):
            return host != "88.218.186.149"

        monkeypatch.setattr(proxy_service, "probe_proxy_tcp", probe)
        await replace_proxy_list(
            test_session, custom_automation, "88.218.186.149:63065\n10.8.8.2:1080"
        )
        await test_session.commit()

        proxy_id, payload = await resolve_connect_proxy(test_session, custom_automation.id)
        assert payload is not None
        assert payload["addr"] == "10.8.8.2"
        assert proxy_id is not None

        dead_id = next(
            row.id
            for row in await proxy_service.list_pool_proxies(test_session, custom_automation.id)
            if row.host == "88.218.186.149"
        )
        with pytest.raises(ProxyChoiceError, match="недоступен"):
            await resolve_connect_proxy(test_session, custom_automation.id, proxy_id=dead_id)

    async def test_dead_primary_stays_inside_own_proxy_set(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from datetime import timedelta
        from unittest.mock import AsyncMock

        from app.alembic.models import CustomProxy
        from app.services.custom import proxy_service
        from app.services.custom.proxy_service import (
            bind_account_proxy,
            rebind_account_proxy_if_far,
            rebalance_proxies,
            record_proxy_success,
            recover_dead_proxy,
            replace_proxy_list,
        )

        proxy_service._last_rotate_at.clear()
        monkeypatch.setattr(proxy_service, "_ROTATE_GAP", timedelta(0))
        monkeypatch.setattr(proxy_service, "_drop_live_session", AsyncMock(return_value=True))
        alive = {"10.9.1.2", "10.9.2.1", "10.9.2.2"}

        async def probe(host, port, timeout=4.0):
            return host in alive

        monkeypatch.setattr(proxy_service, "probe_proxy_tcp", probe)

        owner = await self._add_account(
            test_session, custom_automation, username="set_owner", phone="+79996000001"
        )
        other = await self._add_account(
            test_session, custom_automation, username="set_other", phone="+79996000002"
        )
        await replace_proxy_list(
            test_session,
            custom_automation,
            "10.9.1.1:1080\n10.9.1.2:1080\n10.9.2.1:1080\n10.9.2.2:1080",
        )
        await test_session.commit()
        owner_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == owner.id)
        )
        other_pool = await test_session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == other.id)
        )
        owner_set = list(owner_pool.proxy_set_ids or [])
        other_set = set(other_pool.proxy_set_ids or [])
        assert len(owner_set) == 2
        assert len(other_set) == 2
        assert set(owner_set).isdisjoint(other_set)
        assert owner_pool.proxy_id == owner_set[0]

        chosen = await recover_dead_proxy(test_session, owner)
        await test_session.commit()
        await test_session.refresh(owner_pool)
        assert chosen is not None
        assert chosen.id == owner_set[1]
        assert chosen.id not in other_set
        assert owner_pool.proxy_id == owner_set[1]
        assert owner_pool.proxy_problem is False

        alive.clear()
        proxy_service._last_rotate_at.clear()
        again = await recover_dead_proxy(test_session, owner)
        await test_session.commit()
        await test_session.refresh(owner_pool)
        assert again is None
        assert owner_pool.proxy_id == owner_set[1]
        assert owner_pool.proxy_id not in other_set
        assert owner_pool.proxy_problem is True

        primary = await test_session.get(CustomProxy, owner_set[0])
        alive.add(primary.host)
        proxy_service._last_rotate_at.clear()
        restored = await recover_dead_proxy(test_session, owner)
        await test_session.commit()
        await test_session.refresh(owner_pool)
        assert restored is not None
        assert restored.id == owner_set[0]
        assert restored.id not in other_set
        assert owner_pool.proxy_problem is False

        owner_before = list(owner_pool.proxy_set_ids or [])
        other_before = list(other_pool.proxy_set_ids or [])
        await rebalance_proxies(test_session, custom_automation.id)
        await test_session.refresh(owner_pool)
        await test_session.refresh(other_pool)
        assert list(owner_pool.proxy_set_ids or []) == owner_before
        assert list(other_pool.proxy_set_ids or []) == other_before
        assert owner_pool.proxy_id in set(owner_before)

        by_host = {
            row.host: row
            for row in (
                await test_session.execute(
                    select(CustomProxy).where(CustomProxy.custom_automation_id == custom_automation.id)
                )
            ).scalars().all()
        }
        by_host["10.9.1.1"].country_code = "IN"
        by_host["10.9.1.2"].country_code = "FI"
        by_host["10.9.2.1"].country_code = "RU"
        foreign = by_host["10.9.2.1"]
        nearer = by_host["10.9.1.2"]
        worse = by_host["10.9.1.1"]
        for row in by_host.values():
            row.is_healthy = True
            row.last_failed_at = None
        owner_pool.proxy_set_ids = [nearer.id, worse.id]
        other_pool.proxy_set_ids = [foreign.id, by_host["10.9.2.2"].id]
        bind_account_proxy(owner_pool, owner, worse)
        await test_session.commit()
        moved = await rebind_account_proxy_if_far(test_session, owner_pool, owner)
        await test_session.flush()
        await test_session.refresh(owner_pool)
        assert moved is not None
        assert moved.id == nearer.id
        assert moved.id != foreign.id
        assert owner_pool.proxy_id == nearer.id

        owner_pool.proxy_problem = True
        await test_session.commit()
        await record_proxy_success(test_session, owner)
        await test_session.flush()
        await test_session.refresh(owner_pool)
        assert owner_pool.proxy_problem is False

    async def _pool_for(self, session: AsyncSession, account: SocialAccount) -> PoolAccount:
        pool = await session.scalar(
            select(PoolAccount).where(PoolAccount.social_account_id == account.id)
        )
        assert pool is not None
        return pool

    async def test_replace_one_account_proxy_set(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
        caplog,
    ):
        import logging
        from unittest.mock import AsyncMock

        from app.alembic.models import CustomProxy
        from app.services.custom import proxy_service as ps
        from app.services.custom.proxy_service import bind_account_proxy, replace_account_proxy_sets, replace_proxy_list

        monkeypatch.setattr(ps, "probe_proxy_tcp", AsyncMock(return_value=True))
        monkeypatch.setattr(ps, "_drop_live_session", AsyncMock(return_value=True))
        await replace_proxy_list(
            test_session,
            custom_automation,
            "10.7.0.1:1080\n10.7.0.2:1080\n10.7.0.3:1080\n10.7.0.4:1080",
        )
        owner = await self._add_account(
            test_session, custom_automation, username="replace_one", phone="+79997100001"
        )
        neighbor = await self._add_account(
            test_session, custom_automation, username="replace_one_other", phone="+79997100002"
        )
        rows = (
            await test_session.execute(
                select(CustomProxy)
                .where(CustomProxy.custom_automation_id == custom_automation.id)
                .order_by(CustomProxy.host.asc())
            )
        ).scalars().all()
        by_host = {row.host: row for row in rows}
        owner_pool = await self._pool_for(test_session, owner)
        neighbor_pool = await self._pool_for(test_session, neighbor)
        bind_account_proxy(owner_pool, owner, by_host["10.7.0.1"])
        owner_pool.proxy_set_ids = [by_host["10.7.0.1"].id, by_host["10.7.0.2"].id]
        bind_account_proxy(neighbor_pool, neighbor, by_host["10.7.0.3"])
        neighbor_pool.proxy_set_ids = [by_host["10.7.0.3"].id, by_host["10.7.0.4"].id]
        await test_session.commit()
        old_owner = list(owner_pool.proxy_set_ids)
        old_neighbor = list(neighbor_pool.proxy_set_ids)

        secret = "s3cret-pass"
        lines = "\n".join(
            [f"10.7.1.1:1080:user:{secret}"] + [f"10.7.1.{index}:1080" for index in range(2, 7)]
        )
        with caplog.at_level(logging.DEBUG):
            result = await replace_account_proxy_sets(
                test_session, custom_automation.id, [owner.id], lines
            )
        await test_session.commit()
        await test_session.refresh(owner_pool)
        await test_session.refresh(neighbor_pool)
        fresh = {
            row.host: row
            for row in (
                await test_session.execute(
                    select(CustomProxy).where(CustomProxy.custom_automation_id == custom_automation.id)
                )
            ).scalars().all()
        }
        expected = [fresh[f"10.7.1.{index}"].id for index in range(1, 5)]
        assert owner_pool.proxy_id == expected[0]
        assert list(owner_pool.proxy_set_ids) == expected
        assert set(old_owner).isdisjoint(expected)
        assert list(neighbor_pool.proxy_set_ids) == old_neighbor
        assert owner_pool.proxy_problem is False
        assert owner.id in result["changed"]
        assert secret not in str(result)
        assert secret not in caplog.text

        async def dead(host, port, timeout=4.0):
            return False

        monkeypatch.setattr(ps, "probe_proxy_tcp", dead)
        dead_result = await replace_account_proxy_sets(
            test_session, custom_automation.id, [owner.id], "10.7.9.9:1080"
        )
        await test_session.commit()
        await test_session.refresh(owner_pool)
        await test_session.refresh(neighbor_pool)
        dead_row = await test_session.scalar(
            select(CustomProxy).where(
                CustomProxy.custom_automation_id == custom_automation.id,
                CustomProxy.host == "10.7.9.9",
            )
        )
        assert dead_row is not None
        assert owner_pool.proxy_id == dead_row.id
        assert list(owner_pool.proxy_set_ids) == [dead_row.id]
        assert owner_pool.proxy_problem is True
        assert owner.id in dead_result["proxy_problem"]
        assert dead_row.id not in set(old_neighbor)
        assert list(neighbor_pool.proxy_set_ids) == old_neighbor

    async def test_bulk_replace_gives_every_selected_the_same_lines(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from unittest.mock import AsyncMock

        from app.alembic.models import CustomProxy
        from app.services.custom import proxy_service as ps
        from app.services.custom.proxy_service import bind_account_proxy, replace_account_proxy_sets, replace_proxy_list

        monkeypatch.setattr(ps, "probe_proxy_tcp", AsyncMock(return_value=True))
        monkeypatch.setattr(ps, "_drop_live_session", AsyncMock(return_value=True))
        await replace_proxy_list(
            test_session,
            custom_automation,
            "\n".join(f"10.7.2.{index}:1080" for index in range(1, 7)),
        )
        accounts = []
        for index in range(1, 4):
            accounts.append(
                await self._add_account(
                    test_session,
                    custom_automation,
                    username=f"bulk_replace_{index}",
                    phone=f"+7999720000{index}",
                )
            )
        old_rows = (
            await test_session.execute(
                select(CustomProxy)
                .where(CustomProxy.custom_automation_id == custom_automation.id)
                .order_by(CustomProxy.host.asc())
            )
        ).scalars().all()
        pools = []
        for index, account in enumerate(accounts):
            pool = await self._pool_for(test_session, account)
            first, second = old_rows[index * 2], old_rows[index * 2 + 1]
            bind_account_proxy(pool, account, first)
            pool.proxy_set_ids = [first.id, second.id]
            pools.append(pool)
        outsider = await self._add_account(
            test_session, custom_automation, username="bulk_replace_out", phone="+79997200009"
        )
        outsider_pool = await self._pool_for(test_session, outsider)
        bind_account_proxy(outsider_pool, outsider, old_rows[0])
        outsider_pool.proxy_set_ids = [old_rows[0].id, old_rows[1].id]
        await test_session.commit()
        outsider_before = list(outsider_pool.proxy_set_ids)
        old_ids = {proxy_id for pool in pools for proxy_id in pool.proxy_set_ids}

        new_lines = "\n".join(f"10.7.3.{index}:1080" for index in range(1, 6))
        result = await replace_account_proxy_sets(
            test_session,
            custom_automation.id,
            [account.id for account in accounts],
            new_lines,
        )
        await test_session.commit()
        for pool in pools:
            await test_session.refresh(pool)
        await test_session.refresh(outsider_pool)
        hosts = {
            row.id: row.host
            for row in (
                await test_session.execute(
                    select(CustomProxy).where(CustomProxy.custom_automation_id == custom_automation.id)
                )
            ).scalars().all()
        }
        expected = ["10.7.3.1", "10.7.3.2", "10.7.3.3", "10.7.3.4"]
        for pool in pools:
            assert [hosts[proxy_id] for proxy_id in pool.proxy_set_ids] == expected
            assert pool.proxy_id == pool.proxy_set_ids[0]
        assert "10.7.3.5" not in {hosts[proxy_id] for pool in pools for proxy_id in pool.proxy_set_ids}
        used = [proxy_id for pool in pools for proxy_id in pool.proxy_set_ids]
        assert old_ids.isdisjoint(used)
        assert result["without_proxy"] == []
        assert set(result["changed"]) == {account.id for account in accounts}
        assert list(outsider_pool.proxy_set_ids) == outsider_before
        assert outsider_pool.proxy_id == outsider_before[0]

        short = await replace_account_proxy_sets(
            test_session,
            custom_automation.id,
            [account.id for account in accounts],
            "10.7.4.1:1080\n10.7.4.2:1080",
        )
        await test_session.commit()
        for pool in pools:
            await test_session.refresh(pool)
        await test_session.refresh(outsider_pool)
        hosts = {
            row.id: row.host
            for row in (
                await test_session.execute(
                    select(CustomProxy).where(CustomProxy.custom_automation_id == custom_automation.id)
                )
            ).scalars().all()
        }
        for pool in pools:
            assert [hosts[proxy_id] for proxy_id in pool.proxy_set_ids] == ["10.7.4.1", "10.7.4.2"]
            assert pool.proxy_id == pool.proxy_set_ids[0]
        assert pools[0].proxy_id == pools[1].proxy_id == pools[2].proxy_id
        assert short["without_proxy"] == []
        assert accounts[2].id in short["changed"]
        assert old_ids.isdisjoint(set(pools[0].proxy_set_ids))
        assert list(outsider_pool.proxy_set_ids) == outsider_before

    async def test_manual_replace_keeps_other_accounts_and_factory(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from datetime import datetime, timedelta
        from unittest.mock import AsyncMock

        from app.alembic.models import CustomContentFactoryAccount, CustomProxy
        from app.services.custom import proxy_service as ps
        from app.services.custom.proxy_service import (
            assign_proxy_to_new_account,
            bind_account_proxy,
            rebalance_proxies,
            recover_dead_proxy,
            replace_account_proxy_sets,
            replace_proxy_list,
            resolve_connect_proxy,
        )

        monkeypatch.setattr(ps, "probe_proxy_tcp", AsyncMock(return_value=True))
        monkeypatch.setattr(ps, "_drop_live_session", AsyncMock(return_value=True))
        await replace_proxy_list(
            test_session,
            custom_automation,
            "10.7.5.1:1080\n10.7.5.2:1080\n10.7.5.3:1080\n10.7.5.4:1080",
        )
        owner = await self._add_account(
            test_session, custom_automation, username="replace_guard", phone="+79997300001"
        )
        neighbor = await self._add_account(
            test_session, custom_automation, username="replace_guard_other", phone="+79997300002"
        )
        bystander = await self._add_account(
            test_session, custom_automation, username="replace_guard_out", phone="+79997300004"
        )
        rows = (
            await test_session.execute(
                select(CustomProxy)
                .where(CustomProxy.custom_automation_id == custom_automation.id)
                .order_by(CustomProxy.host.asc())
            )
        ).scalars().all()
        by_host = {row.host: row for row in rows}
        foreign = by_host["10.7.5.1"]
        factory_proxy = by_host["10.7.5.2"]
        spare = by_host["10.7.5.4"]
        owner_pool = await self._pool_for(test_session, owner)
        neighbor_pool = await self._pool_for(test_session, neighbor)
        bystander_pool = await self._pool_for(test_session, bystander)
        bind_account_proxy(neighbor_pool, neighbor, foreign)
        neighbor_pool.proxy_set_ids = [foreign.id, spare.id]
        bind_account_proxy(owner_pool, owner, by_host["10.7.5.3"])
        owner_pool.proxy_set_ids = [by_host["10.7.5.3"].id]
        bind_account_proxy(bystander_pool, bystander, spare)
        bystander_pool.proxy_set_ids = [spare.id]
        now = datetime.utcnow()
        test_session.add(
            CustomContentFactoryAccount(
                custom_automation_id=custom_automation.id,
                platform="youtube",
                display_name="yt",
                handle="yt-replace",
                external_id="yt-replace",
                proxy_id=factory_proxy.id,
                created_at=now,
                updated_at=now,
            )
        )
        await test_session.commit()
        old_owner = list(owner_pool.proxy_set_ids)
        neighbor_before = list(neighbor_pool.proxy_set_ids)
        bystander_before = list(bystander_pool.proxy_set_ids)

        result = await replace_account_proxy_sets(
            test_session,
            custom_automation.id,
            [owner.id],
            "10.7.5.1:1080\n10.7.5.2:1080\n10.7.5.9:1080",
        )
        await test_session.commit()
        await test_session.refresh(owner_pool)
        await test_session.refresh(neighbor_pool)
        await test_session.refresh(neighbor)
        await test_session.refresh(bystander_pool)
        fresh = await test_session.scalar(
            select(CustomProxy).where(
                CustomProxy.custom_automation_id == custom_automation.id,
                CustomProxy.host == "10.7.5.9",
            )
        )
        assert fresh is not None
        assert list(owner_pool.proxy_set_ids) == [foreign.id, factory_proxy.id, fresh.id]
        assert owner_pool.proxy_id == foreign.id
        assert set(old_owner).isdisjoint(owner_pool.proxy_set_ids)
        assert list(neighbor_pool.proxy_set_ids) == neighbor_before
        assert neighbor_pool.proxy_id == foreign.id
        assert (neighbor.telegram_proxy or {}).get("host") == foreign.host
        assert list(bystander_pool.proxy_set_ids) == bystander_before
        kept_factory = await test_session.scalar(
            select(CustomContentFactoryAccount).where(
                CustomContentFactoryAccount.external_id == "yt-replace"
            )
        )
        assert kept_factory is not None
        assert kept_factory.proxy_id == factory_proxy.id
        assert owner.id in result["changed"]
        assert neighbor.id not in result["changed"]
        assert bystander.id not in result["changed"]
        assert "закрепл" not in str(result)

        connect_id, connect_payload = await resolve_connect_proxy(
            test_session, custom_automation.id, proxy_line="10.7.5.1:1080"
        )
        await test_session.refresh(neighbor_pool)
        await test_session.refresh(kept_factory)
        assert connect_id == foreign.id
        assert connect_payload["addr"] == foreign.host
        assert "password" not in connect_payload
        assert list(neighbor_pool.proxy_set_ids) == neighbor_before
        assert kept_factory.proxy_id == factory_proxy.id

        joined = await self._add_account(
            test_session, custom_automation, username="replace_guard_join", phone="+79997300005"
        )
        joined_pool = await self._pool_for(test_session, joined)
        chosen = await assign_proxy_to_new_account(
            test_session,
            joined_pool,
            joined,
            preferred_proxy_id=foreign.id,
            lock_preferred=True,
        )
        await test_session.refresh(neighbor_pool)
        await test_session.refresh(kept_factory)
        assert chosen is not None
        assert chosen.id == foreign.id
        assert joined_pool.proxy_set_ids[0] == foreign.id
        assert list(neighbor_pool.proxy_set_ids) == neighbor_before
        assert kept_factory.proxy_id == factory_proxy.id

        async def drop_owner(account):
            return account.id != owner.id

        monkeypatch.setattr(ps, "_drop_live_session", drop_owner)
        mate = await self._add_account(
            test_session, custom_automation, username="replace_guard_mate", phone="+79997300003"
        )
        mate_pool = await self._pool_for(test_session, mate)
        bind_account_proxy(mate_pool, mate, by_host["10.7.5.3"])
        mate_pool.proxy_set_ids = [by_host["10.7.5.3"].id]
        await test_session.commit()
        owner_kept = list(owner_pool.proxy_set_ids)
        shared = await replace_account_proxy_sets(
            test_session,
            custom_automation.id,
            [owner.id, mate.id],
            "10.7.5.8:1080",
        )
        await test_session.commit()
        await test_session.refresh(owner_pool)
        await test_session.refresh(mate_pool)
        await test_session.refresh(neighbor_pool)
        await test_session.refresh(bystander_pool)
        await test_session.refresh(kept_factory)
        moved = await test_session.scalar(
            select(CustomProxy).where(
                CustomProxy.custom_automation_id == custom_automation.id,
                CustomProxy.host == "10.7.5.8",
            )
        )
        assert moved is not None
        assert owner.id in shared["kept"]
        assert list(owner_pool.proxy_set_ids) == owner_kept
        assert mate.id in shared["changed"]
        assert list(mate_pool.proxy_set_ids) == [moved.id]
        assert mate_pool.proxy_id == moved.id
        assert list(neighbor_pool.proxy_set_ids) == neighbor_before
        assert list(bystander_pool.proxy_set_ids) == bystander_before
        assert kept_factory.proxy_id == factory_proxy.id

        monkeypatch.setattr(ps, "_drop_live_session", AsyncMock(return_value=True))
        cleared = await replace_account_proxy_sets(
            test_session,
            custom_automation.id,
            [mate.id],
            "  ",
        )
        await test_session.commit()
        await test_session.refresh(mate_pool)
        await test_session.refresh(mate)
        await test_session.refresh(owner_pool)
        await test_session.refresh(neighbor_pool)
        await test_session.refresh(neighbor)
        await test_session.refresh(kept_factory)
        assert mate.id in cleared["without_proxy"]
        assert mate_pool.proxy_id is None
        assert list(mate_pool.proxy_set_ids or []) == []
        assert mate.telegram_proxy is None
        assert list(owner_pool.proxy_set_ids) == owner_kept
        assert list(neighbor_pool.proxy_set_ids) == neighbor_before
        assert neighbor.telegram_proxy is not None
        assert kept_factory.proxy_id == factory_proxy.id

        await rebalance_proxies(test_session, custom_automation.id)
        await test_session.refresh(owner_pool)
        await test_session.refresh(neighbor_pool)
        await test_session.refresh(kept_factory)
        assert foreign.id in set(owner_pool.proxy_set_ids or [])
        assert foreign.id in set(neighbor_pool.proxy_set_ids or [])
        assert neighbor_pool.proxy_id == foreign.id
        assert kept_factory.proxy_id == factory_proxy.id

        async def probe(host, port, timeout=4.0):
            return host != "10.7.5.9"

        monkeypatch.setattr(ps, "probe_proxy_tcp", probe)
        ps._last_rotate_at.clear()
        monkeypatch.setattr(ps, "_ROTATE_GAP", timedelta(0))
        bind_account_proxy(owner_pool, owner, fresh)
        owner_pool.proxy_set_ids = [fresh.id, foreign.id]
        owner_pool.proxy_problem = False
        await test_session.commit()
        neighbor_set = list(neighbor_pool.proxy_set_ids)
        rotated = await recover_dead_proxy(test_session, owner)
        await test_session.commit()
        await test_session.refresh(owner_pool)
        await test_session.refresh(neighbor_pool)
        await test_session.refresh(kept_factory)
        assert rotated is not None
        assert rotated.id == foreign.id
        assert owner_pool.proxy_id == foreign.id
        assert spare.id not in set(owner_pool.proxy_set_ids or [])
        assert list(neighbor_pool.proxy_set_ids) == neighbor_set
        assert neighbor_pool.proxy_id == foreign.id
        assert kept_factory.proxy_id == factory_proxy.id
    async def test_replace_keeps_old_set_when_socket_busy(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from unittest.mock import AsyncMock

        from app.alembic.models import CustomProxy
        from app.services.custom import proxy_service as ps
        from app.services.custom.proxy_service import bind_account_proxy, replace_account_proxy_sets, replace_proxy_list

        monkeypatch.setattr(ps, "probe_proxy_tcp", AsyncMock(return_value=True))
        await replace_proxy_list(
            test_session,
            custom_automation,
            "10.7.6.1:1080\n10.7.6.2:1080\n10.7.6.3:1080\n10.7.6.4:1080",
        )
        busy = await self._add_account(
            test_session, custom_automation, username="replace_busy", phone="+79997400001"
        )
        free = await self._add_account(
            test_session, custom_automation, username="replace_free", phone="+79997400002"
        )
        rows = (
            await test_session.execute(
                select(CustomProxy)
                .where(CustomProxy.custom_automation_id == custom_automation.id)
                .order_by(CustomProxy.host.asc())
            )
        ).scalars().all()
        by_host = {row.host: row for row in rows}
        busy_pool = await self._pool_for(test_session, busy)
        free_pool = await self._pool_for(test_session, free)
        bind_account_proxy(busy_pool, busy, by_host["10.7.6.1"])
        busy_pool.proxy_set_ids = [by_host["10.7.6.1"].id, by_host["10.7.6.2"].id]
        busy_pool.proxy_problem = False
        bind_account_proxy(free_pool, free, by_host["10.7.6.3"])
        free_pool.proxy_set_ids = [by_host["10.7.6.3"].id, by_host["10.7.6.4"].id]
        await test_session.commit()
        old_busy = list(busy_pool.proxy_set_ids)
        old_busy_proxy = busy.telegram_proxy

        async def drop(account):
            return account.id != busy.id

        monkeypatch.setattr(ps, "_drop_live_session", drop)
        result = await replace_account_proxy_sets(
            test_session,
            custom_automation.id,
            [busy.id, free.id],
            "10.7.6.8:1080\n10.7.6.9:1080",
        )
        await test_session.commit()
        await test_session.refresh(busy_pool)
        await test_session.refresh(free_pool)
        await test_session.refresh(busy)
        assert list(busy_pool.proxy_set_ids) == old_busy
        assert busy_pool.proxy_id == old_busy[0]
        assert busy_pool.proxy_problem is False
        assert (busy.telegram_proxy or {}).get("host") == (old_busy_proxy or {}).get("host")
        assert busy.id in result["kept"]
        fresh = {
            row.host: row
            for row in (
                await test_session.execute(
                    select(CustomProxy).where(CustomProxy.custom_automation_id == custom_automation.id)
                )
            ).scalars().all()
        }
        assert fresh["10.7.6.8"].id not in set(busy_pool.proxy_set_ids)
        assert list(free_pool.proxy_set_ids) == [fresh["10.7.6.8"].id, fresh["10.7.6.9"].id]
        assert free_pool.proxy_id == fresh["10.7.6.8"].id
        assert set(old_busy).isdisjoint(free_pool.proxy_set_ids)
        assert free.id in result["changed"]

        short = await replace_account_proxy_sets(
            test_session,
            custom_automation.id,
            [busy.id, free.id],
            "10.7.6.7:1080",
        )
        await test_session.commit()
        await test_session.refresh(busy_pool)
        await test_session.refresh(free_pool)
        assert list(busy_pool.proxy_set_ids) == old_busy
        assert busy_pool.proxy_id == old_busy[0]
        assert busy.id in short["kept"]
        seven = await test_session.scalar(
            select(CustomProxy).where(
                CustomProxy.custom_automation_id == custom_automation.id,
                CustomProxy.host == "10.7.6.7",
            )
        )
        assert seven is not None
        assert free_pool.proxy_id == seven.id
        assert list(free_pool.proxy_set_ids) == [seven.id]
        assert free.id in short["changed"]
        assert free.id not in short["without_proxy"]

    async def test_busy_socket_does_not_block_other_selected(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        monkeypatch,
    ):
        from unittest.mock import AsyncMock

        from app.alembic.models import CustomProxy
        from app.services.custom import proxy_service as ps
        from app.services.custom.proxy_service import bind_account_proxy, replace_account_proxy_sets, replace_proxy_list

        monkeypatch.setattr(ps, "probe_proxy_tcp", AsyncMock(return_value=True))
        await replace_proxy_list(
            test_session,
            custom_automation,
            "10.7.8.1:1080\n10.7.8.2:1080\n10.7.8.3:1080\n10.7.8.4:1080",
        )
        earlier = await self._add_account(
            test_session, custom_automation, username="replace_earlier", phone="+79997500001"
        )
        busy = await self._add_account(
            test_session, custom_automation, username="replace_later_busy", phone="+79997500002"
        )
        rows = (
            await test_session.execute(
                select(CustomProxy)
                .where(CustomProxy.custom_automation_id == custom_automation.id)
                .order_by(CustomProxy.host.asc())
            )
        ).scalars().all()
        by_host = {row.host: row for row in rows}
        earlier_pool = await self._pool_for(test_session, earlier)
        busy_pool = await self._pool_for(test_session, busy)
        bind_account_proxy(earlier_pool, earlier, by_host["10.7.8.1"])
        earlier_pool.proxy_set_ids = [by_host["10.7.8.1"].id, by_host["10.7.8.2"].id]
        bind_account_proxy(busy_pool, busy, by_host["10.7.8.3"])
        busy_pool.proxy_set_ids = [by_host["10.7.8.3"].id, by_host["10.7.8.4"].id]
        await test_session.commit()
        old_busy = list(busy_pool.proxy_set_ids)

        async def drop(account):
            return account.id != busy.id

        monkeypatch.setattr(ps, "_drop_live_session", drop)
        result = await replace_account_proxy_sets(
            test_session,
            custom_automation.id,
            [earlier.id, busy.id],
            "10.7.8.9:1080\n10.7.8.3:1080\n10.7.8.4:1080\n10.7.8.1:1080",
        )
        await test_session.commit()
        await test_session.refresh(earlier_pool)
        await test_session.refresh(busy_pool)
        fresh = await test_session.scalar(
            select(CustomProxy).where(
                CustomProxy.custom_automation_id == custom_automation.id,
                CustomProxy.host == "10.7.8.9",
            )
        )
        assert fresh is not None
        assert list(busy_pool.proxy_set_ids) == old_busy
        assert busy_pool.proxy_id == old_busy[0]
        assert busy.id in result["kept"]
        assert earlier.id in result["changed"]
        assert earlier_pool.proxy_id == fresh.id
        assert list(earlier_pool.proxy_set_ids) == [
            fresh.id,
            by_host["10.7.8.3"].id,
            by_host["10.7.8.4"].id,
            by_host["10.7.8.1"].id,
        ]
        assert by_host["10.7.8.2"].id not in set(earlier_pool.proxy_set_ids)
        assert set(old_busy).issubset(set(earlier_pool.proxy_set_ids))


class TestNeurocommentingDailyLimits:
    async def test_chat_cap_is_not_account_cap(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace

        from app.services.custom.neurocommenting_service import (
            account_comment_daily_limit,
            account_reached_daily_cap,
            chat_comment_daily_limit,
        )

        automation = SimpleNamespace(max_daily_messages_per_account=50)
        assert chat_comment_daily_limit({}) == 10
        assert chat_comment_daily_limit({"max_per_day": 3}) == 3
        assert account_comment_daily_limit(automation) == 50
        account = SimpleNamespace(
            daily_messages_sent=10,
            daily_messages_reset_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        assert account_reached_daily_cap(account, 10) is True
        assert account_reached_daily_cap(account, 50) is False

    async def test_stale_daily_counter_reads_as_zero(self):
        from datetime import datetime
        from types import SimpleNamespace

        from app.services.custom.rotation_service import current_daily_messages_sent

        account = SimpleNamespace(
            daily_messages_sent=10,
            daily_messages_reset_at=datetime(2026, 9, 18, 20, 43),
        )
        assert current_daily_messages_sent(account) == 0

    async def test_chat_comments_counted_per_channel(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from datetime import timedelta

        from app.alembic.models import AutomationActionLog
        from app.services.custom.neurocommenting_service import _count_chat_comments_today
        from app.services.custom.rotation_service import moscow_day_start_utc_naive

        account = SocialAccount(
            provider="telegram",
            phone_number="+79995000001",
            username="count_acc",
            display_name="count_acc",
            account_class=AccountClass.ONE_DAY.value,
            encrypted_session="mock_encrypted_session",
            session_file_path="sessions/count_acc.session",
            is_active=True,
        )
        test_session.add(account)
        await test_session.flush()
        started = moscow_day_start_utc_naive()
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="neurocommenting",
                target_id="11:100",
                target_type="chat_post",
                result="success",
                created_at=started,
            )
        )
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="neurocommenting",
                target_id="12:100",
                target_type="chat_post",
                result="success",
                created_at=started,
            )
        )
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="neurocommenting",
                target_id="11:99",
                target_type="chat_post",
                result="success",
                created_at=started - timedelta(days=1),
            )
        )
        await test_session.commit()
        assert await _count_chat_comments_today(test_session, custom_automation.id, 11) == 1
        assert await _count_chat_comments_today(test_session, custom_automation.id, 12) == 1


class TestProductionFieldLogic:
    async def _add_account(
        self,
        session: AsyncSession,
        automation: CustomAutomation,
        *,
        account_class: str,
        username: str,
        phone: str,
    ) -> SocialAccount:
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class

        pool = await get_or_create_default_pool(session, automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number=phone,
            username=username,
            display_name=username,
            account_class=account_class,
            encrypted_session="mock_encrypted_session",
            session_file_path=f"sessions/{username}.session",
            is_active=True,
            is_banned=False,
        )
        session.add(account)
        await session.flush()
        session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=account_class,
                custom_automation_id=automation.id,
                roles=default_roles_for_class(account_class),
            )
        )
        await session.commit()
        await session.refresh(account)
        return account

    async def _add_chat(self, session: AsyncSession, automation: CustomAutomation) -> ChatTarget:
        from app.alembic.models import ChatJoinStatus

        chat = ChatTarget(
            custom_automation_id=automation.id,
            provider="telegram",
            external_chat_id="join-chat",
            invite_link="https://t.me/joinchat",
            title="Join chat",
            chat_type="chat",
            mode="monitoring",
            source="manual",
            join_status=ChatJoinStatus.PENDING.value,
            is_active=True,
        )
        session.add(chat)
        await session.commit()
        await session.refresh(chat)
        return chat

    async def test_memberships_created_for_all_accounts(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import AccountChatMembership
        from app.services.custom.chat_membership_service import ensure_memberships_for_chat

        await self._add_account(
            test_session, custom_automation, account_class=AccountClass.TRUSTED.value, username="join_a", phone="+79991110001"
        )
        await self._add_account(
            test_session, custom_automation, account_class=AccountClass.MID.value, username="join_b", phone="+79991110002"
        )
        chat = await self._add_chat(test_session, custom_automation)
        created = await ensure_memberships_for_chat(test_session, custom_automation.id, chat)
        await test_session.commit()
        assert created == 1
        total = (
            await test_session.execute(
                select(func.count()).select_from(AccountChatMembership).where(
                    AccountChatMembership.chat_target_id == chat.id
                )
            )
        ).scalar_one()
        assert total == 1

    async def test_sync_chat_join_status_partial(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import AccountChatMembership, ChatJoinStatus, MembershipPurpose
        from app.services.custom.chat_membership_service import (
            ensure_memberships_for_chat,
            queue_actor_for_chat,
            sync_chat_join_status,
        )

        a = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.TRUSTED.value, username="partial_a", phone="+79991110003"
        )
        b = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.MID.value, username="partial_b", phone="+79991110004"
        )
        chat = await self._add_chat(test_session, custom_automation)
        await ensure_memberships_for_chat(
            test_session,
            custom_automation.id,
            chat,
            account_ids=[a.id],
            purpose=MembershipPurpose.WATCHER.value,
        )
        await queue_actor_for_chat(test_session, custom_automation.id, chat, b)
        membership = await test_session.scalar(
            select(AccountChatMembership).where(
                AccountChatMembership.chat_target_id == chat.id,
                AccountChatMembership.social_account_id == a.id,
            )
        )
        membership.join_status = ChatJoinStatus.JOINED.value
        await test_session.commit()
        status = await sync_chat_join_status(test_session, chat)
        await test_session.commit()
        assert status == ChatJoinStatus.PARTIAL.value

    async def test_dm_not_blocked_by_daily_cap(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.rotation_service import select_account_for_action

        custom_automation.max_daily_messages_per_account = 1
        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.TRUSTED.value, username="dm_cap", phone="+79991110005"
        )
        account.daily_messages_sent = 5
        await test_session.commit()
        selected = await select_account_for_action(test_session, custom_automation.id, "dm", consume_quota=False)
        assert selected is not None
        assert selected.id == account.id

    async def test_post_engagement_gap_two_skips(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.post_engagement import SKIP, claim_post_engagement

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.TRUSTED.value, username="gap_acc", phone="+79991110006"
        )
        first = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=1,
            post_id=10,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=False,
            activate_roll=lambda: 0.99,
        )
        assert first == "neurocommenting"
        second = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=1,
            post_id=11,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=False,
            activate_roll=lambda: 0.99,
            pick=lambda options: options[0],
        )
        assert second == "neurocommenting"
        other_channel = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=2,
            post_id=12,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=False,
            activate_roll=lambda: 0.99,
            pick=lambda options: options[0],
        )
        assert other_channel == "neurocommenting"

    async def test_post_engagement_skips_two_posts_after_action(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.post_engagement import SKIP, claim_post_engagement

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.TRUSTED.value, username="gap2_acc", phone="+79991110016"
        )
        acted = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=3,
            post_id=20,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            activate_roll=lambda: 0.0,
            pick=lambda options: "neurocommenting",
            pick_gap=lambda: 2,
            switch_roll=lambda: 1.0,
        )
        assert acted == "neurocommenting"
        assert await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=3,
            post_id=21,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            activate_roll=lambda: 0.0,
            pick=lambda options: "neurocommenting",
        ) == SKIP
        assert await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=3,
            post_id=22,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            activate_roll=lambda: 0.0,
            pick=lambda options: "shilling",
        ) == SKIP
        switched = await claim_post_engagement(
            test_session,
            automation_id=custom_automation.id,
            chat_target_id=3,
            post_id=23,
            account_id=account.id,
            neuro_enabled=True,
            shilling_enabled=True,
            activate_roll=lambda: 0.0,
            pick=lambda options: "neurocommenting",
            switch_roll=lambda: 1.0,
        )
        assert switched == SKIP

    async def test_error_feed_lists_failures(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import AutomationActionLog
        from app.services.custom.error_feed_service import list_error_feed

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.TRUSTED.value, username="err_acc", phone="+79991110007"
        )
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="join_chat",
                target_id="42",
                target_type="chat",
                result="error",
                error_message="FloodWait",
                payload={"chat_target_id": 42},
            )
        )
        await test_session.commit()
        data = await list_error_feed(test_session, custom_automation.id)
        assert data["total"] == 1
        assert data["items"][0]["action_type"] == "join_chat"
        assert data["items"][0]["error_message"] == "FloodWait"

    async def test_error_feed_hides_closed_comment_noise(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import AutomationActionLog
        from app.services.custom.error_feed_service import list_error_feed
        from app.services.custom.telegram_error_handler import log_action_error

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.TRUSTED.value, username="err_hide", phone="+79991110017"
        )
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="join_chat",
                target_id="144",
                target_type="chat",
                result="error",
                error_message="comments_closed",
                payload={"blackbox": True, "chat_target_id": 144},
            )
        )
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="shilling_post",
                target_id="99",
                target_type="chat_post",
                result="error",
                error_message="You can't write in this chat (caused by SetTypingRequest)",
                payload={},
            )
        )
        test_session.add(
            AutomationActionLog(
                custom_automation_id=custom_automation.id,
                social_account_id=account.id,
                action_type="join_chat",
                target_id="164",
                target_type="chat",
                result="error",
                error_message="Ссылка-приглашение истекла",
                payload={"chat_target_id": 164, "account_id": account.id},
            )
        )
        await test_session.commit()
        await log_action_error(
            test_session,
            account,
            action_type="join_chat",
            target_id="145",
            target_type="chat",
            payload={"blackbox": True},
            error_message="comments_closed",
            automation_id=custom_automation.id,
        )
        data = await list_error_feed(test_session, custom_automation.id)
        assert data["total"] == 0
        assert data["items"] == []

    async def test_inbound_dm_skips_existing_lead_peer(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.alembic.models import CustomLead, LeadStatus
        from app.services.custom.inbound_dm_service import _lead_exists_for_peer

        account = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value, username="in_dm", phone="+79991110008"
        )
        test_session.add(
            CustomLead(
                custom_automation_id=custom_automation.id,
                source="chat_monitoring",
                contact_type="telegram",
                contact_value="12345",
                assigned_account_id=account.id,
                status=LeadStatus.WARMING.value,
            )
        )
        await test_session.commit()
        assert await _lead_exists_for_peer(test_session, custom_automation.id, account.id, 12345, None) is True

    async def test_inbound_dm_backs_off_only_after_connection_error(
        self, test_session: AsyncSession, custom_automation: CustomAutomation, test_engine, monkeypatch
    ):
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from app.alembic import database
        from app.services.custom import inbound_dm_service as inbound

        offline = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value,
            username="dm_offline", phone="+79991110012",
        )
        other = await self._add_account(
            test_session, custom_automation, account_class=AccountClass.SHILLING.value,
            username="dm_other", phone="+79991110013",
        )
        monkeypatch.setattr(database, "async_session_maker", async_sessionmaker(test_engine, expire_on_commit=False))
        monkeypatch.setattr(inbound, "list_alive_session_accounts", AsyncMock(return_value=[offline, other]))
        monkeypatch.setattr(inbound, "farm_overlap_active_hours", lambda: True)
        monkeypatch.setattr(inbound, "account_may_reply_dm", lambda _account: True)
        monkeypatch.setattr(inbound, "account_humanization_should_idle", lambda _account: False)

        attempts = []

        def connect(account):
            attempts.append(account.id)
            if account.id == offline.id:
                raise ConnectionError("Connection to Telegram failed 2 time(s)")
            raise ValueError("unrelated failure")

        monkeypatch.setattr(inbound.TelegramAccountClient, "for_account", connect)
        await inbound.run_inbound_dm_pass(custom_automation.id)
        result = await inbound.run_inbound_dm_pass(custom_automation.id)
        assert result["connection_backoff"] == 1
        assert attempts == [offline.id, other.id, other.id]

        after_delay = inbound._utc_now() + timedelta(minutes=11)
        monkeypatch.setattr(inbound, "_utc_now", lambda: after_delay)
        result = await inbound.run_inbound_dm_pass(custom_automation.id)
        assert result["connection_backoff"] == 0
        assert attempts[-2:] == [offline.id, other.id]

    async def test_human_dm_delay_and_typing_bounds(self):
        from datetime import datetime, timedelta
        from types import SimpleNamespace

        from app.services.custom.human_dm import (
            REPLY_DELAY_MAX_SECONDS,
            REPLY_DELAY_MIN_SECONDS,
            is_ready_to_reply,
            stable_reply_delay_seconds,
            typing_duration_seconds,
        )

        delay = stable_reply_delay_seconds("peer:42")
        assert REPLY_DELAY_MIN_SECONDS <= delay <= REPLY_DELAY_MAX_SECONDS
        assert stable_reply_delay_seconds("peer:42") == delay
        fresh = SimpleNamespace(date=datetime.utcnow())
        assert is_ready_to_reply(fresh, "peer:42") is False
        assert is_ready_to_reply(fresh, "peer:42", lab_mode=True) is True
        old = SimpleNamespace(date=datetime.utcnow() - timedelta(minutes=5))
        assert is_ready_to_reply(old, "peer:42") is True
        assert 2.0 <= typing_duration_seconds("ok") <= 18.0
        assert typing_duration_seconds("hi", lab_mode=True) == 0.0
        assert typing_duration_seconds("x" * 500) >= typing_duration_seconds("hi")

    async def test_lab_upsert_reuses_existing_chat_without_duplicate_error(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.test_lab_service import _upsert_lab_chat

        existing = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="https://t.me/seojarvistest",
            external_chat_id="123456789",
            title="SEO",
            chat_type="channel",
            mode="monitoring",
            source="manual",
            join_status="pending",
            is_active=True,
        )
        test_session.add(existing)
        await test_session.commit()

        class _Entity:
            id = 123456789
            title = "SEO"
            username = "seojarvistest"
            broadcast = True
            megagroup = False

        async def fake_preview(session, automation_id, parsed):
            return _Entity()

        with patch("app.services.custom.test_lab_service.preview_chat_entity", fake_preview):
            with patch(
                "app.services.custom.test_lab_service.ensure_memberships_for_chat",
                new=AsyncMock(return_value=0),
            ):
                chat = await _upsert_lab_chat(
                    test_session,
                    custom_automation.id,
                    "@seojarvistest",
                    mode="neurocommenting",
                )
        assert chat.id == existing.id
        assert chat.source == "test"
        assert chat.mode == "neurocommenting"


class TestAccountPacingAndSessions:
    async def _add_account(
        self,
        session: AsyncSession,
        automation: CustomAutomation,
        *,
        username: str,
        phone: str,
    ) -> SocialAccount:
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class

        pool = await get_or_create_default_pool(session, automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number=phone,
            username=username,
            display_name=username,
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock_encrypted_session",
            session_file_path=f"sessions/{username}.session",
            is_active=True,
            is_banned=False,
        )
        session.add(account)
        await session.flush()
        session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=automation.id,
                roles=default_roles_for_class(AccountClass.TRUSTED.value),
            )
        )
        await session.commit()
        await session.refresh(account)
        return account

    async def test_resting_account_is_skipped(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from datetime import timedelta

        from app.services.custom.account_pacing import schedule_account_rest
        from app.services.custom.rotation_service import select_account_for_action

        account = await self._add_account(
            test_session, custom_automation, username="rest_acc", phone="+79991112201"
        )
        schedule_account_rest(account, seconds=600)
        await test_session.commit()
        assert await select_account_for_action(test_session, custom_automation.id, "commenting") is None
        selected = await select_account_for_action(
            test_session, custom_automation.id, "commenting", ignore_rest=True
        )
        assert selected is not None and selected.id == account.id
        account.next_action_at = account.next_action_at - timedelta(minutes=11)
        await test_session.commit()
        selected = await select_account_for_action(test_session, custom_automation.id, "commenting")
        assert selected is not None and selected.id == account.id

    async def test_failed_action_retries_after_three_to_five_minutes(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from datetime import datetime, timezone

        from app.services.custom.telegram_error_handler import execute_with_telegram_retry

        account = await self._add_account(
            test_session, custom_automation, username="retry_acc", phone="+79991112202"
        )
        sleeps: list[float] = []

        async def fake_sleep(seconds):
            sleeps.append(seconds)

        async def fail():
            raise RuntimeError("temporary telegram rpc failure")

        with patch("app.services.custom.telegram_error_handler.asyncio.sleep", fake_sleep):
            with pytest.raises(RuntimeError, match="temporary telegram rpc failure"):
                await execute_with_telegram_retry(
                    test_session,
                    account,
                    fail,
                    action_type="commenting",
                    automation_id=custom_automation.id,
                )
        assert sleeps == []
        assert account.next_action_at is not None
        wait = (account.next_action_at - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds()
        assert 170 <= wait <= 310

    async def test_join_does_not_start_ten_minute_write_rest(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.telegram_error_handler import execute_with_telegram_retry

        account = await self._add_account(
            test_session, custom_automation, username="join_rest_acc", phone="+79991112203"
        )

        async def ok():
            return "joined"

        await execute_with_telegram_retry(
            test_session,
            account,
            ok,
            action_type="join_chat",
            automation_id=custom_automation.id,
        )
        assert account.next_action_at is None

        async def send_ok():
            return "sent"

        await execute_with_telegram_retry(
            test_session,
            account,
            send_ok,
            action_type="neurocommenting",
            automation_id=custom_automation.id,
        )
        # Target writes stay in the work window; they do not start a 10–70 min flash rest.
        assert account.next_action_at is None

    async def test_prune_keeps_current_and_spare(self):
        from types import SimpleNamespace

        from app.services.custom.session_hygiene_service import extra_authorization_hashes
        from app.services.telegram_userbot_auth import DEVICE_MODEL_SPARE

        auths = [
            SimpleNamespace(hash=0, device_model="RSD Platform"),
            SimpleNamespace(hash=111, device_model=DEVICE_MODEL_SPARE),
            SimpleNamespace(hash=222, device_model="iPhone 15"),
            SimpleNamespace(hash=333, device_model="Telegram Desktop"),
        ]
        assert extra_authorization_hashes(auths, spare_hash=111) == [222, 333]
        assert extra_authorization_hashes(auths, spare_hash=None) == [222, 333]
        auths_after_promote = [
            SimpleNamespace(hash=0, device_model=DEVICE_MODEL_SPARE),
            SimpleNamespace(hash=50, device_model="RSD Platform"),
            SimpleNamespace(hash=222, device_model="iPhone 15"),
        ]
        assert extra_authorization_hashes(auths_after_promote, spare_hash=None) == [222]

    async def test_promote_spare_swaps_session(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        tmp_path,
        monkeypatch,
    ):
        from app.config import settings
        from app.services.account_pool_service import encrypt_session_bytes
        from app.services.custom.session_hygiene_service import promote_spare_session

        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        main_rel = f"sessions/{custom_automation.id}/main.session"
        spare_rel = f"sessions/{custom_automation.id}/9_spare.session"
        main_path = tmp_path / main_rel
        spare_path = tmp_path / spare_rel
        main_path.parent.mkdir(parents=True, exist_ok=True)
        main_path.write_bytes(b"SQLite format 3\x00" + b"\x00" * 64)
        spare_bytes = b"SQLite format 3\x00" + b"\x01" * 64
        spare_path.write_bytes(spare_bytes)
        account = await self._add_account(
            test_session, custom_automation, username="spare_acc", phone="+79991112203"
        )
        account.session_file_path = main_rel
        account.encrypted_session = encrypt_session_bytes(main_path.read_bytes())
        account.encrypted_spare_session = encrypt_session_bytes(spare_bytes)
        account.spare_session_file_path = spare_rel
        account.spare_authorization_hash = 111
        await test_session.commit()
        assert promote_spare_session(account) is True
        await test_session.commit()
        await test_session.refresh(account)
        assert account.is_active is True
        assert account.encrypted_spare_session is None
        assert account.spare_session_file_path is None
        assert account.spare_authorization_hash is None
        assert main_path.read_bytes() == spare_bytes

    async def test_duplicated_auth_key_does_not_revoke_account(
        self, test_session: AsyncSession, custom_automation: CustomAutomation
    ):
        from app.services.custom.telegram_error_handler import execute_with_telegram_retry

        account = await self._add_account(
            test_session, custom_automation, username="dup_session", phone="+79991112209"
        )

        async def duplicated():
            raise type("AuthKeyDuplicatedError", (Exception,), {})(
                "The authorization key (session file) was used under two different IP addresses simultaneously"
            )

        with pytest.raises(Exception, match="authorization key"):
            await execute_with_telegram_retry(
                test_session,
                account,
                duplicated,
                action_type="neurocommenting",
                automation_id=custom_automation.id,
            )
        await test_session.refresh(account)
        assert account.is_active is True
        assert account.is_banned is False

    async def test_health_check_busy_session_stays_active(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
        tmp_path,
        monkeypatch,
    ):
        from app.config import settings
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_health_worker import AccountHealthWorker

        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        session_rel = Path("sessions") / str(custom_automation.id) / "busy.session"
        session_file = tmp_path / session_rel
        session_file.parent.mkdir(parents=True, exist_ok=True)
        session_file.write_bytes(b"SQLite format 3\x00" + b"\x00" * 32)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000077",
            username="busyuser",
            encrypted_session="x",
            session_file_path=str(session_rel).replace("\\", "/"),
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.ONE_DAY.value,
                custom_automation_id=custom_automation.id,
            )
        )
        await test_session.commit()
        account_id = account.id

        class _FakeClient:
            async def __aenter__(self):
                raise type("AuthKeyDuplicatedError", (Exception,), {})(
                    "The authorization key (session file) was used under two different IP addresses simultaneously"
                )

            async def __aexit__(self, *args):
                return False

        fake = _FakeClient()
        mock_cls = MagicMock()
        mock_cls.return_value = fake
        mock_cls.for_account.return_value = fake
        with patch(
            "app.services.custom.account_health_worker.TelegramAccountClient",
            mock_cls,
        ):
            result = await AccountHealthWorker().process_account(
                test_session, custom_automation.id, account_id
            )
        assert result["status"] == "retry"
        saved = await test_session.get(SocialAccount, account_id)
        assert saved.is_active is True
        assert saved.is_banned is False


class TestPeerDialogAndWarmupPacing:
    async def test_warmup_and_peer_gaps_are_human(self):
        from app.services.custom.account_peer_dialog_service import (
            DAILY_MAX_MESSAGES,
            DAILY_MIN_MESSAGES,
            MAX_PEER_SENDS_PER_PASS,
            MAX_PEER_STARTS_PER_PASS,
            PEER_GAP_MAX_SECONDS,
            PEER_GAP_MIN_SECONDS,
            daily_message_target,
            peer_gap_seconds,
            peer_start_delay_seconds,
        )
        from app.services.custom.account_warmup_service import (
            WARMUP_GAP_MAX_SECONDS,
            WARMUP_GAP_MIN_SECONDS,
            warmup_gap_seconds,
        )

        for _ in range(20):
            gap = warmup_gap_seconds()
            assert WARMUP_GAP_MIN_SECONDS <= gap <= WARMUP_GAP_MAX_SECONDS
            peer = peer_gap_seconds()
            assert PEER_GAP_MIN_SECONDS <= peer <= PEER_GAP_MAX_SECONDS
            start = peer_start_delay_seconds()
            assert 10 * 60 <= start <= PEER_GAP_MAX_SECONDS
            target = daily_message_target()
            assert DAILY_MIN_MESSAGES <= target <= DAILY_MAX_MESSAGES
        assert MAX_PEER_SENDS_PER_PASS == 1
        assert MAX_PEER_STARTS_PER_PASS == 1

    async def test_warmup_sends_one_line_not_burst(self):
        from types import SimpleNamespace
        from datetime import datetime, timedelta, timezone

        from app.services.custom.account_warmup_service import _due_for_next_message

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        pool = SimpleNamespace(
            warmup_status="warming",
            warmup_message_index=1,
            warmup_next_at=now + timedelta(hours=1),
            warmup_started_at=now - timedelta(days=1),
            warmup_last_dialog_at=None,
        )
        assert _due_for_next_message(pool, now=now) is False
        pool.warmup_next_at = now - timedelta(minutes=1)
        assert _due_for_next_message(pool, now=now) is True

    async def test_banned_in_supergroups_is_channel_ban_not_spamblock(self):
        from app.services.custom.telegram_error_handler import _classify_telegram_error

        exc = Exception("You're banned from sending messages in supergroups/channels (caused by SendMessageRequest)")
        assert _classify_telegram_error(exc)["kind"] == "channel_banned"
        join_req = Exception("You have successfully requested to join this chat or channel (caused by JoinChannelRequest)")
        assert _classify_telegram_error(join_req)["kind"] == "join_request"

    async def test_channel_banned_skips_commenting_but_allows_dm(
        self,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from datetime import datetime, timedelta, timezone

        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class
        from app.services.custom.rotation_service import select_account_for_action

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79991119901",
            username="chan_ban",
            display_name="chan_ban",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/chan_ban.session",
            is_active=True,
            is_banned=False,
            is_channel_banned=True,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=10),
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
                roles=default_roles_for_class(AccountClass.TRUSTED.value),
            )
        )
        await test_session.commit()
        assert await select_account_for_action(test_session, custom_automation.id, "commenting") is None
        selected = await select_account_for_action(test_session, custom_automation.id, "dm", consume_quota=False)
        assert selected is not None
        assert selected.id == account.id

    async def test_pair_accounts_no_self_chat(self):
        from types import SimpleNamespace

        from app.services.custom.account_peer_dialog_service import pair_accounts

        accounts = [SimpleNamespace(id=i) for i in range(5)]
        pairs = pair_accounts(accounts, rng=__import__("random").Random(1))
        assert len(pairs) == 2
        for left, right in pairs:
            assert left.id != right.id

    async def test_pair_accounts_covering_includes_leftover(self):
        from types import SimpleNamespace

        from app.services.custom.account_peer_dialog_service import pair_accounts_covering

        accounts = [SimpleNamespace(id=i) for i in range(5)]
        pairs = pair_accounts_covering(accounts, rng=__import__("random").Random(1))
        used = {account.id for pair in pairs for account in pair}
        assert used == {0, 1, 2, 3, 4}
        for left, right in pairs:
            assert left.id != right.id


class TestUbtJobsAndStats:
    async def test_jobs_and_stats_endpoints(
        self,
        client: AsyncClient,
        client_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from datetime import datetime, timedelta, timezone

        from app.alembic.models import ChatJoinStatus, CustomJob
        from app.services.account_pool_service import get_or_create_default_pool

        headers = {"Authorization": f"Bearer {client_token}"}
        jobs = await client.get(
            f"/api/custom/automations/{custom_automation.id}/jobs",
            headers=headers,
        )
        assert jobs.status_code == 200
        assert jobs.json()["items"] == []

        empty = await client.get(
            f"/api/custom/automations/{custom_automation.id}/stats",
            headers=headers,
        )
        assert empty.status_code == 200
        body = empty.json()
        assert body["dashboard"]["accounts"] == 0
        assert body["dashboard"]["jobs"] == 0
        assert "parsed" not in str(body).lower()
        assert body["history"]["summary"]["neurocommenting"]["attempts"] == 0

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000321",
            username="stats_acc",
            display_name="Stats Acc",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock_encrypted_session",
            session_file_path="sessions/stats_acc.session",
            is_active=True,
            is_banned=False,
            telegram_proxy={"host": "1.1.1.1", "port": 1080},
            account_age_days=12,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
            )
        )
        chat = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            external_chat_id="-100321",
            invite_link="https://t.me/stats_channel",
            title="Stats Channel",
            chat_type="channel",
            mode="neurocommenting",
            source="manual",
            join_status=ChatJoinStatus.JOINED.value,
            is_active=True,
            comments_open=True,
        )
        test_session.add(chat)
        await test_session.flush()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for result in ("success", "success", "error"):
            test_session.add(
                AutomationActionLog(
                    custom_automation_id=custom_automation.id,
                    social_account_id=account.id,
                    action_type="neurocommenting",
                    target_id=f"{chat.id}:11",
                    target_type="chat_post",
                    result=result,
                    payload={"chat_target_id": chat.id, "chat_title": chat.title, "text": "Комментарий"},
                    created_at=now - timedelta(hours=1),
                )
            )
        test_session.add(
            CustomJob(
                custom_automation_id=custom_automation.id,
                category="module",
                job_type="neurocommenting",
                title="Нейрокомментинг",
                status="completed",
                params={},
                result={},
                logs=[],
            )
        )
        await test_session.commit()

        stats = await client.get(
            f"/api/custom/automations/{custom_automation.id}/stats?history_type=neurocommenting&min_attempts=1",
            headers=headers,
        )
        assert stats.status_code == 200
        payload = stats.json()
        for history_type in ("warmup", "masspriming", "parser"):
            extra = await client.get(
                f"/api/custom/automations/{custom_automation.id}/stats?history_type={history_type}&min_attempts=1",
                headers=headers,
            )
            assert extra.status_code == 200, extra.text
        payload = stats.json()
        assert payload["dashboard"]["accounts"] == 1
        assert payload["dashboard"]["chats"] == 1
        assert payload["dashboard"]["jobs"] >= 1
        assert payload["dashboard"]["comments"] == 2
        assert payload["accounts"]["with_proxy"] == 1
        assert payload["history"]["summary"]["neurocommenting"]["attempts"] == 3
        assert payload["history"]["summary"]["neurocommenting"]["success"] == 2
        assert payload["history"]["items"]
        assert payload["history"]["whitelist"] or payload["history"]["generated_blacklist"]

        listed = await client.get(
            f"/api/custom/automations/{custom_automation.id}/jobs",
            headers=headers,
        )
        assert listed.status_code == 200
        assert listed.json()["total"] >= 1

        boxed = await client.post(
            f"/api/custom/automations/{custom_automation.id}/stats/blacklist",
            headers=headers,
            json={"query": "Stats Channel"},
        )
        assert boxed.status_code == 200
        after = await client.get(
            f"/api/custom/automations/{custom_automation.id}/stats",
            headers=headers,
        )
        assert after.status_code == 200
        assert after.json()["history"]["blacklist"]


class TestNeurocommentingModule:
    async def test_module_screen_save_and_run_guard(
        self,
        client: AsyncClient,
        client_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import ChatJoinStatus
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class

        headers = {"Authorization": f"Bearer {client_token}"}
        empty = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/neurocommenting",
            headers=headers,
        )
        assert empty.status_code == 200
        body = empty.json()
        assert body["enabled"] is False
        assert body["settings"]["post_filter"] == "new"
        assert "Аккаунты не выбраны" in body["issues"]

        blocked = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/neurocommenting/run",
            headers=headers,
            json=body["settings"],
        )
        assert blocked.status_code == 400

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000444",
            username="nc_acc",
            display_name="NC Acc",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/nc_acc.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
                roles=default_roles_for_class(AccountClass.TRUSTED.value),
            )
        )
        chat = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="https://t.me/nc_channel",
            title="NC Channel",
            chat_type="channel",
            mode="neurocommenting",
            source="manual",
            join_status=ChatJoinStatus.JOINED.value,
            is_active=True,
            comments_open=True,
        )
        test_session.add(chat)
        await test_session.commit()
        await test_session.refresh(account)
        await test_session.refresh(chat)

        saved = await client.put(
            f"/api/custom/automations/{custom_automation.id}/modules/neurocommenting",
            headers=headers,
            json={
                "enabled": True,
                "account_ids": [account.id],
                "chat_ids": [chat.id],
                "post_filter": "keywords",
                "keywords": ["seo", "сайт"],
                "probability": 80,
                "min_words": 12,
                "max_per_chat": 4,
                "delay_before_min": 90,
                "delay_before_max": 150,
            },
        )
        assert saved.status_code == 200
        payload = saved.json()
        assert payload["enabled"] is True
        assert payload["settings"]["account_ids"] == [account.id]
        assert payload["settings"]["chat_ids"] == [chat.id]
        assert payload["settings"]["keywords"] == ["seo", "сайт"]
        assert payload["issues"] == []

        started = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/neurocommenting/run",
            headers=headers,
            json=payload["settings"] | {"enabled": True},
        )
        assert started.status_code == 200
        assert started.json()["status"] == "started"
        assert started.json()["job_id"].startswith("job:")


class TestNeurochattingModule:
    async def test_module_screen_save_and_run_guard(
        self,
        client: AsyncClient,
        client_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import ChatJoinStatus
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class

        headers = {"Authorization": f"Bearer {client_token}"}
        empty = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/neurochatting",
            headers=headers,
        )
        assert empty.status_code == 200
        body = empty.json()
        assert body["enabled"] is False
        assert body["settings"]["reply_mode"] == "interval"
        assert body["settings"]["probability"] == 30
        assert "Аккаунты не выбраны" in body["issues"]
        assert "Группы не указаны" in body["issues"]

        blocked = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/neurochatting/run",
            headers=headers,
            json=body["settings"],
        )
        assert blocked.status_code == 400

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000555",
            username="chat_acc",
            display_name="Chat Acc",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/chat_acc.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
                roles=default_roles_for_class(AccountClass.TRUSTED.value),
            )
        )
        chat = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="https://t.me/chat_group",
            title="Chat Group",
            chat_type="supergroup",
            mode="discussion",
            source="manual",
            join_status=ChatJoinStatus.JOINED.value,
            is_active=True,
        )
        test_session.add(chat)
        await test_session.commit()
        await test_session.refresh(account)
        await test_session.refresh(chat)

        saved = await client.put(
            f"/api/custom/automations/{custom_automation.id}/modules/neurochatting",
            headers=headers,
            json={
                "enabled": True,
                "account_ids": [account.id],
                "chat_ids": [chat.id],
                "reply_mode": "triggers",
                "keywords": ["вопрос", "помощь"],
                "probability": 40,
                "max_per_chat": 2,
                "only_joined": True,
                "context_depth": 5,
                "delay_before_min": 42,
                "delay_before_max": 78,
            },
        )
        assert saved.status_code == 200
        payload = saved.json()
        assert payload["enabled"] is True
        assert payload["settings"]["account_ids"] == [account.id]
        assert payload["settings"]["chat_ids"] == [chat.id]
        assert payload["settings"]["keywords"] == ["вопрос", "помощь"]
        assert payload["settings"]["only_joined"] is True
        assert payload["issues"] == []

        started = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/neurochatting/run",
            headers=headers,
            json=payload["settings"] | {"enabled": True},
        )
        assert started.status_code == 200
        assert started.json()["status"] == "started"
        assert started.json()["job_id"].startswith("job:")


class TestMasslookingModule:
    async def test_module_screen_save_and_run_guard(
        self,
        client: AsyncClient,
        client_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class
        from app.services.custom.masslooking_service import normalize_story_targets

        assert normalize_story_targets("@ChannelName\nhttps://t.me/other\n+invitehash") == ["@channelname", "@other"]

        headers = {"Authorization": f"Bearer {client_token}"}
        empty = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/masslooking",
            headers=headers,
        )
        assert empty.status_code == 200
        body = empty.json()
        assert body["enabled"] is False
        assert body["settings"]["view_feed"] is True
        assert body["settings"]["max_per_hour"] == 30
        assert "Выберите хотя бы один аккаунт" in body["issues"]

        blocked = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/masslooking/run",
            headers=headers,
            json=body["settings"],
        )
        assert blocked.status_code == 400

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000666",
            username="look_acc",
            display_name="Look Acc",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/look_acc.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
                roles=default_roles_for_class(AccountClass.TRUSTED.value),
            )
        )
        await test_session.commit()
        await test_session.refresh(account)

        saved = await client.put(
            f"/api/custom/automations/{custom_automation.id}/modules/masslooking",
            headers=headers,
            json={
                "enabled": True,
                "account_ids": [account.id],
                "targets": ["@demo_channel", "https://t.me/stories_user"],
                "stories_limit": 10,
                "max_per_account": 50,
                "skip_seen": True,
                "skip_hours": 24,
                "view_feed": True,
            },
        )
        assert saved.status_code == 200
        payload = saved.json()
        assert payload["enabled"] is True
        assert payload["settings"]["account_ids"] == [account.id]
        assert payload["settings"]["targets"] == ["@demo_channel", "@stories_user"]
        assert payload["issues"] == []

        started = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/masslooking/run",
            headers=headers,
            json=payload["settings"] | {"enabled": True},
        )
        assert started.status_code == 200
        assert started.json()["status"] == "started"
        assert started.json()["job_id"].startswith("job:")


class TestChatBroadcastsModule:
    async def test_spintax_and_vars(self):
        from types import SimpleNamespace

        from app.services.custom.chat_broadcast_service import apply_spintax, fill_broadcast_vars, normalize_broadcast_messages

        assert normalize_broadcast_messages(["  hello  ", {"text": "second"}, ""]) == [
            {"text": "hello"},
            {"text": "second"},
        ]
        spun = apply_spintax("{alpha|alpha}")
        assert spun == "alpha"
        chat = SimpleNamespace(title="Demo Group", invite_link="https://t.me/demo_group")
        account = SimpleNamespace(display_name="Ivan Petrov", username="ivan")
        filled = fill_broadcast_vars("Hi {group_title} from {my_first_name} @{group_username}", chat=chat, account=account)
        assert filled == "Hi Demo Group from Ivan @demo_group"

        from app.services.custom.account_session_orchestrator import _enabled_streams
        from app.services.custom.scheduler_manager import CustomAutomationScheduler

        jobs = CustomAutomationScheduler._enabled_jobs(
            SimpleNamespace(
                is_chat_monitoring_enabled=False,
                is_neurocommenting_enabled=False,
                is_digital_footprint_enabled=False,
                is_dmp_one_enabled=False,
                is_amocrm_enabled=False,
                is_shilling_enabled=False,
                module_settings={"chat_broadcasts": {"enabled": True}},
            )
        )
        assert "account_sessions" in jobs
        assert "chat_broadcast" not in jobs
        names = {
            name
            for name, _fn in _enabled_streams(
                SimpleNamespace(
                    is_neurocommenting_enabled=False,
                    is_digital_footprint_enabled=False,
                    is_shilling_enabled=False,
                    account_warmup_enabled=False,
                    module_settings={"chat_broadcasts": {"enabled": True}},
                )
            )
        }
        assert "chat_broadcast" in names
        assert CustomAutomationScheduler._has_modules_on(
            SimpleNamespace(
                is_chat_monitoring_enabled=False,
                is_neurocommenting_enabled=False,
                is_digital_footprint_enabled=False,
                is_dmp_one_enabled=False,
                is_amocrm_enabled=False,
                is_shilling_enabled=False,
                module_settings={"chat_broadcasts": {"enabled": True}},
            )
        ) is True

    async def test_module_screen_save_and_run_guard(
        self,
        client: AsyncClient,
        client_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import ChatJoinStatus
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class

        headers = {"Authorization": f"Bearer {client_token}"}
        empty = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/chat-broadcasts",
            headers=headers,
        )
        assert empty.status_code == 200
        body = empty.json()
        assert body["enabled"] is False
        assert body["settings"]["only_joined"] is True
        assert body["settings"]["first_mode"] == "template"
        assert body["settings"]["imitate_typing"] is True
        assert "Выберите хотя бы один аккаунт" in body["issues"]
        assert "Добавьте хотя бы одно сообщение в цепочку" in body["issues"]

        blocked = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/chat-broadcasts/run",
            headers=headers,
            json=body["settings"],
        )
        assert blocked.status_code == 400

        rejected = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/chat-broadcasts/groups",
            headers=headers,
            json={"links": "https://t.me/addlist/abc123"},
        )
        assert rejected.status_code == 200
        assert any("addlist" in item.lower() for item in rejected.json().get("add_errors") or [])

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000777",
            username="bc_acc",
            display_name="Broadcast Acc",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/bc_acc.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
                roles=default_roles_for_class(AccountClass.TRUSTED.value),
            )
        )
        chat = ChatTarget(
            custom_automation_id=custom_automation.id,
            provider="telegram",
            invite_link="https://t.me/bc_group",
            title="Broadcast Group",
            chat_type="supergroup",
            mode="monitoring",
            source="manual",
            join_status=ChatJoinStatus.JOINED.value,
            is_active=True,
        )
        test_session.add(chat)
        await test_session.commit()
        await test_session.refresh(account)
        await test_session.refresh(chat)

        saved = await client.put(
            f"/api/custom/automations/{custom_automation.id}/modules/chat-broadcasts",
            headers=headers,
            json={
                "enabled": True,
                "account_ids": [account.id],
                "chat_ids": [chat.id],
                "only_joined": True,
                "first_mode": "template",
                "messages": [{"text": "Привет, {group_title}! {ок|хорошо}"}],
                "skip_errors": True,
                "skip_sent": True,
                "imitate_typing": True,
                "delay_group_min": 30,
                "delay_group_max": 90,
            },
        )
        assert saved.status_code == 200, saved.text
        payload = saved.json()
        assert payload["enabled"] is True
        assert payload["settings"]["account_ids"] == [account.id]
        assert payload["settings"]["messages"][0]["text"].startswith("Привет")
        assert payload["issues"] == []

        started = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/chat-broadcasts/run",
            headers=headers,
            json=payload["settings"] | {"enabled": True},
        )
        assert started.status_code == 200
        assert started.json()["status"] == "started"
        assert started.json()["job_id"].startswith("job:")

        preset = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/chat-broadcasts/presets",
            headers=headers,
            json={"name": "Утро"},
        )
        assert preset.status_code == 200
        assert any(item["name"] == "Утро" for item in preset.json()["settings"]["presets"])


class TestNeuroshillingModule:
    async def test_module_screen_save_and_run_guard(
        self,
        client: AsyncClient,
        client_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import SHILLING_ANSWER_ROLE, SHILLING_QUESTION_ROLE

        headers = {"Authorization": f"Bearer {client_token}"}
        empty = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/neuroshilling",
            headers=headers,
        )
        assert empty.status_code == 200
        body = empty.json()
        assert body["enabled"] is False
        assert body["settings"]["chat_shilling"] is True
        assert body["settings"]["post_shilling"] is True
        assert body["settings"]["unique_messages"] is True
        assert "Выберите хотя бы два аккаунта" in body["issues"]
        assert "Модуль нейрошиллинга выключен" in body["issues"]
        assert body["setup"]
        assert body["reply"]

        blocked = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/neuroshilling/run",
            headers=headers,
            json=body["settings"],
        )
        assert blocked.status_code == 400

        missing_topic = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/neuroshilling/generate",
            headers=headers,
            json={"topic": ""},
        )
        assert missing_topic.status_code == 400

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        question = SocialAccount(
            provider="telegram",
            phone_number="+79990000881",
            username="ns_q",
            display_name="NS Question",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/ns_q.session",
            is_active=True,
            is_banned=False,
        )
        answer = SocialAccount(
            provider="telegram",
            phone_number="+79990000882",
            username="ns_a",
            display_name="NS Answer",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/ns_a.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add_all([question, answer])
        await test_session.flush()
        test_session.add_all(
            [
                PoolAccount(
                    account_pool_id=pool.id,
                    social_account_id=question.id,
                    assigned_class=AccountClass.TRUSTED.value,
                    custom_automation_id=custom_automation.id,
                    roles=[SHILLING_QUESTION_ROLE],
                ),
                PoolAccount(
                    account_pool_id=pool.id,
                    social_account_id=answer.id,
                    assigned_class=AccountClass.TRUSTED.value,
                    custom_automation_id=custom_automation.id,
                    roles=[SHILLING_ANSWER_ROLE],
                ),
            ]
        )
        await test_session.commit()
        await test_session.refresh(question)
        await test_session.refresh(answer)

        saved = await client.put(
            f"/api/custom/automations/{custom_automation.id}/modules/neuroshilling",
            headers=headers,
            json={
                "enabled": True,
                "account_ids": [question.id, answer.id],
                "chat_ids": [],
                "channel_ids": [],
                "chat_shilling": True,
                "post_shilling": True,
                "unique_messages": True,
                "skip_fresh": False,
                "delay_min": 8,
                "delay_max": 25,
                "setup": "Кто уже пробовал этот сервис?",
                "reply": "Пользуюсь сам, в личке расскажу как заходил.",
            },
        )
        assert saved.status_code == 200, saved.text
        payload = saved.json()
        assert payload["enabled"] is True
        assert payload["settings"]["account_ids"] == [question.id, answer.id]
        assert payload["settings"]["chat_ids"] == []
        assert payload["setup"].startswith("Кто уже")
        assert payload["issues"] == []

        checked = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/neuroshilling/check",
            headers=headers,
            json=payload["settings"] | {"enabled": True, "setup": payload["setup"], "reply": payload["reply"]},
        )
        assert checked.status_code == 200
        assert checked.json()["check"]["ok"] is True
        assert checked.json()["check"]["accounts"] == 2

        started = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/neuroshilling/run",
            headers=headers,
            json=payload["settings"] | {"enabled": True, "setup": payload["setup"], "reply": payload["reply"]},
        )
        assert started.status_code == 200
        assert started.json()["status"] == "started"
        assert started.json()["job_id"].startswith("job:")

        preset = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/neuroshilling/presets",
            headers=headers,
            json={"name": "Утро"},
        )
        assert preset.status_code == 200
        assert any(item["name"] == "Утро" for item in preset.json()["settings"]["presets"])


class TestWarmupModule:
    async def test_module_screen_save_and_run_guard(
        self,
        client: AsyncClient,
        client_token: str,
        admin_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from types import SimpleNamespace

        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class
        from app.services.custom.scheduler_manager import CustomAutomationScheduler

        headers = {"Authorization": f"Bearer {client_token}"}
        admin = {"Authorization": f"Bearer {admin_token}"}
        empty = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/warmup",
            headers=headers,
        )
        assert empty.status_code == 200
        body = empty.json()
        assert body["enabled"] is False
        assert body["settings"]["mode"] == "auto"
        assert body["settings"]["do_warmup_dms"] is True
        assert body["usernames"] == []
        assert "Прогрев выключен" in body["issues"]

        blocked = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/warmup/run",
            headers=headers,
            json=body["settings"],
        )
        assert blocked.status_code == 400

        jobs = CustomAutomationScheduler._enabled_jobs(
            SimpleNamespace(
                is_chat_monitoring_enabled=False,
                is_neurocommenting_enabled=False,
                is_digital_footprint_enabled=False,
                is_dmp_one_enabled=False,
                is_amocrm_enabled=False,
                is_shilling_enabled=False,
                test_channel_username="",
                telegram_bot_token_enc="",
                module_settings={"warmup": {"mode": "manual"}},
            )
        )
        assert "account_warmup" not in jobs
        assert "idle_browse" not in jobs
        assert "peer_dialog" not in jobs

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000991",
            username="wu_acc",
            display_name="Warmup Acc",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/wu_acc.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
                roles=default_roles_for_class(AccountClass.TRUSTED.value),
            )
        )
        await test_session.commit()
        await test_session.refresh(account)

        saved = await client.put(
            f"/api/custom/automations/{custom_automation.id}/modules/warmup",
            headers=headers,
            json={
                "enabled": True,
                "account_ids": [account.id],
                "mode": "auto",
                "do_peer_dialogs": False,
                "session_minutes": 4,
                "usernames": ["hacked_peer"],
            },
        )
        assert saved.status_code == 200, saved.text
        payload = saved.json()
        assert payload["enabled"] is True
        assert payload["settings"]["account_ids"] == [account.id]
        assert payload["settings"]["session_minutes"] == 4
        assert payload["settings"]["do_peer_dialogs"] is False
        assert payload["usernames"] == []
        assert payload["issues"] == []

        admin_saved = await client.put(
            f"/api/custom/automations/{custom_automation.id}/modules/warmup",
            headers=admin,
            json={
                "enabled": True,
                "account_ids": [account.id],
                "usernames": ["trusted_peer"],
                "messages": ["Привет", "Как дела?", "Что нового?"],
            },
        )
        assert admin_saved.status_code == 200
        assert admin_saved.json()["usernames"] == ["trusted_peer"]

        client_view = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/warmup",
            headers=headers,
        )
        assert client_view.json()["usernames"] == []
        assert client_view.json()["username_count"] == 1

        started = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/warmup/run",
            headers=headers,
            json=payload["settings"] | {"enabled": True},
        )
        assert started.status_code == 200
        assert started.json()["status"] == "started"
        assert started.json()["job_id"].startswith("job:")

        preset = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/warmup/presets",
            headers=headers,
            json={"name": "Утро"},
        )
        assert preset.status_code == 200
        assert any(item["name"] == "Утро" for item in preset.json()["settings"]["presets"])

    def test_scheduler_respects_warmup_toggles(self):
        from types import SimpleNamespace

        from app.services.custom.account_session_orchestrator import _enabled_streams
        from app.services.custom.scheduler_manager import CustomAutomationScheduler

        base = {
            "is_chat_monitoring_enabled": False,
            "is_neurocommenting_enabled": False,
            "is_digital_footprint_enabled": False,
            "is_dmp_one_enabled": False,
            "is_amocrm_enabled": False,
            "is_shilling_enabled": False,
            "test_channel_username": "",
            "telegram_bot_token_enc": "",
        }

        def stream_names(automation):
            return {name for name, _fn in _enabled_streams(automation)}

        off = SimpleNamespace(account_warmup_enabled=False, module_settings={"warmup": {"mode": "auto"}}, **base)
        jobs = CustomAutomationScheduler._enabled_jobs(off)
        assert "account_warmup" not in jobs
        assert "account_warmup" not in stream_names(off)
        assert {"idle_browse", "peer_dialog"} <= stream_names(off)
        assert CustomAutomationScheduler._has_modules_on(off) is False

        auto = SimpleNamespace(account_warmup_enabled=True, module_settings={"warmup": {"mode": "auto"}}, **base)
        assert {"account_warmup", "idle_browse", "peer_dialog"} <= stream_names(auto)
        assert CustomAutomationScheduler._has_modules_on(auto) is True

        no_peer = SimpleNamespace(
            account_warmup_enabled=True,
            module_settings={"warmup": {"mode": "auto", "do_peer_dialogs": False, "do_warmup_dms": True}},
            **base,
        )
        names = stream_names(no_peer)
        assert "peer_dialog" not in names
        assert "idle_browse" in names
        assert "account_warmup" in names

        no_dms = SimpleNamespace(
            account_warmup_enabled=True,
            module_settings={"warmup": {"mode": "auto", "do_warmup_dms": False}},
            **base,
        )
        names = stream_names(no_dms)
        assert "account_warmup" not in names
        assert "idle_browse" in names

        manual = SimpleNamespace(
            account_warmup_enabled=True,
            module_settings={"warmup": {"mode": "manual"}},
            **base,
        )
        assert "account_warmup" not in stream_names(manual)
        assert {"idle_browse", "peer_dialog"} <= stream_names(manual)
        assert CustomAutomationScheduler._has_modules_on(manual) is False

    def test_picker_filters_hide_in_work_and_proxy(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace

        from app.services.custom.module_account_filters import no_accounts_picked, skip_account_for_module

        today = datetime.now(timezone.utc).replace(tzinfo=None)
        idle = SimpleNamespace(id=1, is_active=True, telegram_proxy=None, daily_messages_sent=0, daily_messages_reset_at=today)
        busy = SimpleNamespace(id=2, is_active=True, telegram_proxy=None, daily_messages_sent=4, daily_messages_reset_at=today)
        proxied = SimpleNamespace(id=3, is_active=True, telegram_proxy="socks5://x", daily_messages_sent=0, daily_messages_reset_at=today)

        assert skip_account_for_module({"hide_in_work": True}, idle) is False
        assert skip_account_for_module({"hide_in_work": True}, busy) is True
        assert skip_account_for_module({"require_proxy": True}, idle) is True
        assert skip_account_for_module({"require_proxy": True}, proxied) is False
        pool = SimpleNamespace(proxy_id=12)
        assert skip_account_for_module({"require_proxy": True}, idle, pool) is False
        assert skip_account_for_module({"blacklisted_account_ids": [1]}, idle) is True
        assert skip_account_for_module({"blacklisted_account_ids": [1]}, busy) is False
        assert no_accounts_picked({}) is True
        assert no_accounts_picked({"account_ids": []}) is True
        assert no_accounts_picked({"account_ids": [3]}) is False


class TestMassprimingModule:
    async def test_toggle_ttl_never_sends_text(self):
        from types import SimpleNamespace

        from telethon.tl.functions.contacts import AddContactRequest
        from telethon.tl.functions.messages import SetHistoryTTLRequest

        from app.services.custom.masspriming_service import (
            is_primeable_user,
            normalize_prime_targets,
            prime_peer,
        )

        assert normalize_prime_targets("@Alice\nhttps://t.me/otheruser\n+79991234567\nhttps://t.me/+invitehash") == [
            "@alice",
            "@otheruser",
        ]
        assert is_primeable_user(SimpleNamespace(bot=False, deleted=False, is_self=False, broadcast=False)) is True
        assert is_primeable_user(SimpleNamespace(bot=True, deleted=False, is_self=False, broadcast=False)) is False
        assert is_primeable_user(SimpleNamespace(broadcast=True, megagroup=False, bot=False)) is False

        class FakeTelethon:
            def __init__(self):
                self.calls = []

            async def __call__(self, request):
                self.calls.append(request)
                return True

        async def no_sleep(_delay=0):
            return None

        entity = SimpleNamespace(first_name="Ivan", last_name="", contact=False, bot=False, username="target")
        client = FakeTelethon()
        result = await prime_peer(
            client,
            entity,
            add_contact_flag=True,
            ttl_mode="toggle",
            ttl_period=86400,
            sleeper=no_sleep,
        )
        assert result["ttl_mode"] == "toggle"
        assert result["contact"] in {"added", "skipped"}
        assert any(isinstance(item, AddContactRequest) for item in client.calls)
        periods = [item.period for item in client.calls if isinstance(item, SetHistoryTTLRequest)]
        assert periods == [86400, 0]
        assert not any("Send" in type(item).__name__ or "send" in type(item).__name__.lower() for item in client.calls)

    async def test_module_screen_save_and_run_guard(
        self,
        client: AsyncClient,
        client_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from types import SimpleNamespace

        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class
        from app.services.custom.scheduler_manager import CustomAutomationScheduler

        headers = {"Authorization": f"Bearer {client_token}"}
        empty = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/masspriming",
            headers=headers,
        )
        assert empty.status_code == 200
        body = empty.json()
        assert body["enabled"] is False
        assert body["settings"]["add_contact"] is True
        assert body["settings"]["ttl_mode"] == "toggle"
        assert body["settings"]["max_per_hour"] == 8
        assert "Выберите хотя бы один аккаунт" in body["issues"]
        assert "Добавьте хотя бы один @username" in body["issues"]

        blocked = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/masspriming/run",
            headers=headers,
            json=body["settings"],
        )
        assert blocked.status_code == 400

        jobs = CustomAutomationScheduler._enabled_jobs(
            SimpleNamespace(
                is_chat_monitoring_enabled=False,
                is_neurocommenting_enabled=False,
                is_digital_footprint_enabled=False,
                is_dmp_one_enabled=False,
                is_amocrm_enabled=False,
                is_shilling_enabled=False,
                test_channel_username="",
                telegram_bot_token_enc="",
                module_settings={"masspriming": {"enabled": True}},
            )
        )
        assert "account_sessions" in jobs
        assert "masspriming" not in jobs
        from app.services.custom.account_session_orchestrator import _enabled_streams

        names = {
            name
            for name, _fn in _enabled_streams(
                SimpleNamespace(
                    is_neurocommenting_enabled=False,
                    is_digital_footprint_enabled=False,
                    is_shilling_enabled=False,
                    account_warmup_enabled=False,
                    module_settings={"masspriming": {"enabled": True}},
                )
            )
        }
        assert "masspriming" in names

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000771",
            username="prime_acc",
            display_name="Prime Acc",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/prime_acc.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
                roles=default_roles_for_class(AccountClass.TRUSTED.value),
            )
        )
        await test_session.commit()
        await test_session.refresh(account)

        saved = await client.put(
            f"/api/custom/automations/{custom_automation.id}/modules/masspriming",
            headers=headers,
            json={
                "enabled": True,
                "account_ids": [account.id],
                "targets": ["@demo_user", "https://t.me/prime_target", "+79990000000"],
                "add_contact": True,
                "ttl_mode": "toggle",
                "skip_seen": True,
                "skip_hours": 48,
                "max_per_account": 12,
            },
        )
        assert saved.status_code == 200, saved.text
        payload = saved.json()
        assert payload["enabled"] is True
        assert payload["settings"]["account_ids"] == [account.id]
        assert payload["settings"]["targets"] == ["@demo_user", "@prime_target"]
        assert payload["issues"] == []

        started = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/masspriming/run",
            headers=headers,
            json=payload["settings"] | {"enabled": True},
        )
        assert started.status_code == 200
        assert started.json()["status"] == "started"
        assert started.json()["job_id"].startswith("job:")

        preset = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/masspriming/presets",
            headers=headers,
            json={"name": "Вечер"},
        )
        assert preset.status_code == 200
        assert any(item["name"] == "Вечер" for item in preset.json()["settings"]["presets"])


class TestParserModule:
    async def test_filters_and_message_window(self):
        from datetime import datetime, timedelta
        from types import SimpleNamespace

        from app.services.custom.parser_module_service import file_to_import_payload
        from app.services.custom.parser_service import (
            collect_authors_from_messages,
            describe_user,
            normalize_parser_targets,
            user_passes_filters,
        )
        from app.services.custom.scheduler_manager import CustomAutomationScheduler

        refs = normalize_parser_targets("@DemoGroup\nhttps://t.me/othergroup\n-1001234567890")
        assert "https://t.me/demogroup" in refs
        assert "https://t.me/othergroup" in refs
        assert any("1234567890" in item for item in refs)

        bot = describe_user(SimpleNamespace(id=1, bot=True, deleted=False, username="helper_bot", photo=None, premium=False, scam=False, fake=False, is_self=False, first_name="Bot"))
        person = describe_user(SimpleNamespace(id=2, bot=False, deleted=False, username="ivan", photo=object(), premium=True, scam=False, fake=False, is_self=False, first_name="Ivan"))
        assert user_passes_filters(bot, skip_bots=True) is False
        assert user_passes_filters(person, skip_bots=True, only_username=True, only_photo=True) is True
        assert user_passes_filters(person, only_premium=True) is True

        now = datetime.utcnow()
        messages = [
            SimpleNamespace(date=now, sender=SimpleNamespace(id=2, bot=False, deleted=False, username="ivan", photo=object(), premium=False, scam=False, fake=False, is_self=False, first_name="Ivan", last_name="")),
            SimpleNamespace(date=now - timedelta(days=10), sender=SimpleNamespace(id=3, bot=False, deleted=False, username="old", photo=None, premium=False, scam=False, fake=False, is_self=False, first_name="Old", last_name="")),
        ]
        collected = collect_authors_from_messages(messages, since=now - timedelta(hours=24), member_limit=1000)
        assert [item["telegram_user_id"] for item in collected] == [2]

        name, payload = file_to_import_payload("seo_chats.txt", b"@DemoGroup\nhttps://t.me/othergroup\n")
        assert name.endswith(".csv")
        assert b"invite_link" in payload

        jobs = CustomAutomationScheduler._enabled_jobs(
            SimpleNamespace(
                is_chat_monitoring_enabled=False,
                is_neurocommenting_enabled=False,
                is_digital_footprint_enabled=False,
                is_dmp_one_enabled=False,
                is_amocrm_enabled=False,
                is_shilling_enabled=False,
                test_channel_username="",
                telegram_bot_token_enc="",
                module_settings={"parser": {"enabled": True}},
            )
        )
        assert "parser" not in jobs

    async def test_module_screen_save_import_and_run_guard(
        self,
        client: AsyncClient,
        client_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class

        headers = {"Authorization": f"Bearer {client_token}"}
        empty = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/parser",
            headers=headers,
        )
        assert empty.status_code == 200
        body = empty.json()
        assert body["enabled"] is False
        assert body["settings"]["source"] == "messages"
        assert body["settings"]["skip_bots"] is True
        assert "Выберите хотя бы один аккаунт" in body["issues"]
        assert "Добавьте чаты" in "".join(body["issues"])

        blocked = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/parser/run",
            headers=headers,
            json=body["settings"],
        )
        assert blocked.status_code == 400

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000881",
            username="parser_acc",
            display_name="Parser Acc",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/parser_acc.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
                roles=default_roles_for_class(AccountClass.TRUSTED.value),
            )
        )
        await test_session.commit()
        await test_session.refresh(account)

        imported = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/parser/import",
            headers=headers,
            files={"archive": ("seo_chats.txt", b"@DemoGroupName\nhttps://t.me/othergroupname\n", "text/plain")},
        )
        assert imported.status_code == 200, imported.text
        imported_body = imported.json()
        assert imported_body["import_job"]["processed_rows"] >= 1
        assert imported_body["folders"]
        assert imported_body["settings"]["folder_ids"]

        saved = await client.put(
            f"/api/custom/automations/{custom_automation.id}/modules/parser",
            headers=headers,
            json={
                "enabled": True,
                "account_ids": [account.id],
                "folder_ids": imported_body["settings"]["folder_ids"],
                "chat_ids": imported_body["settings"]["chat_ids"],
                "targets": ["@DemoGroupName"],
                "source": "messages",
                "since_hours": 24,
                "member_limit": 500,
                "do_join": True,
            },
        )
        assert saved.status_code == 200, saved.text
        payload = saved.json()
        assert payload["enabled"] is True
        assert payload["settings"]["account_ids"] == [account.id]
        assert payload["issues"] == []

        empty_run = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/parser/run",
            headers=headers,
            json={},
        )
        assert empty_run.status_code == 200, empty_run.text
        kept = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/parser",
            headers=headers,
        )
        assert kept.status_code == 200
        assert kept.json()["enabled"] is True
        assert kept.json()["settings"]["account_ids"] == [account.id]
        assert kept.json()["settings"]["member_limit"] == 500

        started = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/parser/run",
            headers=headers,
            json=payload["settings"] | {"enabled": True},
        )
        assert started.status_code == 200
        assert started.json()["status"] == "started"
        assert started.json()["job_id"].startswith("job:")


class TestDmBroadcastsAndAddlist:
    def test_even_redistribute_keeps_old_and_fills_new_worker(self):
        from app.services.custom.chat_addlist_service import even_redistribute, parse_addlist_slug

        assert parse_addlist_slug("https://t.me/addlist/AbCdef12345") == "AbCdef12345"
        chats = list(range(1, 11))
        first = even_redistribute([1, 2], chats)
        assert sorted(first[1] + first[2]) == chats
        assert abs(len(first[1]) - len(first[2])) <= 1
        grown = even_redistribute([1, 2, 3], chats, first)
        assert sorted(grown[1] + grown[2] + grown[3]) == chats
        extra = even_redistribute([1, 2, 3], chats + [11, 12], grown)
        assert 11 in extra[1] + extra[2] + extra[3]
        assert 12 in extra[1] + extra[2] + extra[3]
        capped = even_redistribute([1], list(range(250)))
        assert len(capped[1]) == 200

    def test_work_mode_idle_windows(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from app.services.custom.work_mode import daily_idle_windows, normalize_work_mode

        mode = normalize_work_mode({"hour_start": 8, "hour_end": 20, "weekdays": [0, 1, 2, 3, 4]})
        now = datetime(2026, 10, 6, 12, 0, tzinfo=ZoneInfo("Europe/Moscow"))
        windows = daily_idle_windows(7, now=now, mode=mode)
        assert len(windows) == 6
        long_ones = [hi - lo for lo, hi in windows if hi - lo >= 0.5]
        assert long_ones

    async def test_dm_broadcast_module_screen(
        self,
        client: AsyncClient,
        client_token: str,
        test_session: AsyncSession,
        custom_automation: CustomAutomation,
    ):
        from app.alembic.models import AccountClass, PoolAccount, SocialAccount
        from app.services.account_pool_service import get_or_create_default_pool
        from app.services.custom.account_roles import default_roles_for_class

        headers = {"Authorization": f"Bearer {client_token}"}
        empty = await client.get(
            f"/api/custom/automations/{custom_automation.id}/modules/dm-broadcasts",
            headers=headers,
        )
        assert empty.status_code == 200
        body = empty.json()
        assert body["enabled"] is False
        assert "Выберите хотя бы один аккаунт" in body["issues"]
        assert "Добавьте хотя бы одного получателя" in body["issues"]

        blocked = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/dm-broadcasts/run",
            headers=headers,
            json=body["settings"],
        )
        assert blocked.status_code == 400

        pool = await get_or_create_default_pool(test_session, custom_automation.id)
        account = SocialAccount(
            provider="telegram",
            phone_number="+79990000888",
            username="dm_acc",
            display_name="DM Acc",
            account_class=AccountClass.TRUSTED.value,
            encrypted_session="mock",
            session_file_path="sessions/dm_acc.session",
            is_active=True,
            is_banned=False,
        )
        test_session.add(account)
        await test_session.flush()
        test_session.add(
            PoolAccount(
                account_pool_id=pool.id,
                social_account_id=account.id,
                assigned_class=AccountClass.TRUSTED.value,
                custom_automation_id=custom_automation.id,
                roles=default_roles_for_class(AccountClass.TRUSTED.value),
            )
        )
        await test_session.commit()

        saved = await client.put(
            f"/api/custom/automations/{custom_automation.id}/modules/dm-broadcasts",
            headers=headers,
            json={
                "enabled": True,
                "account_ids": [account.id],
                "recipients": ["@demo_user"],
                "messages": [{"text": "привет {username}"}],
            },
        )
        assert saved.status_code == 200, saved.text
        payload = saved.json()
        assert payload["enabled"] is True
        assert payload["settings"]["account_ids"] == [account.id]
        assert payload["settings"]["recipients"] == ["@demo_user"]
        assert payload["issues"] == []

        added = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/dm-broadcasts/recipients",
            headers=headers,
            json={"recipients": "@second_user\nhttps://t.me/third_user"},
        )
        assert added.status_code == 200
        assert "@second_user" in added.json()["settings"]["recipients"]

        started = await client.post(
            f"/api/custom/automations/{custom_automation.id}/modules/dm-broadcasts/run",
            headers=headers,
            json=payload["settings"] | {"enabled": True},
        )
        assert started.status_code == 200
        assert started.json()["status"] == "started"

