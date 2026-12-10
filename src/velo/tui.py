"""Interface terminal interactive (TUI) pour le réseau V’Lille."""

from __future__ import annotations

import argparse
import logging
import re
import shutil
import subprocess
import sys
import unicodedata
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import ClassVar

from rich.markup import escape
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, ContentSwitcher, DataTable, Input, Static
from textual.widgets.data_table import CellDoesNotExist

from velo.collect import PARIS, save_snapshot
from velo.config import LOG_LEVELS, Config, ConfigError, config_path, load_config
from velo.favorites_store import (
    FavoritesError,
    add_favorite,
    load_favorites,
    remove_favorite,
)
from velo.gbfs import (
    GBFSError,
    Station,
    fetch_station_information,
    fetch_station_status,
    load_stations,
)
from velo.history import Period, detect_periods, get_history_folder, read_history
from velo.journal import command_log
from velo.query import format_metric_value, run_query
from velo.realtime import state_label
from velo.station_status import (
    StationStatus,
    StationStatusFeed,
    summarize,
)

logger = logging.getLogger(__name__)

TAB_VIEWS: dict[str, str] = {
    "tab_stations": "view_stations",
    "tab_alerts": "view_alerts",
    "tab_history": "view_history",
}


def _normalize_text(value: str) -> str:
    """Retirer les accents tout en conservant les opérateurs regex."""
    decomposed = unicodedata.normalize("NFD", value)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def filter_stations(stations: tuple[Station, ...], query: str) -> list[Station]:
    """Filtrer et trier les stations par nom ou identifiant (regex tolérante)."""
    ordered = sorted(stations, key=lambda item: (item.name.casefold(), item.station_id))
    needle = _normalize_text(query.strip())
    if not needle:
        return ordered
    try:
        pattern = re.compile(needle, re.IGNORECASE)
    except re.error:
        lowered = needle.casefold()
        return [
            station
            for station in ordered
            if lowered in _normalize_text(station.name).casefold()
            or lowered in station.station_id.casefold()
        ]
    return [
        station
        for station in ordered
        if pattern.search(_normalize_text(station.name))
        or pattern.search(station.station_id)
    ]


def _format_duration(delta: timedelta) -> str:
    """Formater une durée de période de manière compacte."""
    total_seconds = int(delta.total_seconds())
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if not (hours or minutes):
        return f"{seconds}s"
    duration = f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"
    if seconds:
        duration += f" {seconds:02d}s"
    return duration


class IlleviaApp(App[int]):
    """Interface TUI rétro pour le suivi temps réel et l’historique V’Lille."""

    TITLE = "ILLEVIA"

    CSS = """
    Screen {
        background: black;
        color: magenta;
    }

    /* ---------- barre du haut ---------- */
    #topbar {
        height: 3;
        align: left middle;
        padding: 0 1;
    }
    #top_spacer { width: 1fr; }

    /* ---------- boutons ----------
       normal  : fond noir, texte + bordure magenta
       survol  : fond magenta très sombre, texte blanc
       focus   : bordure blanche (pas de soulignement, pas de reverse)
       actif   : fond plein magenta, texte noir (onglet sélectionné)
       pressé  : flash blanc
    */
    Button {
        background: black;
        color: magenta;
        border: round magenta;
        width: auto;
        min-width: 10;
        height: 3;
        padding: 0 1;
        margin: 0 1 0 0;
        content-align: center middle;
        text-style: bold;
    }
    Button:hover { background: #3a003a; color: white; }
    Button:focus { border: round white; text-style: bold; }

    Button.-active-tab { background: magenta; color: black; }
    Button.-active-tab:hover { background: magenta; color: black; }
    Button.-active-tab:focus {
        background: magenta;
        color: black;
        border: round white;
        text-style: bold;
    }

    #add_fav, #quit { margin: 0; }

    .green { color: lime; border: round lime; }
    .green:hover { background: #003a00; color: white; }
    .green:focus { border: round white; text-style: bold; }

    Button.-active {
        background: white;
        color: black;
        border: round white;
        tint: transparent;
    }

    /* ---------- zone centrale ---------- */
    #switcher { height: 1fr; }
    #switcher > Vertical { height: 1fr; }

    /* ---------- recherche ---------- */
    #search {
        background: black;
        color: magenta;
        border: dashed magenta;
        height: 3;
        margin: 0;
    }
    #search:focus {
        border: solid lime;
        color: white;
    }

    /* ---------- tableaux ---------- */
    DataTable {
        background: black;
        color: magenta;
        border: dashed magenta;
        height: 1fr;
    }
    DataTable > .datatable--header {
        background: black;
        color: gray;
        text-style: bold;
    }
    DataTable > .datatable--cursor {
        background: white;
        color: black;
        text-style: bold;
    }
    #stations { height: 2fr; }
    #favorites { height: 1fr; }
    #favorites, #alerts_table, #query_table {
        color: lime;
        border: dashed lime;
    }
    #favorites > .datatable--header,
    #alerts_table > .datatable--header,
    #query_table > .datatable--header {
        color: gray;
    }
    #periods_table { height: 1fr; }
    #query_table { height: 2fr; }

    /* ---------- barre du bas ---------- */
    #bottombar {
        height: 3;
        align: left middle;
        padding: 0 1;
    }
    #status {
        width: 1fr;
        height: 3;
        color: white;
        padding: 0 1 0 0;
        content-align: left middle;
    }
    #quit { color: magenta; }
    """

    BINDINGS: ClassVar[list[Binding | tuple[str, str, str]]] = [
        ("q", "quit", "Quitter"),
        ("r", "refresh", "Actualiser"),
        ("a", "add_favorite", "+ Favori"),
        ("d", "remove_favorite", "- Favori"),
        ("c", "collect", "Relever"),
        ("slash", "focus_search", "Filtrer"),
        ("escape", "clear_search", "Effacer filtre"),
    ]

    def __init__(
        self,
        config: Config,
        *,
        refresh_seconds: int | None = None,
        low_bikes: int | None = None,
        low_docks: int | None = None,
    ) -> None:
        super().__init__()
        self.config = config
        self.refresh_seconds = (
            config.refresh_seconds if refresh_seconds is None else refresh_seconds
        )
        self.low_bikes = config.low_bikes if low_bikes is None else low_bikes
        self.low_docks = config.low_docks if low_docks is None else low_docks

        self._stations: tuple[Station, ...] = ()
        self._station_names: dict[str, str] = {}
        self._feed: StationStatusFeed | None = None
        self._previous_feed: StationStatusFeed | None = None
        self._favorites: tuple[str, ...] = ()
        self._periods: list[Period] = []
        self._selected_station_id: str | None = None
        self._search_query: str = ""
        self._status_override: str | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Button("STATIONS", id="tab_stations", classes="-active-tab")
            yield Button("ALERTES", id="tab_alerts")
            yield Button("HISTORIQUE", id="tab_history")
            yield Static("", id="top_spacer")
            yield Button("+ FAVORI", id="add_fav")

        with ContentSwitcher(initial="view_stations", id="switcher"):
            with Vertical(id="view_stations"):
                yield Input(
                    placeholder="Filtrer les stations (nom, ID ou regex)...",
                    id="search",
                )
                yield DataTable(id="stations", cursor_type="row")
                yield DataTable(id="favorites", cursor_type="row")
            with Vertical(id="view_alerts"):
                yield DataTable(id="alerts_table", cursor_type="row")
            with Vertical(id="view_history"):
                yield DataTable(id="periods_table", cursor_type="row")
                yield DataTable(id="query_table", cursor_type="row")

        with Horizontal(id="bottombar"):
            yield Static("Chargement des données GBFS...", id="status")
            yield Button("- FAVORI", id="rem_fav", classes="green")
            yield Button("RELEVER", id="collect", classes="green")
            yield Button("ACTUALISER", id="refresh", classes="green")
            yield Button("Q U I T", id="quit")

    def on_mount(self) -> None:
        stations_table = self.query_one("#stations", DataTable)
        stations_table.add_columns("ID", "STATION", "VÉLOS", "PLACES", "ÉTAT")

        favorites_table = self.query_one("#favorites", DataTable)
        favorites_table.add_columns("ID", "FAVORI", "VÉLOS", "PLACES", "Δ", "ÉTAT")

        alerts_table = self.query_one("#alerts_table", DataTable)
        alerts_table.add_columns("ALERTE", "ID", "STATION", "VÉLOS", "PLACES", "ÉTAT")

        periods_table = self.query_one("#periods_table", DataTable)
        periods_table.add_columns("PÉRIODE", "DÉBUT", "FIN", "DURÉE", "RELEVÉS")

        query_table = self.query_one("#query_table", DataTable)
        query_table.add_columns(
            "STATION", "VÉLOS MOY", "PLACES MOY", "TAUX VIDE", "TAUX PLEIN", "OBS"
        )

        self._load_cached_stations()
        self._load_favorites_safe()
        self.refresh_history()
        self.refresh_live_data()
        self.set_interval(self.refresh_seconds, self.action_refresh)

    def _set_status(self, message: str) -> None:
        single_line = " ".join(message.splitlines())
        status = self.query_one("#status", Static)
        max_len = max(20, status.size.width - 2) if status.size.width > 0 else 64
        if len(single_line) > max_len:
            single_line = single_line[: max_len - 1] + "…"
        status.update(escape(single_line))

    def _default_status_text(self) -> str:
        if self._feed is None:
            return f"{self.config.network_name} | Connexion GBFS..."
        updated_at = datetime.fromtimestamp(self._feed.last_updated, tz=PARIS)
        summary = summarize(self._feed)
        return (
            f"{self.config.network_name} {updated_at:%H:%M} | "
            f"{summary.in_service}/{summary.station_count} OK | "
            f"{summary.bikes}V {summary.docks}P ({summary.fill_rate:.0f}%) | "
            f"{len(self._favorites)} fav"
        )

    def _update_status_bar(self) -> None:
        if self._status_override is not None:
            self._set_status(self._status_override)
        else:
            self._set_status(self._default_status_text())

    def _load_cached_stations(self) -> None:
        try:
            self._stations = load_stations(self.config.network_folder)
        except GBFSError:
            return
        self._station_names = {s.station_id: s.name for s in self._stations}

    def _load_favorites_safe(self) -> None:
        try:
            self._favorites = load_favorites(self.config.network_folder)
        except FavoritesError as error:
            logger.warning("Favoris illisibles : %s", error)
            self._favorites = ()
            self._status_override = f"Avertissement favoris : {error}"

    @work(thread=True, exclusive=True, group="gbfs")
    def refresh_live_data(self) -> None:
        """Télécharger les données GBFS en arrière-plan."""
        try:
            stations = fetch_station_information(self.config.gbfs_url)
            feed = fetch_station_status(self.config.gbfs_url)
        except (GBFSError, ValueError, OSError, OverflowError) as error:
            logger.warning("Mise à jour GBFS impossible : %s", error)
            if self.is_running:
                self.call_from_thread(self._apply_live_error, str(error))
            return

        if self.is_running:
            self.call_from_thread(self._apply_live_data, stations, feed)

    def _apply_live_error(self, message: str) -> None:
        self._status_override = f"Erreur réseau : {message}"
        self._render_all_live_views()
        self._update_status_bar()

    def _apply_live_data(
        self, stations: tuple[Station, ...], feed: StationStatusFeed
    ) -> None:
        if self._feed is not None and self._feed.last_updated != feed.last_updated:
            self._previous_feed = self._feed
        self._stations = stations
        self._station_names = {station.station_id: station.name for station in stations}
        self._feed = feed
        self._load_favorites_safe()
        self._status_override = None
        self._render_all_live_views()
        self._update_status_bar()

    def _render_all_live_views(self) -> None:
        self._populate_stations_table()
        self._populate_favorites_table()
        self._populate_alerts_table()

    def _selected_key(self, table: DataTable) -> str | None:
        if not table.row_count:
            return None
        try:
            row_key, _ = table.coordinate_to_cell_key((table.cursor_row, 0))
        except (CellDoesNotExist, IndexError):
            return None
        return row_key.value if row_key.value is not None else None

    def _restore_cursor(self, table: DataTable, target_key: str | None) -> None:
        if not table.row_count or target_key is None:
            return
        for idx, row_key in enumerate(table.rows):
            if row_key.value == target_key:
                table.move_cursor(row=idx)
                return

    def _populate_stations_table(self) -> None:
        table = self.query_one("#stations", DataTable)
        previous_id = self._selected_key(table) or self._selected_station_id
        table.clear()

        statuses = (
            {s.station_id: s for s in self._feed.stations}
            if self._feed is not None
            else {}
        )
        fav_set = set(self._favorites)
        filtered = filter_stations(self._stations, self._search_query)

        for station in filtered:
            status = statuses.get(station.station_id)
            prefix = "★ " if station.station_id in fav_set else ""
            if status is None:
                bikes, docks, state = "-", "-", "Indisponible"
            else:
                bikes = str(status.bikes)
                docks = str(status.docks)
                state = state_label(status)
            table.add_row(
                station.station_id,
                f"{prefix}{station.name}",
                bikes,
                docks,
                state,
                key=station.station_id,
            )

        self._restore_cursor(table, previous_id)
        current_id = self._selected_key(table)
        if current_id is not None:
            self._selected_station_id = current_id

    def _populate_favorites_table(self) -> None:
        table = self.query_one("#favorites", DataTable)
        previous_id = self._selected_key(table)
        table.clear()

        if not self._favorites:
            return

        statuses = (
            {s.station_id: s for s in self._feed.stations}
            if self._feed is not None
            else {}
        )
        old_statuses = (
            {s.station_id: s for s in self._previous_feed.stations}
            if self._previous_feed is not None
            else {}
        )

        for station_id in self._favorites:
            name = self._station_names.get(station_id, station_id)
            status = statuses.get(station_id)
            if status is None:
                table.add_row(
                    station_id, name, "-", "-", "-", "Indisponible", key=station_id
                )
                continue
            old = old_statuses.get(station_id)
            delta = (
                f"{status.bikes - old.bikes:+d} / {status.docks - old.docks:+d}"
                if old is not None
                else "="
            )
            table.add_row(
                station_id,
                name,
                str(status.bikes),
                str(status.docks),
                delta,
                state_label(status),
                key=station_id,
            )

        self._restore_cursor(table, previous_id)

    def _populate_alerts_table(self) -> None:
        table = self.query_one("#alerts_table", DataTable)
        table.clear()
        if self._feed is None:
            return

        rows: list[tuple[str, StationStatus]] = []
        for station in self._feed.stations:
            if not station.is_in_service:
                rows.append(("Hors service", station))
                continue
            if station.bikes <= self.low_bikes:
                rows.append(("Vélos bas", station))
            if station.docks <= self.low_docks:
                rows.append(("Places basses", station))

        if not rows:
            table.add_row("-", "-", "Aucune alerte.", "-", "-", "OK", key="__none__")
            return

        for category, station in rows:
            name = self._station_names.get(station.station_id, station.station_id)
            table.add_row(
                category,
                station.station_id,
                name,
                str(station.bikes),
                str(station.docks),
                state_label(station),
                key=f"{category}:{station.station_id}",
            )

    def refresh_history(self) -> None:
        """Recharger les périodes depuis l’historique CSV local."""
        periods_table = self.query_one("#periods_table", DataTable)
        query_table = self.query_one("#query_table", DataTable)
        previous_period = self._selected_key(periods_table)
        periods_table.clear()
        query_table.clear()

        releves = read_history(
            get_history_folder(self.config.data_folder, self.config.network_id)
        )
        self._periods = detect_periods(releves)
        if not self._periods:
            periods_table.add_row(
                "-",
                "Historique vide",
                "-",
                "-",
                "Cliquez RELEVER",
                key="__empty__",
            )
            return

        for period in reversed(self._periods):
            periods_table.add_row(
                f"#{period.number}",
                f"{period.start:%d/%m/%Y %H:%M:%S}",
                f"{period.end:%d/%m/%Y %H:%M:%S}",
                _format_duration(period.duration),
                str(period.count),
                key=str(period.number),
            )

        self._restore_cursor(periods_table, previous_period)
        selected_period = self._selected_key(periods_table)
        if selected_period is not None and selected_period.isdigit():
            self._populate_period_query(int(selected_period))
        else:
            self._populate_period_query(self._periods[-1].number)

    def _populate_period_query(self, period_number: int) -> None:
        query_table = self.query_one("#query_table", DataTable)
        query_table.clear()
        period = next((p for p in self._periods if p.number == period_number), None)
        if period is None:
            return

        metrics = ("avg_bikes", "avg_docks", "empty_rate", "full_rate")
        rows = run_query(period.releves, metrics, group_by="station")
        for row in rows:
            sid = str(row.key)
            name = self._station_names.get(sid)
            label = f"{sid} ({name})" if name else sid
            query_table.add_row(
                label,
                format_metric_value("avg_bikes", row.metrics["avg_bikes"]),
                format_metric_value("avg_docks", row.metrics["avg_docks"]),
                format_metric_value("empty_rate", row.metrics["empty_rate"]),
                format_metric_value("full_rate", row.metrics["full_rate"]),
                str(row.observation_count),
                key=sid,
            )

    def _switch_tab(self, tab_id: str) -> None:
        view_id = TAB_VIEWS[tab_id]
        self.query_one("#switcher", ContentSwitcher).current = view_id
        for button_id in TAB_VIEWS:
            button = self.query_one(f"#{button_id}", Button)
            if button_id == tab_id:
                button.add_class("-active-tab")
            else:
                button.remove_class("-active-tab")

        if view_id == "view_history":
            self.refresh_history()

    def _station_id_for_add_favorite(self) -> str | None:
        current_view = self.query_one("#switcher", ContentSwitcher).current
        if current_view == "view_alerts":
            alerts_table = self.query_one("#alerts_table", DataTable)
            if alerts_table.row_count:
                key = self._selected_key(alerts_table)
                if key and key != "__none__" and ":" in key:
                    return key.split(":", 1)[1]
        stations_table = self.query_one("#stations", DataTable)
        return self._selected_key(stations_table) or self._selected_station_id

    def _station_id_for_remove_favorite(self) -> str | None:
        favorites_table = self.query_one("#favorites", DataTable)
        if favorites_table.has_focus:
            return self._selected_key(favorites_table)
        stations_table = self.query_one("#stations", DataTable)
        selected_station = self._selected_key(stations_table)
        if selected_station and selected_station in self._favorites:
            return selected_station
        return self._selected_key(favorites_table)

    def action_refresh(self) -> None:
        self._status_override = "Actualisation des données GBFS..."
        self._update_status_bar()
        self.refresh_live_data()

    def action_add_favorite(self) -> None:
        station_id = self._station_id_for_add_favorite()
        if station_id is None:
            self._status_override = "Sélectionnez une station à ajouter aux favoris."
            self._update_status_bar()
            return
        try:
            self._favorites = add_favorite(self.config.network_folder, station_id)
        except (FavoritesError, OSError) as error:
            self._status_override = str(error)
        else:
            name = self._station_names.get(station_id, station_id)
            self._status_override = f"Favori ajouté : {station_id} ({name})."
            self._render_all_live_views()
        self._update_status_bar()

    def action_remove_favorite(self) -> None:
        station_id = self._station_id_for_remove_favorite()
        if station_id is None:
            self._status_override = "Aucun favori sélectionné à retirer."
            self._update_status_bar()
            return
        try:
            self._favorites = remove_favorite(self.config.network_folder, station_id)
        except (FavoritesError, OSError) as error:
            self._status_override = str(error)
        else:
            name = self._station_names.get(station_id, station_id)
            self._status_override = f"Favori retiré : {station_id} ({name})."
            self._render_all_live_views()
        self._update_status_bar()

    @work(thread=True, exclusive=True, group="collect")
    def action_collect(self) -> None:
        """Enregistrer un relevé courant dans le CSV du jour."""
        try:
            feed = self._feed or fetch_station_status(self.config.gbfs_url)
            path, saved = save_snapshot(self.config.network_folder / "history", feed)
        except (GBFSError, OSError, OverflowError, ValueError) as error:
            logger.error("Erreur lors du relevé : %s", error)
            if self.is_running:
                self.call_from_thread(
                    self._after_collect, f"Erreur relevé : {error}", False
                )
            return

        message = (
            f"Relevé enregistré ({len(feed.stations)} stations) -> {path.name}"
            if saved
            else f"Relevé déjà enregistré dans {path.name}."
        )
        if self.is_running:
            self.call_from_thread(self._after_collect, message, True)

    def _after_collect(self, message: str, ok: bool) -> None:
        self._status_override = message
        if ok:
            self.refresh_history()
        self._update_status_bar()

    def action_focus_search(self) -> None:
        self._switch_tab("tab_stations")
        self.query_one("#search", Input).focus()

    def action_clear_search(self) -> None:
        search = self.query_one("#search", Input)
        if search.value:
            search.value = ""
        self.query_one("#stations", DataTable).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search":
            self._search_query = event.value
            self._populate_stations_table()

    def on_data_table_row_highlighted(
        self, event: DataTable.RowHighlighted
    ) -> None:
        table_id = event.data_table.id
        key = event.row_key.value
        if key is None:
            return
        if table_id in ("stations", "favorites"):
            self._selected_station_id = key
        elif table_id == "periods_table" and key.isdigit():
            self._populate_period_query(int(key))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid is None:
            return
        if bid == "quit":
            self.exit(0)
        elif bid in TAB_VIEWS:
            self._switch_tab(bid)
        elif bid == "add_fav":
            self.action_add_favorite()
        elif bid == "rem_fav":
            self.action_remove_favorite()
        elif bid == "collect":
            self.action_collect()
        elif bid == "refresh":
            self.action_refresh()


def run_tui(
    config: Config,
    *,
    interval: int | None = None,
    low_bikes: int | None = None,
    low_docks: int | None = None,
) -> int:
    """Lancer l’interface terminal interactive pour la configuration donnée."""
    app = IlleviaApp(
        config,
        refresh_seconds=interval,
        low_bikes=low_bikes,
        low_docks=low_docks,
    )
    result = app.run()
    return 0 if result is None else result


def launch_in_new_terminal(forwarded_args: Sequence[str] = ()) -> int:
    """Ouvrir l’interface TUI dans une nouvelle fenêtre de terminal."""
    module_cmd = [sys.executable, "-m", "velo.tui", "--here", *forwarded_args]
    cwd = str(Path.cwd())

    if sys.platform == "win32":
        wt_exe = shutil.which("wt")
        if wt_exe:
            try:
                subprocess.Popen(
                    [
                        wt_exe,
                        "-w",
                        "new",
                        "--title",
                        "ILLEVIA — V’Lille",
                        "-d",
                        cwd,
                        *module_cmd,
                    ]
                )
                return 0
            except OSError:
                pass
        create_new_console = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
        subprocess.Popen(module_cmd, cwd=cwd, creationflags=create_new_console)
        return 0

    if sys.platform == "darwin":
        quoted = " ".join(subprocess.list2cmdline([arg]) for arg in module_cmd)
        subprocess.Popen(
            ["osascript", "-e", f'tell app "Terminal" to do script "{quoted}"']
        )
        return 0

    for terminal, flag in (
        ("x-terminal-emulator", "-e"),
        ("gnome-terminal", "--"),
        ("konsole", "-e"),
        ("xfce4-terminal", "-x"),
        ("xterm", "-e"),
    ):
        exe = shutil.which(terminal)
        if exe:
            subprocess.Popen([exe, flag, *module_cmd], cwd=cwd)
            return 0

    raise RuntimeError(
        "Aucun émulateur de terminal trouvé. Relancez avec --here."
    )


def build_forwarded_args(
    *,
    refresh: int | None,
    low_bikes: int | None,
    low_docks: int | None,
    network: str | None = None,
    data_folder: Path | None,
    gbfs_url: str | None,
    log_level: str | None,
) -> list[str]:
    """Construire les arguments CLI à transmettre à la fenêtre TUI."""
    forwarded: list[str] = []
    if refresh is not None:
        forwarded.extend(["--refresh", str(refresh)])
    if low_bikes is not None:
        forwarded.extend(["--low-bikes", str(low_bikes)])
    if low_docks is not None:
        forwarded.extend(["--low-docks", str(low_docks)])
    if network is not None:
        forwarded.extend(["--network", network])
    if data_folder is not None:
        forwarded.extend(["--data-folder", str(data_folder)])
    if gbfs_url is not None:
        forwarded.extend(["--gbfs-url", gbfs_url])
    if log_level is not None:
        forwarded.extend(["--log-level", log_level])
    return forwarded


def main(argv: Sequence[str] | None = None) -> int:
    """Point d’entrée direct (`python -m velo.tui` ou `src/velo/tui.py`)."""
    parser = argparse.ArgumentParser(
        prog="velo-tui",
        description="Lancer l’interface terminal interactive (TUI) V’Lille.",
    )
    parser.add_argument("--refresh", type=int, default=None)
    parser.add_argument("--low-bikes", type=int, default=None)
    parser.add_argument("--low-docks", type=int, default=None)
    parser.add_argument("--network", default=None)
    parser.add_argument("--data-folder", type=Path, default=None)
    parser.add_argument("--gbfs-url", default=None)
    parser.add_argument("--log-level", type=str.upper, choices=LOG_LEVELS, default=None)
    window_group = parser.add_mutually_exclusive_group()
    window_group.add_argument(
        "--here",
        action="store_true",
        help="Exécuter le TUI dans le terminal courant.",
    )
    window_group.add_argument(
        "--new-window",
        action="store_true",
        help="Ouvrir le TUI dans une nouvelle fenêtre de terminal.",
    )
    args = parser.parse_args(argv)

    try:
        config = (
            load_config(config_path())
            .select_network(args.network)
            .with_overrides(data_folder=args.data_folder, gbfs_url=args.gbfs_url)
        )
        interval = config.refresh_seconds if args.refresh is None else args.refresh
        if interval < 60:
            raise ConfigError("--refresh doit être supérieur ou égal à 60 secondes.")
        low_bikes = config.low_bikes if args.low_bikes is None else args.low_bikes
        low_docks = config.low_docks if args.low_docks is None else args.low_docks
        if low_bikes < 0 or low_docks < 0:
            raise ConfigError("Les seuils doivent être positifs ou nuls.")
    except ConfigError as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1

    open_new_window = args.new_window or (
        sys.platform == "win32" and not args.here
    )
    if open_new_window:
        forwarded = build_forwarded_args(
            refresh=args.refresh,
            low_bikes=args.low_bikes,
            low_docks=args.low_docks,
            network=args.network,
            data_folder=args.data_folder,
            gbfs_url=args.gbfs_url,
            log_level=args.log_level,
        )
        try:
            result = launch_in_new_terminal(forwarded)
        except (OSError, RuntimeError) as error:
            print(f"Erreur : {error}", file=sys.stderr)
            return 1
        print("Interface ILLEVIA ouverte dans une nouvelle fenêtre.")
        return result

    with command_log(
        config.data_folder, args.log_level or config.log_level, console=False
    ):
        return run_tui(
            config,
            interval=interval,
            low_bikes=low_bikes,
            low_docks=low_docks,
        )


if __name__ == "__main__":
    raise SystemExit(main())