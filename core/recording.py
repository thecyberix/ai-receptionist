"""Optional local audio recordings of LiveKit agent sessions."""

from __future__ import annotations

import logging
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("receptionist")

_TRUE_VALUES = {"1", "true", "yes", "on", "y"}


def env_enabled(name: str) -> bool:
    return os.getenv(name, "").strip().casefold() in _TRUE_VALUES


def recording_start_options(enabled: bool) -> dict[str, bool] | None:
    """Enable only the built-in audio recorder; local copy handles retention."""
    if not enabled:
        return None
    return {
        "audio": True,
        "transcript": True,
        "traces": False,
        "logs": False,
    }


def disable_cloud_upload(session: Any) -> None:
    """Stop LiveKit job-end upload while keeping the local RecorderIO running."""
    try:
        options = session.options.recording_options
    except Exception:
        return
    for key in ("audio", "transcript", "traces", "logs", "redaction", "input_delta"):
        if key in options:
            options[key] = False


def save_recording(source: Path, directory: Path, label: str) -> Path | None:
    if not source.is_file() or source.stat().st_size == 0:
        return None
    directory.mkdir(parents=True, exist_ok=True)
    safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "-", label).strip("-") or "conversation"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = directory / f"{stamp}-{safe_label}-{uuid.uuid4().hex[:6]}.ogg"
    shutil.copy2(source, destination)
    return destination


def attach_recording_copy(
    session: Any,
    *,
    source: Path,
    directory: Path,
    label: str,
) -> None:
    """Copy the finalized LiveKit session recording when the session closes."""

    def _on_close(_event: Any) -> None:
        try:
            saved = save_recording(source, directory, label)
            if saved is not None:
                logger.info("conversation recording saved", extra={"path": str(saved)})
        except Exception:
            logger.exception("failed to save conversation recording")

    session.on("close", _on_close)
