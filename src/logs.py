"""Log file setup. The file never gets a PAN: it is masked on the way in."""

import re
from pathlib import Path

from loguru import logger

from src.config import ROOT, settings

_PAN_RE = re.compile(r"\b(?:[a-z][\s,.-]*){3}p[\s,.-]*[a-z][\s,.-]*(?:\d[\s,.-]*){4}[a-z]\b", re.I)


def mask_pan(record) -> bool:
    record["message"] = _PAN_RE.sub("[PAN]", record["message"])
    return True


def setup_file_logging() -> Path | None:
    """The log file's path, or None where the disk is read-only (Vercel): the console still logs."""
    path = ROOT / settings.log_file
    try:
        logger.add(path, level=settings.log_level, rotation=settings.log_rotation, retention=settings.log_retention,
                   filter=mask_pan, diagnose=False)  # diagnose would print variable values in tracebacks
    except OSError as e:
        logger.warning(f"No log file, {path} is not writable: {e}")
        return None
    return path
