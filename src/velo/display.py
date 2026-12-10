"""Composants Rich partagés par les sorties du terminal."""

from collections.abc import Iterable, Sequence

from rich import box
from rich.console import Console, RenderableType
from rich.panel import Panel
from rich.table import Table


def make_table(
    title: str,
    columns: Sequence[str],
    rows: Iterable[Sequence[object]],
) -> Table:
    """Construire un tableau compact avec une présentation commune."""
    table = Table(
        title=title,
        box=box.ROUNDED,
        border_style="bright_blue",
        header_style="bold cyan",
        title_style="bold magenta",
        expand=True,
    )
    for column in columns:
        table.add_column(column, overflow="fold")
    for row in rows:
        table.add_row(*(str(value) for value in row))
    return table


def print_renderable(renderable: RenderableType) -> None:
    """Afficher un composant Rich sur la sortie courante."""
    Console(markup=False, highlight=False).print(renderable)


def print_table(
    title: str,
    columns: Sequence[str],
    rows: Iterable[Sequence[object]],
) -> None:
    """Afficher un tableau Rich avec le style commun."""
    print_renderable(make_table(title, columns, rows))


def print_panel(title: str, renderable: RenderableType, *, style: str = "cyan") -> None:
    """Afficher un panneau Rich titré."""
    print_renderable(Panel(renderable, title=title, border_style=style))
