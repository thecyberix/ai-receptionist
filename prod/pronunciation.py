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

from core.pronunciation import apply_pronunciation_rules

logger = logging.getLogger("receptionist")

HERE = Path(__file__).parent
RULES_FILE = HERE / "pronunciation_rules.json"
STATE_FILE = HERE / "pronunciation_dictionary.json"
DICTIONARY_NAME = "dentist-receptionist"


def _rules() -> list[dict[str, str]]:
    return json.loads(RULES_FILE.read_text(encoding="utf-8"))


def _dictionary_rules() -> list[dict[str, str]]:
    # Rules marked dictionary=false are fixed with spoken substitutions
    # (inline IPA) without changing the ElevenLabs dictionary.
    return [rule for rule in _rules() if rule.get("dictionary", True)]


def _rules_hash() -> str:
    payload = json.dumps(
        [{"word": rule["word"], "ipa": rule["ipa"]} for rule in _dictionary_rules()],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def spoken_rules_hash() -> str:
    payload = json.dumps(
        [
            {
                "word": rule["word"],
                "pattern": rule.get("pattern", ""),
                "ipa": rule["ipa"],
                "spoken": rule.get("spoken", ""),
                "speech": rule.get("speech", ""),
            }
            for rule in _rules()
        ],
        ensure_ascii=False,
        sort_keys=True,
    )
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
        for rule in _dictionary_rules()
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
        for rule in _dictionary_rules()
    ]


def _cli_message(result: subprocess.CompletedProcess[str]) -> str:
    lines: list[str] = []
    for text in (result.stderr, result.stdout):
        for line in text.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("npm notice"):
                lines.append(stripped)
    if lines:
        return "\n".join(lines)
    return f"ElevenLabs CLI failed with exit code {result.returncode}"


def _cli_json(args: list[str], body: dict | None = None) -> dict:
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if npx is None:
        raise RuntimeError("npx is required to update the pronunciation dictionary")
    env = os.environ.copy()
    env.pop("ELEVENLABS_API_KEY", None)
    env["NPM_CONFIG_UPDATE_NOTIFIER"] = "false"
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
        raise RuntimeError(
            "ElevenLabs CLI could not update the pronunciation dictionary. "
            "Log in with `npx @elevenlabs/cli auth login`, then retry. "
            f"Details: {_cli_message(result)}"
        )
    return json.loads(result.stdout)


def _rule_signature(rule: object) -> tuple[str, str, str, bool, bool]:
    if isinstance(rule, dict):
        item = rule
    elif hasattr(rule, "model_dump"):
        item = rule.model_dump()
    else:
        item = {
            "string_to_replace": getattr(rule, "string_to_replace", ""),
            "phoneme": getattr(rule, "phoneme", ""),
            "alphabet": getattr(rule, "alphabet", ""),
            "case_sensitive": getattr(rule, "case_sensitive", True),
            "word_boundaries": getattr(rule, "word_boundaries", True),
        }
    return (
        str(item.get("string_to_replace") or ""),
        str(item.get("phoneme") or ""),
        str(item.get("alphabet") or ""),
        bool(item.get("case_sensitive", True)),
        bool(item.get("word_boundaries", True)),
    )


def _rules_match(remote_rules: object) -> bool:
    local = sorted(_rule_signature(rule) for rule in _rule_payload())
    remote = sorted(_rule_signature(rule) for rule in (remote_rules or []))
    return local == remote


def _existing_dictionary(client):
    cursor = None
    while True:
        page = client.pronunciation_dictionaries.list(cursor=cursor, page_size=100)
        for item in page.pronunciation_dictionaries:
            if item.name == DICTIONARY_NAME and item.archived_time_unix is None:
                return client.pronunciation_dictionaries.get(item.id)
        if not page.has_more or not page.next_cursor:
            return None
        cursor = page.next_cursor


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
    existing = None
    if state is None:
        existing = _existing_dictionary(client)
    else:
        existing = client.pronunciation_dictionaries.get(state["pronunciation_dictionary_id"])
    if existing is not None and _rules_match(existing.rules):
        logger.info("pronunciation dictionary reused")
        return _save_state(existing.id, existing.latest_version_id)
    if existing is not None:
        state = {
            "pronunciation_dictionary_id": existing.id,
            "version_id": existing.latest_version_id,
        }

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
    return apply_pronunciation_rules(text, _rules(), use_ipa=False)


def ipa_text(text: str) -> str:
    """Inline IPA stress for Eleven v4 TTS (no dictionary write needed)."""
    return apply_pronunciation_rules(text, _rules(), use_ipa=True)


def pronunciation_locator():
    from livekit.plugins.elevenlabs.tts import PronunciationDictionaryLocator

    state = ensure_pronunciation_dictionary()
    return PronunciationDictionaryLocator(
        pronunciation_dictionary_id=state["pronunciation_dictionary_id"],
        version_id=state["version_id"],
    )
