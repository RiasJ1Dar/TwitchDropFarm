"""Справжній Tk і кнопки майстра, ізольовані налаштування й підміна лише Bot API."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from unittest.mock import patch

from core.i18n import t
from gui.telegram_setup import TelegramSetup
from gui.theme import contrast_ratio


async def wizard_checks(gui, check):
    calls = []
    settings = gui._twitch.settings
    before = deepcopy(settings.telegram)
    settings.telegram = {
        **settings.telegram,
        "enabled": False,
        "bot_token": "123:TEST",
        "chat_ids": [42],
    }

    async def token(value):
        calls.append(("getMe", value))
        return ("test_bot", "") if value != "bad" else ("", "invalid")

    async def known(value, ids):
        calls.append(("getChat", tuple(ids)))
        return [(42, "existing")], ""

    async def find(value):
        calls.append(("getUpdates", value))
        return [(42, "first"), (43, "second")], ""

    async def greeting(value, chat):
        calls.append(("sendMessage", chat))
        return ""

    async def settle(window):
        for _ in range(100):
            gui.root.update()
            await asyncio.sleep(0.005)
            if not window._busy:
                return
        raise AssertionError("Майстер не завершив асинхронний крок")

    window = None
    try:
        with (
            patch("gui.telegram_setup.check_token", token),
            patch("gui.telegram_setup.known_chats", known),
            patch("gui.telegram_setup.find_chats", find),
            patch("gui.telegram_setup.send_greeting", greeting),
        ):
            window = TelegramSetup(gui.root, settings, gui.palette, gui.cards)
            await settle(window)
            check("майстер маскує токен", window.token_entry.cget("show") == "•")
            check(
                "збережений чат перевірено без getUpdates",
                ("getChat", (42,)) in calls and not any(c[0] == "getUpdates" for c in calls),
            )
            check("чат доступний у справжньому OptionMenu", window._chosen_chat_id() == 42)
            check("збереження до тесту недоступне", window.save_button.cget("state") == "disabled")
            check("неактивна кнопка має нейтральний фон",
                  window.save_button.cget("fg_color") == gui.cards["card"])
            check("напис неактивної кнопки має контраст не менше 4.5:1",
                  contrast_ratio(window.save_button.cget("fg_color"),
                                 window.save_button.cget("text_color_disabled")) >= 4.5)
            window._save()
            check(
                "прямий виклик збереження також потребує тесту",
                settings.telegram["enabled"] is False,
            )
            window.test_button.invoke()
            await settle(window)
            check("кнопка тесту використовує вибраний чат", ("sendMessage", 42) in calls)
            check("успішний тест дозволяє збереження", window.save_button.cget("state") == "normal")
            check("активна кнопка має акцентний фон і читабельний текст",
                  window.save_button.cget("fg_color") == gui.palette["accent"]
                  and contrast_ratio(window.save_button.cget("fg_color"),
                                     window.save_button.cget("text_color")) >= 4.5)
            window.token_var.set("456:NEW")
            check(
                "зміна токена скидає старий доказ і чат",
                window._tested is None
                and window._chosen_chat_id() is None
                and window.save_button.cget("state") == "disabled",
            )
            window.check_button.invoke()
            await settle(window)
            window.find_button.invoke()
            await settle(window)
            check("новий бот шукає чати через getUpdates", ("getUpdates", "456:NEW") in calls)
            window.test_button.invoke()
            await settle(window)
            window.chat_box.set(window._chat_label(43, "second"))
            window._chat_changed()
            check(
                "зміна чату скидає доказ надсилання", window.save_button.cget("state") == "disabled"
            )
            window.test_button.invoke()
            await settle(window)
            window.save_button.invoke()
            check("після збереження неактивна кнопка знову нейтральна",
                  window.save_button.cget("state") == "disabled"
                  and window.save_button.cget("fg_color") == gui.cards["card"])
            check(
                "збережено саме перевірений новий чат",
                settings.telegram["bot_token"] == "456:NEW"
                and settings.telegram["chat_ids"] == [43],
            )
            window.token_var.set("bad")
            window.check_button.invoke()
            await settle(window)
            check(
                "помилка токена не залишає старого чату",
                window._chosen_chat_id() is None and not window._token,
            )
            window.destroy()
            window = None

            entered = asyncio.Event()

            async def delayed(value):
                entered.set()
                await asyncio.Future()

            with patch("gui.telegram_setup.check_token", delayed):
                settings.telegram = {**settings.telegram, "bot_token": "123:WAIT"}
                window = TelegramSetup(gui.root, settings, gui.palette, gui.cards)
                await entered.wait()
                pending = list(window._tasks)
                window.destroy()
                await asyncio.gather(*pending, return_exceptions=True)
                check("закриття майстра скасовує запит", all(task.cancelled() for task in pending))
                window = None
    finally:
        if window is not None:
            window.destroy()
        settings.telegram = before


def schedule_panel_checks(gui, check):
    from core.events import CommandType

    panel = gui.settings_tab.schedule_panel
    before = deepcopy(gui._twitch.settings.farm_schedule)
    panel.enabled.set(True)
    panel.start.set("24:00")
    panel.apply()
    check("помилка часу видима біля полів", panel.message.cget("text") == t("schedule_time_error"))
    check("невалідна чернетка не змінює налаштувань", gui._twitch.settings.farm_schedule == before)
    panel.start.set("22:00")
    panel.end.set("06:00")
    for value in panel.days:
        value.set(False)
    panel.apply()
    check(
        "порожні дні мають окрему помилку", panel.message.cget("text") == t("schedule_days_error")
    )
    panel.days[6].set(True)
    panel.apply()
    check(
        "редактор зберіг нічний проміжок і день початку",
        gui._twitch.settings.farm_schedule
        == {"enabled": True, "days": [6], "start": "22:00", "end": "06:00"},
    )
    commands = gui._twitch.control.drain_pending()
    check(
        "зміна розкладу будить ядро окремою командою",
        any(command.type is CommandType.SCHEDULE_CHANGED for command in commands),
    )
    gui._twitch.settings.farm_schedule = before
