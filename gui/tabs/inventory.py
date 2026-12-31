"""Вкладка «Інвентар»: список та сітка карток кампаній і дропів."""
from __future__ import annotations

import logging
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime, timezone
from tkinter import ttk
from typing import TYPE_CHECKING, Any

import customtkinter as ctk

from core.events import CampaignSnapshot, DropSnapshot, InventoryUpdated
from core.i18n import t
from gui.choice import Choice
from gui.scale import px, tk_face
from gui.widgets import PAD, span

if TYPE_CHECKING:
    from core.client import MinerClient as Twitch
    from gui.choice import Pages

logger = logging.getLogger("TwitchDrops")

# Скільки карток малюємо щонайбільше. На кількох сотнях перемальовування
# помітне оком; решту видно у списку, і про це сказано під сіткою.
TILE_LIMIT = 60
# Найменша ширина картки: вужче назви нагород не влазять.
CARD_WIDTH = 300
CARD_GAP = 12
CARD_RADIUS = 12
# Скільки нагород показує одна картка.
CARD_DROPS = 5

# Групи фільтра в порядку показу. У тому ж порядку сортується «Усі»: спершу
# те, що фармиться, наприкінці — те, що вже нічого не змінить.
GROUPS = ("farm", "soon", "done", "unlinked", "past")


def group_of(campaign: CampaignSnapshot) -> str:
    """До якої групи належить кампанія. Рівно одна, щоб числа сходились."""
    if campaign.expired:
        return "past"
    if campaign.total_drops and campaign.claimed_drops >= campaign.total_drops:
        return "done"
    if not campaign.linked:
        return "unlinked"
    return "soon" if campaign.upcoming else "farm"


def visible_drops(drops: tuple[DropSnapshot, ...],
                  limit: int = CARD_DROPS) -> tuple[DropSnapshot, ...]:
    """Які нагороди показати в картці: забрані поступаються незабраним."""
    if len(drops) <= limit:
        return drops
    first = next((i for i, drop in enumerate(drops) if not drop.claimed), 0)
    start = min(first, len(drops) - limit)
    return drops[start:start + limit]


def fit(text: str, width: float, measure: Any) -> str:
    """Обрізає текст із «…» під ширину: `Canvas` сам цього не вміє."""
    if measure(text) <= width:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if measure(text[:middle].rstrip() + "…") <= width:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip() + "…"


def rounded_points(
    x1: float, y1: float, x2: float, y2: float, radius: float
) -> list[float]:
    """Координати заокругленого прямокутника для `create_polygon(smooth=True)`.

    Заокруглень `Canvas` не вміє: `create_rectangle` дає гострі кути, а
    CustomTkinter, який малює їх сам, коштує на плитках усемеро дорожче
    (заміряно: 120 карток — 1400 мс проти 179 мс). Тому малюємо самі.

    Точки на прямих ділянках здубльовані навмисно. Tk згладжує полігон
    квадратичними Безьє, де кожна точка тягне криву до себе; без дубля пряма
    сторона вигиналась би всередину, і замість картки виходила б подушка.
    Кути ж, навпаки, задані однією точкою — саме вона й округлює ріг.

    Чиста функція, щоб перевірятись без вікна: рахунок тут легко зіпсувати
    непомітно, а на око крива різниця в пару пікселів не видна.
    """
    # Радіус більший за половину сторони дав би кути, що налазять один на
    # одного, — обмежуємо, а не покладаємось на те, що плитка завжди велика.
    radius = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    return [
        x1 + radius, y1, x1 + radius, y1, x2 - radius, y1, x2 - radius, y1,
        x2, y1,
        x2, y1 + radius, x2, y1 + radius, x2, y2 - radius, x2, y2 - radius,
        x2, y2,
        x2 - radius, y2, x2 - radius, y2, x1 + radius, y2, x1 + radius, y2,
        x1, y2,
        x1, y2 - radius, x1, y2 - radius, x1, y1 + radius, x1, y1 + radius,
        x1, y1,
    ]


class InventoryTabMixin:
    """Міксин побудови та керування вкладкою «Інвентар»."""

    root: tk.Tk
    palette: dict[str, str]
    cards: dict[str, str]
    view_var: tk.StringVar
    inv_filter: tk.StringVar
    inv_groups: Choice
    tiles_note: ctk.CTkLabel
    inv_body: ctk.CTkFrame
    inv_list: ctk.CTkFrame
    inv_tree: ttk.Treeview
    inv_tiles: ctk.CTkFrame
    tiles_canvas: tk.Canvas
    tiles_holder: tk.Frame
    _tiles_width: int
    _tiles_job: str | None
    _images: dict[tuple[str, int], Any]
    _last_inventory: InventoryUpdated | None
    _twitch: Twitch
    _button: Any

    if TYPE_CHECKING:
        def _paint(self, widget: Any, **options: str) -> Any: ...
        def _colour(self, key: str) -> str: ...
        def _hint(self, parent: tk.Misc, text: str, *, colour: str = "muted",
                  wrap: int = 320) -> ctk.CTkLabel: ...
        def _scrollbar(self, parent: tk.Misc, command: Any, *,
                       ground: str = "card") -> ctk.CTkScrollbar: ...
        def _table(self, parent: tk.Misc, columns: tuple[str, ...], *,
                   tree: bool = False) -> ttk.Treeview: ...
        def _render_side(self) -> None: ...
        def _export_tables(self) -> None: ...
        @property
        def _image_size(self) -> int: ...

    # ------------------------------------------------------------ побудова

    def _build_inventory_tab(self, tabs: Pages) -> None:
        page = tabs.add(t("tab_inventory"))
        bar = ctk.CTkFrame(page, fg_color="transparent")
        bar.pack(fill="x", pady=(0, 12))
        self._button(bar, t("export"), self._export_tables).pack(side="right")
        self.view_var = tk.StringVar(value=self._inventory_view)
        Choice(self, bar, (("list", t("view_list")), ("tiles", t("view_tiles"))),  # type: ignore[arg-type]
               self.view_var, self._view_changed).pack(side="right", padx=PAD)
        self.inv_filter = tk.StringVar(value="all")
        self.inv_groups = Choice(
            self, bar,  # type: ignore[arg-type]
            [(name, t(f"inv_group_{name}")) for name in ("all", *GROUPS)],
            self.inv_filter, self._filter_changed)
        self.inv_groups.show(["all"])
        self.inv_groups.pack(side="left")

        self.tiles_note = self._hint(page, "", wrap=0)
        self.inv_body = ctk.CTkFrame(page, fg_color="transparent")
        self.inv_body.pack(fill="both", expand=True)
        self._build_inventory_list(self.inv_body)
        self._build_inventory_tiles(self.inv_body)
        self._show_inventory_view()

    def _build_inventory_list(self, parent: tk.Misc) -> None:
        self.inv_list = ctk.CTkFrame(parent, fg_color="transparent")
        self.inv_tree = self._table(self.inv_list, ("progress", "state"), tree=True)
        for column, title, width in (
            ("#0", t("col_campaign"), 520),
            ("progress", t("col_progress"), 130),
            ("state", t("col_status"), 160),
        ):
            self.inv_tree.heading(column, text=title, anchor="w")
            self.inv_tree.column(column, width=px(width), anchor="w")

    def _build_inventory_tiles(self, parent: tk.Misc) -> None:
        """Сітка карток. Tk не має готового такого віджета, тож збираємо з
        полотна й фрейма всередині: інакше вміст не прокручується.

        Картка — одне полотно, а не десяток міток: див. `rounded_points`.
        """
        self.inv_tiles = ctk.CTkFrame(parent, fg_color="transparent")
        canvas = self._paint(
            tk.Canvas(self.inv_tiles, highlightthickness=0, borderwidth=0),
            background="page")
        scroll = self._scrollbar(self.inv_tiles, canvas.yview, ground="page")
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y", padx=(4, 0))
        canvas.pack(side="left", fill="both", expand=True)

        holder = self._paint(tk.Frame(canvas), background="page")
        window = canvas.create_window((0, 0), window=holder, anchor="nw")
        holder.bind(
            "<Configure>",
            lambda _e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind("<Configure>", lambda e: self._tiles_resized(window, e.width))
        self._tiles_width = 0
        self._tiles_job = None
        canvas.bind("<MouseWheel>", self._tiles_scroll)
        holder.bind("<MouseWheel>", self._tiles_scroll)
        self.tiles_canvas = canvas
        self.tiles_holder = holder

    # ------------------------------------------------------------ вигляд і фільтр

    def _tiles_resized(self, window: int, width: int) -> None:
        """Картки тягнуться на всю ширину, тож нова ширина — нова сітка.

        Поки край вікна тягнуть мишею, подій десятки за секунду; малюємо
        один раз, коли рух спинився.
        """
        self.tiles_canvas.itemconfigure(window, width=width)
        if width == self._tiles_width:
            return
        if self._tiles_job is not None:
            self.root.after_cancel(self._tiles_job)
        self._tiles_job = self.root.after(120, self._redraw_tiles)

    def _redraw_tiles(self) -> None:
        self._tiles_job = None
        if self._last_inventory is not None and self._inventory_view == "tiles":
            self._render_tiles(self._last_inventory)

    @staticmethod
    def _columns_for(width: int) -> int:
        """Скільки карток влізе в рядок.

        Ширина приходить від Tk, а він для ще не показаного віджета віддає
        одиницю — не нуль. Саме через це сітка спершу малювалась одним
        стовпчиком.
        """
        if width <= 100:
            width = px(CARD_WIDTH * 3)
        return max(1, width // px(CARD_WIDTH))

    def _tiles_scroll(self, event: Any) -> None:
        # колесо крутить плитки лише тоді, коли вони на екрані
        if self.inv_tiles.winfo_ismapped():
            self.tiles_canvas.yview_scroll(-int(event.delta / 120), "units")

    @property
    def _inventory_view(self) -> str:
        view = self._twitch.settings.inventory_view
        return view if view in ("list", "tiles") else "list"

    def _view_changed(self) -> None:
        self._twitch.settings.inventory_view = self.view_var.get()
        self._twitch.settings.save()
        self._show_inventory_view()
        self._filter_changed()

    def _filter_changed(self) -> None:
        # перемальовуємо з того, що вже маємо: чекати на наступне читання
        # інвентаря заради зміни вигляду безглуздо
        if self._last_inventory is not None:
            self._show_campaigns(self._last_inventory)

    def _show_inventory_view(self) -> None:
        tiles = self._inventory_view == "tiles"
        self.inv_list.pack_forget()
        self.inv_tiles.pack_forget()
        (self.inv_tiles if tiles else self.inv_list).pack(fill="both", expand=True)

    def _chosen(self, event: InventoryUpdated) -> list[CampaignSnapshot]:
        """Кампанії обраної групи, у порядку груп."""
        wanted = self.inv_filter.get()
        found = [c for c in event.campaigns if wanted in ("all", group_of(c))]
        return sorted(found, key=lambda c: GROUPS.index(group_of(c)))

    def _count_groups(self, event: InventoryUpdated) -> None:
        """Числа на кнопках фільтра. Порожні групи не показуємо взагалі."""
        counts = dict.fromkeys(GROUPS, 0)
        for campaign in event.campaigns:
            counts[group_of(campaign)] += 1
        present = [name for name in GROUPS if counts[name]]
        if self.inv_filter.get() not in ("all", *present):
            self.inv_filter.set("all")
        self.inv_groups.rename("all", f"{t('inv_group_all')} · {len(event.campaigns)}")
        for name in present:
            self.inv_groups.rename(name, f"{t(f'inv_group_{name}')} · {counts[name]}")
        self.inv_groups.show(["all", *present])

    @staticmethod
    def _deadline(campaign: CampaignSnapshot) -> tuple[str, bool]:
        """Підпис строку й чи пора хвилюватись (менше доби)."""
        group = group_of(campaign)
        if group == "past":
            return t("inv_past"), False
        if group == "done":
            return t("inv_done"), False
        if campaign.upcoming:
            return t("inv_soon"), False
        left = int((campaign.ends_at - datetime.now(timezone.utc)).total_seconds() // 60)
        return span(left), left < 24 * 60 and group == "farm"

    # ------------------------------------------------------------ малювання

    def _render_inventory(self, event: InventoryUpdated) -> None:
        # Тут не об'єкти моделі, а знімки з події: у них власні імена полів,
        # і вони навмисно не змінюються разом із внутрішньою моделлю — інакше
        # кожне перейменування в ядрі ламало б інтерфейс.
        # Tk не тримає власних посилань на картинки: якщо їх не зберегти тут,
        # збирач сміття забере зображення, і рядки лишаться порожніми.
        # Замість повного скидання кешу зберігаємо раніше створені PhotoImage для
        # актуальних кампаній і чистимо лише застарілі URL, усуваючи повторний
        # ресайз сотень картинок під час кожного оновлення.
        active_urls = {c.image for c in event.campaigns if c.image}
        for c in event.campaigns:
            for d in c.drops:
                if d.image:
                    active_urls.add(d.image)
        for key in list(self._images):
            if key[0] not in active_urls:
                self._images.pop(key, None)
        self._last_inventory = event
        # права колонка живиться тим самим зрізом — оновлюємо її завжди,
        # незалежно від того, який вигляд обрано в «Інвентарі»
        self._render_side()
        self._count_groups(event)
        self._show_campaigns(event)

    def _show_campaigns(self, event: InventoryUpdated) -> None:
        if self._inventory_view == "tiles":
            self._render_tiles(event)
        else:
            self._note("")
            self._render_list(event)

    def _note(self, text: str) -> None:
        self.tiles_note.configure(text=text)
        if text:
            self.tiles_note.pack(anchor="w", pady=(0, 8), before=self.inv_body)
        else:
            self.tiles_note.pack_forget()

    def _render_list(self, event: InventoryUpdated) -> None:
        tree = self.inv_tree
        # Після перечитування розгорнуті кампанії лишаються розгорнутими.
        opened = {row for row in tree.get_children() if tree.item(row, "open")}
        tree.delete(*tree.get_children())
        tree.tag_configure("quiet", foreground=self.palette["muted"])
        tree.tag_configure("hot", foreground=self.palette["warn"])
        for campaign in self._chosen(event):
            state, hot = self._deadline(campaign)
            quiet = group_of(campaign) in ("done", "unlinked", "past")
            # Однаковий id двічі Treeview не приймає, а Twitch такого не
            # обіцяє — тоді рядок просто дістане власний.
            known = tree.exists(campaign.id)
            parent = tree.insert(
                "", "end", None if known else campaign.id,
                text=f"{campaign.game} — {campaign.name}",
                values=(f"{campaign.claimed_drops}/{campaign.total_drops}", state),
                open=campaign.id in opened,
                tags=("quiet",) if quiet else ("hot",) if hot else (),
                image=self._thumbnail(campaign.image),
            )
            for drop in campaign.drops:
                tree.insert(
                    parent, "end", text=drop.name,
                    values=(
                        t("inv_min", have=drop.current_minutes,
                          need=drop.required_minutes),
                        "✓ " + t("inv_claimed") if drop.claimed else "",
                    ),
                    tags=("quiet",) if drop.claimed else (),
                    image=self._thumbnail(drop.image),
                )

    def _render_tiles(self, event: InventoryUpdated) -> None:
        for child in self.tiles_holder.winfo_children():
            child.destroy()
        width = self.tiles_canvas.winfo_width()
        self._tiles_width = width
        columns = self._columns_for(width)
        if width <= 100:
            width = px(CARD_WIDTH * 3)
        gap = px(CARD_GAP)
        side = (width - gap * (columns - 1)) // columns
        # Шрифти однакові для всіх карток, тож міряємо їх одним набором.
        fonts = {
            "title": tkfont.Font(self.root, font=tk_face(15, strong=True)),
            "name": tkfont.Font(self.root, font=tk_face(13)),
            "mark": tkfont.Font(self.root, font=tk_face(13, strong=True)),
            "pill": tkfont.Font(self.root, font=tk_face(12, strong=True)),
        }
        found = self._chosen(event)
        shown = found[:TILE_LIMIT]
        drawn = [self._campaign_card(campaign, side, fonts) for campaign in shown]
        for start in range(0, len(drawn), columns):
            row = drawn[start:start + columns]
            # Рівні в межах рядка: сходинки різної висоти читаються як безлад.
            height = max(tall for _canvas, tall in row)
            for column, (canvas, _tall) in enumerate(row):
                self._card_ground(canvas, side, height)
                canvas.grid(row=start // columns, column=column,
                            padx=(gap if column else 0, 0), pady=(0, gap))
        if not found:
            self._note(t("tiles_empty"))
        elif len(found) > len(shown):
            self._note(t("tiles_more", shown=len(shown), total=len(found)))
        else:
            self._note("")
        self.tiles_canvas.yview_moveto(0)

    def _card_ground(self, canvas: tk.Canvas, width: int, height: int) -> None:
        """Підкладка — наприкінці, коли відома висота вмісту."""
        canvas.configure(height=height)
        # межа малюється по центру лінії, тож півпікселя з кожного боку
        # лишаємо, інакше вона зрізається краєм полотна
        ground = canvas.create_polygon(
            # Крива починається з середини відрізка, тож видно пів радіуса.
            rounded_points(1, 1, width - 2, height - 2, px(CARD_RADIUS * 2)),
            smooth=True, splinesteps=16, width=1,
            fill=self.cards["card"], outline=self.cards["line"])
        canvas.tag_lower(ground)

    def _campaign_card(self, campaign: CampaignSnapshot, width: int,
                       fonts: dict[str, tkfont.Font]) -> tuple[tk.Canvas, int]:
        """Кампанія однією карткою: гра, строк, нагороди зі смугами.

        ⚠️ Щоб підняти таке полотно над сусідами, потрібен
        `tk.Misc.lift(canvas)`, а не `canvas.lift()`: у `Canvas` це псевдонім
        `tag_raise`, і без аргументів він кидає TclError.
        """
        c, p = self.cards, self.palette
        pad = px(14)
        canvas = tk.Canvas(self.tiles_holder, width=width, height=1, background=c["page"],
                           highlightthickness=0, borderwidth=0)
        canvas.bind("<MouseWheel>", self._tiles_scroll)

        # ---- строк: мітка в куті
        text, hot = self._deadline(campaign)
        pill = fonts["pill"].measure(text) + px(20)
        top, tall = pad, px(24)
        canvas.create_line(
            width - pad - pill + tall / 2, top + tall / 2,
            width - pad - tall / 2, top + tall / 2, width=tall, capstyle="round",
            fill=self._colour("warn_soft") if hot else p["alt"])
        canvas.create_text(
            width - pad - pill / 2, top + tall / 2, text=text, font=fonts["pill"],
            fill=self._colour("warn_soft_text") if hot else p["muted"])

        # ---- гра й назва кампанії
        room = width - pad * 2 - pill - px(10)
        canvas.create_text(pad, pad, anchor="nw", font=fonts["title"], fill=p["fg"],
                           text=fit(campaign.game, room, fonts["title"].measure))
        y = pad + fonts["title"].metrics("linespace")
        canvas.create_text(pad, y, anchor="nw", font=fonts["name"], fill=p["muted"],
                           text=fit(campaign.name, room, fonts["name"].measure))
        y += fonts["name"].metrics("linespace") + px(12)

        # ---- нагороди
        drops = visible_drops(campaign.drops)
        for drop in drops:
            y = self._drop_row(canvas, drop, pad, y, width - pad, fonts)
        if len(drops) < len(campaign.drops):
            canvas.create_text(
                pad, y, anchor="nw", font=fonts["name"], fill=p["muted"],
                text=t("growing_more", n=len(campaign.drops) - len(drops)))
            y += fonts["name"].metrics("linespace") + px(8)
        return canvas, y + pad - px(8)

    def _drop_row(self, canvas: tk.Canvas, drop: DropSnapshot, left: int, y: int,
                  right: int, fonts: dict[str, tkfont.Font]) -> int:
        p = self.palette
        line = fonts["name"].metrics("linespace")
        thick = px(4)
        height = line + px(5) + thick
        picture = self._thumbnail(drop.image)
        if picture:
            canvas.create_image(left, y, anchor="nw", image=picture)
            left += picture.width() + px(10)
            # Текст зі смугою — по середині картинки, а не під її верхом.
            shift = max(0, (picture.height() - height) // 2)
        else:
            shift = 0
        inner = y + shift
        if drop.claimed:
            mark, font, colour = "✓ " + t("inv_claimed"), fonts["mark"], p["ok"]
        else:
            mark = t("inv_min", have=drop.current_minutes, need=drop.required_minutes)
            font, colour = fonts["name"], p["muted"]
        canvas.create_text(right, inner, anchor="ne", text=mark, font=font, fill=colour)
        canvas.create_text(
            left, inner, anchor="nw", font=fonts["name"],
            fill=p["muted"] if drop.claimed else p["fg"],
            text=fit(drop.name, right - left - font.measure(mark) - px(10),
                     fonts["name"].measure))
        middle = inner + line + px(5) + thick / 2
        ends: dict[str, Any] = {"width": thick, "capstyle": "round"}
        canvas.create_line(left + thick / 2, middle, right - thick / 2, middle,
                           fill=self.cards["line"], **ends)
        share = 1.0 if drop.claimed else min(
            1.0, drop.current_minutes / drop.required_minutes
            if drop.required_minutes else 0.0)
        if share > 0:
            canvas.create_line(
                left + thick / 2, middle,
                left + thick / 2 + (right - left - thick) * share, middle,
                fill=p["ok"] if drop.claimed else p["accent"], **ends)
        return y + max(height, picture.height() if picture else 0) + px(10)

    def _thumbnail(self, url: str, size: int | None = None) -> Any:
        """Мініатюра з кешу або порожньо, якщо картинки немає.

        Порожній рядок — саме те, що Treeview очікує замість зображення, тож
        вимкнені картинки не потребують окремої гілки при вставці рядка.
        """
        if not url or not self._twitch.settings.drop_images:
            return ""
        side = size or self._image_size
        key = (url, side)
        if key in self._images:
            return self._images[key]
        path = self._twitch.images.ready(url)
        if path is None:
            return ""
        try:
            from PIL import Image, ImageTk

            with Image.open(path) as picture:
                picture.thumbnail((side, side))
                photo = ImageTk.PhotoImage(picture.convert("RGBA"))
        except Exception as error:
            # Тут свідомо `debug`, а не `warning`: метод малює кожну плитку
            # інвентаря, і при зіпсованому кеші журнал засипало б сотнями
            # однакових рядків. Але й повного мовчання бути не має — з `-vvv`
            # видно і файл, і причину.
            logger.debug(
                f"Картинка {path.name} не відкрилась: "
                f"{type(error).__name__}: {error}"
            )
            return ""
        self._images[key] = photo
        return photo
