import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def setup_logging(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    logger = logging.getLogger("userbot")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in logger.handlers[:]:
        handler.close()
        logger.removeHandler(handler)
    for handler in (logging.StreamHandler(), RotatingFileHandler(
            directory / "userbot.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    # Third-party exceptions may contain requests or account details.
    logging.getLogger("telethon").handlers = [logging.NullHandler()]
    logging.getLogger("telethon").propagate = False
