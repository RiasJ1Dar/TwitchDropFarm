"""Регресії: completion."""
from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import types
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.api import ApiError
from core.config import Stage
from core.history import History
from core.model import Campaign
from tests.core_cases.support import check, miner


def claim_checks() -> None:
    print("\n[2] Щойно забраний дроп — не «паралельний перегляд»")
    twitch = miner()
    channel = types.SimpleNamespace(id=1, name="канал", game="гра")
    taken = types.SimpleNamespace(
        name="дроп", taken=True,
        campaign=types.SimpleNamespace(game=types.SimpleNamespace(name="гра")),
        farmable=lambda _c: False,
        set_counted=lambda _m: None,
    )
    twitch._drops = {"d1": taken}

    async def fake_graphql(_payload):
        return {"data": {"currentUser": {"dropCurrentSession": {
            "dropID": "d1", "currentMinutesWatched": 30,
        }}}}

    twitch.graphql = fake_graphql

    записи: list[logging.LogRecord] = []

    class Catcher(logging.Handler):
        def emit(self, record):
            записи.append(record)

    logger = logging.getLogger("TwitchDrops")
    catcher = Catcher()
    previous = logger.level
    logger.addHandler(catcher)
    logger.setLevel(logging.DEBUG)
    try:
        result = asyncio.run(twitch._confirm_progress(channel))
    finally:
        logger.removeHandler(catcher)
        logger.setLevel(previous)  # інакше наступні групи почнуть шуміти в консоль

    warned = [r for r in записи if r.levelno >= logging.WARNING]
    check("підтвердження не вдалось", result is False)
    check("про паралельний перегляд не кричить", not warned,
          "; ".join(r.getMessage() for r in warned))


def completed_drop_checks() -> None:
    print("\n[2а] Автоматична видача без PubSub drop-claim")
    twitch = miner()
    body = {
        "id": "auto-campaign", "name": "Кампанія",
        "game": {"id": "1", "displayName": "Гра"},
        "self": {"isAccountConnected": True}, "status": "ACTIVE",
        "startAt": "2020-01-01T00:00:00Z", "endAt": "2099-01-01T00:00:00Z",
        "timeBasedDrops": [{
            "id": "auto-drop", "name": "Нагорода",
            "benefitEdges": [{"benefit": {
                "id": "benefit", "name": "Нагорода", "distributionType": "DIRECT_ENTITLEMENT",
            }}],
            "startAt": "2020-01-01T00:00:00Z", "endAt": "2099-01-01T00:00:00Z",
            "preconditionDrops": None, "requiredMinutesWatched": 15,
        }],
    }
    campaign = Campaign(twitch, body, {})
    drop = campaign.drops["auto-drop"]
    channel = types.SimpleNamespace(id=1, name="канал", game=campaign.game, live=True)
    twitch.campaigns = [campaign]
    twitch._drops = {drop.id: drop}
    twitch.wanted = [campaign.game]
    twitch.watching.put(channel)
    twitch._stage = Stage.PICK_CHANNEL
    from core.inventory import InventoryLoader

    detail_requests = []

    async def details_query(payload):
        ids = [item["variables"]["dropID"] for item in payload]
        detail_requests.extend(ids)
        return [{"data": {"user": {"dropCampaign": {"id": cid}}}} for cid in ids]

    twitch.inventory = InventoryLoader(details_query, lambda: "1", lambda _: None)
    wanted_details = [(campaign.id, body), ("other", {"id": "other"})]
    asyncio.run(twitch.inventory.load_details(wanted_details))
    detail_requests.clear()

    async def progress(_payload):
        return {"data": {"currentUser": {"dropCurrentSession": {
            "dropID": drop.id, "currentMinutesWatched": 15,
        }}}}

    drop.counted_minutes = 14
    check("14/15 не викликає перечитування",
          not twitch._refresh_completed_drops(channel, now=100.0))
    twitch.graphql = progress
    asyncio.run(twitch._confirm_progress(channel))
    check("періодичний запит підтвердив 15/15 без події", drop.counted_minutes == 15)
    check("PubSub claim ID не потрібний для перевірки видачі", drop.claim_id is None)
    check("завершення запускає перечитування інвентаря",
          twitch._refresh_completed_drops(channel, now=100.0))
    check("стан переходить до LOAD_INVENTORY", twitch._stage is Stage.LOAD_INVENTORY)
    check("старий канал більше не отримує HLS", not twitch.watching.filled)
    asyncio.run(twitch.inventory.load_details(wanted_details))
    check("self завершеної кампанії не береться зі старого кешу",
          campaign.id in detail_requests)
    check("кеш інших кампаній збережено", "other" not in detail_requests)

    # Видача ще не відобразилась у self: не перечитуємо інвентар кожні 20 с.
    twitch.watching.put(channel)
    twitch._stage = Stage.PICK_CHANNEL
    check("відкладений self має паузу між перевірками",
          not twitch._refresh_completed_drops(channel, now=159.0))
    check("через хвилину можна перевірити знову",
          twitch._refresh_completed_drops(channel, now=160.0))
    twitch.watching.put(channel)
    twitch._stage = Stage.PICK_CHANNEL
    twitch._paused = True
    check("пауза користувача не скасовується перевіркою",
          not twitch._refresh_completed_drops(channel, now=220.0))
    twitch._paused = False
    other = types.SimpleNamespace(id=2, name="інший канал", game=campaign.game, live=True)
    check("відповідь старого каналу не зупиняє новий перегляд",
          not twitch._refresh_completed_drops(other, now=220.0))
    twitch._stage = Stage.QUIT
    check("завершення програми не скасовується перевіркою",
          not twitch._refresh_completed_drops(channel, now=220.0))

    async def delivered():
        return True

    async def run_completion_loop():
        # Вище паузу поставлено вигаданим часом (до 220-ї секунди), а цикл бере
        # справжній monotonic — на щойно ввімкненій машині CI він ще менший.
        twitch.watch_session._completion_retry.clear()
        twitch._stage = Stage.PICK_CHANNEL
        twitch._stage_changed.clear()
        channel.report_watching = delivered
        task = asyncio.create_task(twitch._watch_loop())
        try:
            await asyncio.wait_for(twitch._stage_changed.wait(), timeout=1.0)
            return twitch._stage is Stage.LOAD_INVENTORY and not twitch.watching.filled
        except asyncio.TimeoutError:
            return False
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    from unittest.mock import patch

    from core import watch_session as session_module

    with patch.object(session_module, "PROGRESS_GRACE", timedelta(0)):
        check("робочий HLS-цикл сам виходить із завершеного дропа без PubSub",
              asyncio.run(run_completion_loop()))

    # Точна форма живого збою 24.10: self порожній, нагорода вже в gameEventDrops.
    fresh = Campaign(twitch, body, {"benefit": datetime.now(timezone.utc)})
    twitch.campaigns = [fresh]
    twitch._stage = Stage.PICK_CHANNEL
    twitch.watching.put(channel)
    check("інвентар розпізнає автоматично видану нагороду", fresh.everything_taken)
    check("забраний дроп не утворює цикл перечитувань",
          not twitch._refresh_completed_drops(channel, now=220.0))


def claim_retry_checks() -> None:
    """Відмова claim не є видачею, запізнілий PubSub не видає дроп удруге."""
    twitch = miner()
    claimed, changed, requests = [], [], []
    twitch.drop_claimed = lambda drop: claimed.append(drop.id)
    twitch.drop_changed = lambda drop: changed.append(drop.id)
    body = {
        "id": "retry-campaign", "name": "Retry", "status": "ACTIVE",
        "game": {"id": "1", "name": "Game"}, "self": {"isAccountConnected": True},
        "startAt": "2020-01-01T00:00:00Z", "endAt": "2099-01-01T00:00:00Z",
        "timeBasedDrops": [{
            "id": "retry-drop", "name": "Retry drop", "requiredMinutesWatched": 15,
            "startAt": "2020-01-01T00:00:00Z", "endAt": "2099-01-01T00:00:00Z",
            "preconditionDrops": None,
            "self": {"isClaimed": False, "currentMinutesWatched": 14},
            "benefitEdges": [{"benefit": {"id": "retry-benefit", "name": "Reward",
                                         "distributionType": "DIRECT_ENTITLEMENT"}}],
        }],
    }
    drop = Campaign(twitch, body, {}).drops["retry-drop"]
    statuses = iter((ApiError("temporary failure"), "NOT_ELIGIBLE", "ELIGIBLE_FOR_ALL",
                     "DROP_INSTANCE_ALREADY_CLAIMED"))

    async def graphql(payload):
        requests.append(payload)
        status = next(statuses)
        if isinstance(status, Exception):
            raise status
        return {"data": {"claimDropRewards": {"status": status}}}

    twitch.graphql = graphql

    async def run():
        check("без claim ID видача не вигадується", not await drop.take() and not drop.taken)
        check("без claim ID мутація не викликається", not requests)
        drop.note_claim_id("server-instance")
        check("тимчасовий збій claim залишає нагороду невиданою",
              not await drop.take() and not drop.taken and not claimed)
        check("відмова Twitch не є успішною видачею",
              not await drop.take() and not drop.taken and not claimed)
        check("повтор після відмови приймає підтверджену видачу",
              await drop.take() and drop.taken and drop.counted_minutes == 15)
        check("ранній claim ID завершує дроп і повідомляє один раз",
              claimed == [drop.id] and changed == [drop.id])
        before = len(requests)
        drop.note_claim_id("late-pubsub-instance")
        check("запізнілий PubSub після claim не дублює мутацію чи подію",
              await drop.take() and len(requests) == before and len(claimed) == 1)
        already = Campaign(twitch, body, {}).drops[drop.id]
        already.note_claim_id("already-claimed-instance")
        check("відповідь already-claimed узгоджує локальний стан",
              await already.take() and already.taken)
        auto_body = deepcopy(body)
        auto_body["timeBasedDrops"][0]["self"] = None
        awarded = Campaign(twitch, auto_body,
                           {"retry-benefit": datetime.now(timezone.utc)}).drops[drop.id]
        before_requests, before_events = len(requests), len(claimed)
        awarded.note_claim_id("late-auto-award-pubsub")
        check("PubSub після автовидачі не створює повторної видачі",
              await awarded.take() and len(requests) == before_requests
              and len(claimed) == before_events)

    asyncio.run(run())


def claim_told_once_checks() -> None:
    """Twitch підтвердив видачу, але інвентар знову віддає дроп незабраним."""
    body = {
        "id": "stuck-campaign", "name": "Stuck", "status": "ACTIVE",
        "game": {"id": "1", "name": "Game"}, "self": {"isAccountConnected": True},
        "startAt": "2020-01-01T00:00:00Z", "endAt": "2099-01-01T00:00:00Z",
        "timeBasedDrops": [{
            "id": "stuck-drop", "name": "Stuck drop", "requiredMinutesWatched": 30,
            "startAt": "2020-01-01T00:00:00Z", "endAt": "2099-01-01T00:00:00Z",
            "preconditionDrops": None,
            "self": {"isClaimed": False, "currentMinutesWatched": 30,
                     "dropInstanceID": "instance"},
            "benefitEdges": [{"benefit": {"id": "stuck-benefit", "name": "Reward",
                                         "distributionType": "DIRECT_ENTITLEMENT"}}],
        }],
    }

    with tempfile.TemporaryDirectory() as room:
        path = Path(room) / "history.jsonl"

        def launch(account):
            """Новий запуск програми з тією самою історією."""
            twitch = miner()
            twitch.identity.user_id = account
            twitch.history = History(path)
            twitch._rewards_told = twitch.history.rewards_told()
            twitch.history.attach(twitch.events)
            twitch.asked = 0

            async def graphql(_payload):
                twitch.asked += 1
                return {"data": {"claimDropRewards": {"status": "ELIGIBLE_FOR_ALL"}}}

            twitch.graphql = graphql
            return twitch

        def reload(twitch):
            drop = Campaign(twitch, deepcopy(body), {}).drops["stuck-drop"]
            return asyncio.run(drop.take())

        def told(kind):
            return len(History(path).entries(kind=kind))

        first = launch(1)
        check("перша видача сказана", reload(first) and told("drop") == 1)
        check("завершення кампанії сказане", told("campaign") == 1)
        check("повторне читання інвентаря мовчить",
              reload(first) and told("drop") == 1 and told("campaign") == 1)
        check("але видачу в Twitch просимо щоразу", first.asked == 2, str(first.asked))
        check("підтверджений дроп відомий", "stuck-drop" in first._confirmed_drops())
        check("після перезапуску теж мовчить",
              reload(launch(1)) and told("drop") == 1 and told("campaign") == 1)
        check("інший акаунт дізнається про свою нагороду",
              reload(launch(2)) and told("drop") == 2 and told("campaign") == 2)

        # 31.12, Marvel Rivals без прив'язки: Twitch відповідає «видано», але
        # предмета не передає, доки людина не прив'яже акаунт гри.
        path.unlink()
        body["self"]["isAccountConnected"] = False
        unlinked = launch(1)
        check("без прив'язки про «отримано» мовчимо",
              reload(unlinked) and told("drop") == 0 and told("campaign") == 0)
        check("і підтвердженим такий дроп не вважаємо", not unlinked._confirmed_drops())
        body["self"]["isAccountConnected"] = True
        check("прив'язали — кажемо", reload(unlinked) and told("drop") == 1)
        path.unlink()
        body["self"]["isAccountConnected"] = False
        benefit = body["timeBasedDrops"][0]["benefitEdges"][0]["benefit"]
        benefit["distributionType"] = "BADGE"
        check("значок Twitch прив'язки не потребує", reload(launch(1)) and told("drop") == 1)

        # Записи старих версій не мають id — вони не мають нічого заглушити.
        path.write_text(json.dumps({"at": "2026-12-31T14:11:07+00:00", "kind": "drop",
                                    "game": "Game", "drop": "Stuck drop"}) + "\n",
                        encoding="utf-8")
        check("запис без id не ламає пам'ять", History(path).rewards_told() == set())
