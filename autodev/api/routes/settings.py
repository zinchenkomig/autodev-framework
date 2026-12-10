"""Settings API routes."""

from __future__ import annotations

import json
import logging
import os
import secrets
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from autodev import claude_models
from autodev.api.database import get_session
from autodev.core.config import Effort
from autodev.core.models import Setting

logger = logging.getLogger(__name__)
router = APIRouter(tags=["settings"])


def _webhook_url() -> str:
    from autodev.core.config import get_settings

    explicit = os.environ.get("AUTODEV_WEBHOOK_URL")
    return explicit or f"{get_settings().public_url.rstrip('/')}/api/webhooks/telegram"


class TelegramSettings(BaseModel):
    bot_token: str = ""
    owner_chat_id: str = ""
    webhook_secret: str = ""
    webhook_url: str = ""


class TelegramTestRequest(BaseModel):
    bot_token: str | None = None
    owner_chat_id: str | None = None


class TelegramTestResult(BaseModel):
    success: bool
    message: str
    bot_username: str | None = None


async def get_setting(session: AsyncSession, key: str) -> str:
    result = await session.execute(select(Setting).where(Setting.key == key))
    setting = result.scalar_one_or_none()
    return setting.value if setting and setting.value else ""


async def set_setting(session: AsyncSession, key: str, value: str) -> None:
    result = await session.execute(select(Setting).where(Setting.key == key))
    setting = result.scalar_one_or_none()
    if setting:
        setting.value = value
    else:
        session.add(Setting(key=key, value=value))


class ClaudePick(BaseModel):
    model: str = Field(default="", max_length=100)  # "": the CLI's default
    effort: Effort | Literal[""] = ""


@router.get("/claude-models")
async def get_claude_models(session: Annotated[AsyncSession, Depends(get_session)]) -> dict[str, ClaudePick]:
    """Each agent role's model and effort (see autodev/claude_models.py), the defaults filled in."""
    return {k: ClaudePick(**v) for k, v in (await claude_models.load(session)).items()}


@router.put("/claude-models")
async def update_claude_models(
    picks: dict[str, ClaudePick], session: Annotated[AsyncSession, Depends(get_session)]
) -> dict[str, ClaudePick]:
    unknown = set(picks) - set(claude_models.DEFAULTS)
    if unknown:
        raise HTTPException(422, f"Unknown roles: {', '.join(sorted(unknown))}")
    current = await claude_models.load(session)
    current.update({k: v.model_dump() for k, v in picks.items()})
    await set_setting(session, claude_models.SETTING, json.dumps(current))
    return {k: ClaudePick(**v) for k, v in claude_models.merged(current).items()}


@router.get("/telegram")
async def get_telegram_settings(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TelegramSettings:
    token = await get_setting(session, "telegram_bot_token")
    chat_id = await get_setting(session, "telegram_owner_chat_id")
    secret = await get_setting(session, "telegram_webhook_secret")
    webhook_url = _webhook_url()

    return TelegramSettings(
        bot_token="*" * 10 if token else "",
        owner_chat_id=chat_id,
        webhook_secret="*" * 10 if secret else "",  # never sent to the browser
        webhook_url=webhook_url,
    )


@router.put("/telegram")
async def update_telegram_settings(
    settings: TelegramSettings,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    if settings.bot_token and not settings.bot_token.startswith("*"):
        await set_setting(session, "telegram_bot_token", settings.bot_token)

    await set_setting(session, "telegram_owner_chat_id", settings.owner_chat_id.strip())
    if settings.webhook_secret and not settings.webhook_secret.startswith("*"):
        await set_setting(session, "telegram_webhook_secret", settings.webhook_secret)

    return {"status": "updated"}


@router.post("/telegram/test")
async def test_telegram(
    request: TelegramTestRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TelegramTestResult:
    # Use provided token if given and not masked
    use_provided = request.bot_token and not request.bot_token.startswith("*")
    token = request.bot_token if use_provided else await get_setting(session, "telegram_bot_token")
    chat_id = request.owner_chat_id or await get_setting(session, "telegram_owner_chat_id")

    if not token:
        return TelegramTestResult(success=False, message="Введите Bot Token")

    if not chat_id:
        return TelegramTestResult(success=False, message="Введите Owner Chat ID")

    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"https://api.telegram.org/bot{token}/getMe")
            if resp.status_code != 200:
                return TelegramTestResult(success=False, message="Неверный токен")

            bot_info = resp.json()
            if not bot_info.get("ok"):
                return TelegramTestResult(success=False, message=bot_info.get("description", "Ошибка"))

            bot_username = bot_info.get("result", {}).get("username", "")

            resp = await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": "✅ AutoDev — тест успешен!"},
            )

            if resp.status_code != 200:
                error = resp.json().get("description", "Unknown error")
                return TelegramTestResult(
                    success=False,
                    message=f"Не удалось отправить: {error}",
                    bot_username=bot_username,
                )

            return TelegramTestResult(success=True, message="Тестовое сообщение отправлено", bot_username=bot_username)

    except Exception as e:
        return TelegramTestResult(success=False, message=str(e))


@router.post("/telegram/webhook")
async def setup_telegram_webhook(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    token = await get_setting(session, "telegram_bot_token")
    secret = await get_setting(session, "telegram_webhook_secret")
    webhook_url = _webhook_url()

    if not token:
        raise HTTPException(400, "Сначала сохраните токен")
    if not secret:
        # The webhook path is public; the secret token is what authenticates Telegram.
        secret = secrets.token_urlsafe(32)
        await set_setting(session, "telegram_webhook_secret", secret)

    try:
        async with httpx.AsyncClient() as client:
            payload = {"url": webhook_url, "secret_token": secret}

            resp = await client.post(f"https://api.telegram.org/bot{token}/setWebhook", json=payload)
            result = resp.json()
            if not result.get("ok"):
                raise HTTPException(400, result.get("description", "Failed"))

            return {"status": "ok", "webhook_url": webhook_url}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, str(e))


@router.delete("/telegram/webhook")
async def remove_telegram_webhook(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    token = await get_setting(session, "telegram_bot_token")
    if not token:
        raise HTTPException(400, "Bot token not set")

    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(f"https://api.telegram.org/bot{token}/deleteWebhook")
            result = resp.json()
            return {"status": "ok" if result.get("ok") else "error"}
    except Exception as e:
        raise HTTPException(500, str(e))


@router.post("/telegram/detect-chat")
async def detect_chat(
    request: TelegramTestRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    """Find the chat of whoever last messaged the bot (works before the webhook is set)."""
    use_provided = request.bot_token and not request.bot_token.startswith("*")
    token = request.bot_token if use_provided else await get_setting(session, "telegram_bot_token")
    if not token:
        raise HTTPException(400, "Введите Bot Token")
    async with httpx.AsyncClient(timeout=15) as client:
        data = (await client.get(f"https://api.telegram.org/bot{token}/getUpdates")).json()
    if not data.get("ok"):
        raise HTTPException(400, data.get("description", "Telegram error"))
    chats = [
        (u.get("message") or {}).get("chat") for u in data.get("result", []) if (u.get("message") or {}).get("chat")
    ]
    if not chats:
        raise HTTPException(404, "Напишите боту /start и повторите (если вебхук уже стоит — сначала снимите его)")
    chat = chats[-1]
    return {"chat_id": str(chat["id"]), "name": chat.get("username") or chat.get("first_name") or ""}
