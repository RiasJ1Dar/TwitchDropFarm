"""Попередження про втрачену прив’язку не повторюються після перезапуску."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from core.campaigns import CampaignTracker
from core.events import AccountLinkLost
from core.miner import Miner
from tests.core_cases.support import check, miner_stub


def link_alerts_checks() -> None:
    with TemporaryDirectory() as folder:
        root = Path(folder)
        emitted = []
        events = SimpleNamespace(emit=emitted.append)
        campaign = SimpleNamespace(id="hunt", name="Hunt", game=SimpleNamespace(name="Game"),
            linked=False, over=False, only_cosmetics=False,
            all_drops=[SimpleNamespace(minutes=64)])
        account = [123]
        def tracker():
            return CampaignTracker(link_state_dir=root, account_id=lambda: account[0])
        first = tracker()
        first.check_links([campaign], events)
        check("Прив’язка: якої ніколи не було, не можна втратити", not emitted)
        campaign.linked = True
        first.check_links([campaign], events)
        campaign.linked = False
        first = tracker()
        first.check_links([campaign], events)
        check("Прив’язка: перша втрата дає попередження",
              len(emitted) == 1 and isinstance(emitted[0], AccountLinkLost))
        first.check_links([campaign], events)
        check("Прив’язка: повторне оновлення мовчить", len(emitted) == 1)
        second = tracker()
        second.check_links([campaign], events)
        check("Прив’язка: перезапуск не повторює 64 хв", len(emitted) == 1)
        second.check_links([], events)
        tracker().check_links([campaign], events)
        check("Прив’язка: неповний інвентар не скидає позначку", len(emitted) == 1)
        campaign.linked = True
        second.check_links([campaign], events)
        check("Прив’язка: відновлення не надсилає втрату", len(emitted) == 1)
        campaign.linked = False
        third = tracker()
        third.check_links([campaign], events)
        check("Прив’язка: нова втрата після відновлення знову повідомляється", len(emitted) == 2)
        third.check_links([campaign], events)
        check("Прив’язка: нова втрата теж лише один раз", len(emitted) == 2)
        account[0] = 456
        third.check_links([campaign], events)
        check("Прив’язка: чужа прив'язка за свою не рахується", len(emitted) == 2)
        campaign.linked = True
        third.check_links([campaign], events)
        campaign.linked = False
        third.check_links([campaign], events)
        check("Прив’язка: інший акаунт має власні попередження", len(emitted) == 3)
        account[0] = 123
        third.check_links([campaign], events)
        check("Прив’язка: повернення акаунта не повторює попередження", len(emitted) == 3)
        fake = miner_stub(campaigns=[campaign], tracker=tracker(), events=events)
        Miner._check_links(fake)
        check("Прив’язка: фасад Miner використовує постійний tracker", len(emitted) == 3)
        campaign.over = True
        third.check_links([campaign], events)
        check("Прив’язка: завершена кампанія прибирається зі стану",
              "hunt" not in third.link_told and len(emitted) == 3)
        campaign.over = False
        failing = tracker()
        with (
            patch.object(Path, "replace", side_effect=OSError("disk failure")),
            patch("core.campaigns.log.warning") as warning,
        ):
            failing.check_links([campaign], events)
            check("Прив’язка: збій диска не приховано", warning.called and failing._link_dirty)
        failing.check_links([campaign], events)
        check("Прив’язка: запис повторюється після відновлення диска", not failing._link_dirty)
        before = len(emitted)
        tracker().check_links([campaign], events)
        check("Прив’язка: після повторного запису рестарт мовчить", len(emitted) == before)
        marks = root / "link-alerts-123.json"
        marks.write_text('["hunt"]', encoding="utf-8")
        old = tracker()
        old.check_links([campaign], events)
        check("Прив’язка: файл старих версій читається",
              old.link_told == {"hunt"} and len(emitted) == before)
        marks.write_text('{"told": 5}', encoding="utf-8")
        with patch("core.campaigns.log.warning") as warning:
            tracker().check_links([campaign], events)
        check("Прив’язка: зіпсований файл не мовчить", warning.called)
