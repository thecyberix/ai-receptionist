"""Persist production appointment requests and messages."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("receptionist")


def save_appointment_request(
    clinic_id: str,
    requests_file: Path,
    patient_name: str,
    phone: str,
    reason: str,
    preferred_time: str,
) -> str:
    record = {
        "time": datetime.now(timezone.utc).isoformat(),
        "clinic_id": clinic_id,
        "name": patient_name,
        "phone": phone,
        "reason": reason,
        "preferred_time": preferred_time,
    }
    with requests_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    logger.info("request saved", extra={"clinic_id": clinic_id})
    return "Saved. Tell the caller the clinic will contact them to confirm."
