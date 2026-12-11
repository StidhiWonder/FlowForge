import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def data_dir():
    return Path(os.environ.get("FLOWFORGE_HOME") or (Path.home() / ".flowforge"))


def resource_path(relative):
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / relative


def setup_logging():
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("flowforge")
    if not logger.handlers:
        handler = RotatingFileHandler(folder / "flowforge.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger
