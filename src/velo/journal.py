"""Journalisation des commandes vers le terminal et le dossier de données."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def command_log(folder: Path, level: str) -> Iterator[None]:
    """Configurer le journal Vélo pendant une commande."""
    folder.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("velo")
    previous_level, previous_propagation = logger.level, logger.propagate
    file_level = logging.getLevelNamesMapping()[level]
    console_level = min(file_level or 1, logging.WARNING)

    file_handler = logging.FileHandler(folder / "velo.log", encoding="utf-8")
    file_handler.setLevel(file_level)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    )
    console_handler = logging.StreamHandler()
    console_handler.setLevel(console_level)
    logger.setLevel(console_level)
    logger.propagate = False
    for handler in (file_handler, console_handler):
        logger.addHandler(handler)
    try:
        yield
    finally:
        for handler in (file_handler, console_handler):
            logger.removeHandler(handler)
            handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagation
