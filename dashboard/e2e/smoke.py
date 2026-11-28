"""Dashboard smoke test: the owner's main paths on a phone, against a sandbox filled by seed.py (see README).

    python dashboard/e2e/smoke.py http://localhost:3000 [screenshot_dir]

It creates a task and takes a scout's proposal into work, so run seed.py again before the next pass.
"""

import re
import sys
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

BASE = sys.argv[1].rstrip("/")
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
errors: list[str] = []


def watch(page: Page) -> Page:
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    return page


def shot(page: Page, name: str) -> None:
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        page.wait_for_timeout(400)
        page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def open_task(page: Page, title: str) -> None:
    page.goto(BASE + "/")
    page.get_by_role("link", name=re.compile(re.escape(title))).click()
    expect(page.get_by_role("heading", name=title)).to_be_visible()


def home(page: Page, scheme: str) -> None:
    page.goto(BASE + "/")
    for section in ("Ждут вас", "В работе", "Готово"):
        expect(page.get_by_role("heading", name=re.compile(f"^{section}"))).to_be_visible()
    expect(page.get_by_text("Агенты: 1 из 2 заняты")).to_be_visible()
    expect(page.get_by_text("Агент предлагает")).to_be_visible()  # a chat's proposal waits with the tasks
    shot(page, f"{scheme}-home")


def decide_and_create(page: Page) -> None:
    """A proposal is decided in the list; a new task shows up in «В работе»."""
    page.goto(BASE + "/")
    proposal = page.locator("div[id^=task-]", has_text="Убрать выбор языка интерфейса")
    proposal.get_by_role("button", name="В работу").click()
    expect(proposal.get_by_text("В очереди")).to_be_visible()

    title = "E2E: кнопка экспорта в CSV"
    page.get_by_role("button", name="Новая задача").click()
    sheet = page.get_by_role("dialog", name="Новая задача")
    sheet.locator("textarea").fill(f"{title}\nНа странице списков, рядом с поиском")
    sheet.get_by_role("button", name="Words Learner").click()
    shot(page, "light-new-task")
    sheet.get_by_role("button", name="В работу").click()
    expect(sheet).to_be_hidden()
    page.get_by_role("link", name=re.compile(re.escape(title))).click()
    expect(page.get_by_text("На странице списков, рядом с поиском")).to_be_visible()
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="Отменить").click()
    expect(page.get_by_text("Отменена").first).to_be_visible()
    page.get_by_role("button", name="Вернуть в очередь").click()
    expect(page.get_by_text("В очереди").first).to_be_visible()


def tasks(page: Page, scheme: str) -> None:
    open_task(page, "Повторение слов по интервалам")
    expect(page.get_by_text("PM проверил и принял")).to_be_visible()
    expect(page.get_by_text("Как проверить на stage")).to_be_visible()
    expect(page.get_by_role("button", name="Доработать")).to_be_visible()
    page.get_by_role("button", name="Проверено").click()  # the verdict, and taking it back in the same place
    page.get_by_role("button", name="Снять отметку").click()
    expect(page.get_by_role("button", name="Проверено")).to_be_visible()
    page.get_by_role("button", name="Ещё").click()
    expect(page.get_by_role("menuitem", name=re.compile("PR #52"))).to_be_visible()
    page.keyboard.press("Escape")
    shot(page, f"{scheme}-task-stage")

    open_task(page, "Импорт списка из Google Sheets")
    expect(page.get_by_text("Что пошло не так")).to_be_visible()
    expect(page.get_by_role("button", name="Повторить")).to_be_visible()
    shot(page, f"{scheme}-task-failed")

    open_task(page, "Озвучка слова по тапу на карточку")
    expect(page.get_by_text("Run frontend unit tests")).to_be_visible()
    shot(page, f"{scheme}-task-working")


def projects(page: Page, scheme: str) -> None:
    page.goto(BASE + "/")
    page.get_by_role("link", name="Проекты").click()
    expect(page.get_by_role("heading", name="Проекты")).to_be_visible()
    page.get_by_role("main").get_by_role("link", name=re.compile("Words Learner")).click()
    expect(page.get_by_role("button", name="Выкатить в прод")).to_be_visible()
    expect(page.get_by_text("Попадут в релиз")).to_be_visible()
    expect(page.get_by_role("radio", name="Предлагает")).to_be_checked()
    expect(page.get_by_role("button", name="Пауза")).to_be_visible()
    shot(page, f"{scheme}-project")
    page.get_by_role("main").get_by_role("link", name="Настройки").click()
    expect(page.get_by_role("heading", name="Настройки проекта")).to_be_visible()
    expect(page.get_by_text("Идея продукта")).to_be_visible()
    shot(page, f"{scheme}-project-settings")


def chats_and_settings(page: Page, scheme: str) -> None:
    page.goto(BASE + "/chats")
    expect(page.get_by_text("ждёт решения")).to_be_visible()
    shot(page, f"{scheme}-chats")
    page.get_by_role("banner").get_by_role("link", name="Настройки").click()
    expect(page.get_by_text("Токен бота", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("Поставить на паузу|Возобновить"))).to_be_visible()
    shot(page, f"{scheme}-settings")


with sync_playwright() as p:
    browser = p.chromium.launch()
    for scheme in ("light", "dark"):
        page = watch(browser.new_context(**PHONE, color_scheme=scheme, locale="ru-RU").new_page())
        home(page, scheme)
        tasks(page, scheme)
        projects(page, scheme)
        chats_and_settings(page, scheme)
        if scheme == "light":
            decide_and_create(page)
        page.context.close()

    # Desktop: the three lists side by side
    page = watch(browser.new_context(viewport={"width": 1440, "height": 900}, locale="ru-RU").new_page())
    home(page, "desktop")
    browser.close()

if errors:
    print("\n".join(dict.fromkeys(errors)))
    sys.exit(1)
print("e2e ok")
