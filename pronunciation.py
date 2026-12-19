"""ElevenLabs pronunciation dictionary for the receptionist."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger("receptionist")

HERE = Path(__file__).parent
RULES_FILE = HERE / "pronunciation_rules.json"
STATE_FILE = HERE / "pronunciation_dictionary.json"
DICTIONARY_NAME = "dentist-receptionist"


def _rules() -> list[dict[str, str]]:
    return json.loads(RULES_FILE.read_text(encoding="utf-8"))


def _rules_hash() -> str:
    payload = json.dumps(_rules(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _sdk_rules():
    from elevenlabs.pronunciation_dictionaries import (
        BodyAddAPronunciationDictionaryV1PronunciationDictionariesAddFromRulesPostRulesItem_Phoneme,
    )

    return [
        BodyAddAPronunciationDictionaryV1PronunciationDictionariesAddFromRulesPostRulesItem_Phoneme(
            string_to_replace=rule["word"],
            phoneme=rule["ipa"],
            alphabet="ipa",
            case_sensitive=True,
            word_boundaries=True,
        )
        for rule in _rules()
    ]


def _save_state(dictionary_id: str, version_id: str) -> dict[str, str]:
    state = {
        "pronunciation_dictionary_id": dictionary_id,
        "version_id": version_id,
        "rules_hash": _rules_hash(),
    }
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    return state


def _rule_payload() -> list[dict[str, str | bool]]:
    return [
        {
            "type": "phoneme",
            "string_to_replace": rule["word"],
            "phoneme": rule["ipa"],
            "alphabet": "ipa",
            "case_sensitive": True,
            "word_boundaries": True,
        }
        for rule in _rules()
    ]


def _cli_json(args: list[str], body: dict | None = None) -> dict:
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if npx is None:
        raise RuntimeError("npx is required to update the pronunciation dictionary")
    env = os.environ.copy()
    env.pop("ELEVENLABS_API_KEY", None)
    command = [npx, "-y", "@elevenlabs/cli@latest", *args, "--format", "json"]
    result = subprocess.run(
        command,
        input=None if body is None else json.dumps(body, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(Path.home()),
        env=env,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return json.loads(result.stdout)


def ensure_pronunciation_dictionary() -> dict[str, str]:
    load_dotenv(HERE / ".env.local")
    load_dotenv(HERE / ".env")

    rules_hash = _rules_hash()
    state = None
    if STATE_FILE.is_file():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if state.get("rules_hash") == rules_hash:
            return state

    from elevenlabs import ElevenLabs
    from elevenlabs.core.api_error import ApiError

    client = ElevenLabs()
    try:
        if state is not None:
            updated = client.pronunciation_dictionaries.rules.set(
                state["pronunciation_dictionary_id"],
                rules=_sdk_rules(),
            )
            logger.info("pronunciation dictionary updated")
            return _save_state(updated.id, updated.version_id)
        created = client.pronunciation_dictionaries.create_from_rules(
            name=DICTIONARY_NAME,
            description="Bulgarian stress fixes for the dental receptionist.",
            rules=_sdk_rules(),
        )
        logger.info("pronunciation dictionary created")
        return _save_state(created.id, created.version_id)
    except ApiError as exc:
        if exc.status_code not in {401, 403}:
            raise
        logger.info("pronunciation dictionary write needs the ElevenLabs CLI login")

    if state is not None:
        updated = _cli_json(
            [
                "pronunciation-dictionaries",
                "rules",
                "set",
                "--pronunciation-dictionary-id",
                state["pronunciation_dictionary_id"],
                "--json",
                "-",
            ],
            {"rules": _rule_payload()},
        )
        return _save_state(updated["id"], updated["version_id"])

    created = _cli_json(
        ["pronunciation-dictionaries", "create_from_rules", "--json", "-"],
        {
            "name": DICTIONARY_NAME,
            "description": "Bulgarian stress fixes for the dental receptionist.",
            "rules": _rule_payload(),
        },
    )
    return _save_state(created["id"], created["version_id"])


def spoken_text(text: str) -> str:
    spoken = text
    for rule in sorted(_rules(), key=lambda item: len(item["word"]), reverse=True):
        spoken = spoken.replace(rule["word"], f"/{rule['ipa']}/")
    return spoken


def pronunciation_locator():
    from livekit.plugins.elevenlabs.tts import PronunciationDictionaryLocator

    state = ensure_pronunciation_dictionary()
    return PronunciationDictionaryLocator(
        pronunciation_dictionary_id=state["pronunciation_dictionary_id"],
        version_id=state["version_id"],
    )
