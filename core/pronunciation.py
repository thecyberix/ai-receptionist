"""Shared ElevenLabs pronunciation dictionary support for prod and demo."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Iterable

from dotenv import load_dotenv

from core.bulgarian import correct_bulgarian_spelling, normalize_spoken_hours

logger = logging.getLogger("receptionist")

# Bump this when the TTS text transform changes so cached speech is re-recorded.
SPEECH_TRANSFORM = "stress-caps-v2-hours"


def _rule_token(rule: dict[str, str], *, use_ipa: bool) -> str:
    if use_ipa:
        return f"/{rule['ipa']}/"
    return rule.get("spoken") or f"/{rule['ipa']}/"


def apply_pronunciation_rules(
    text: str,
    rules: Iterable[dict[str, str]],
    *,
    use_ipa: bool,
    include_dictionary: bool = False,
) -> str:
    text = correct_bulgarian_spelling(text)
    text = normalize_spoken_hours(text)
    rules = [
        rule
        for rule in rules
        if use_ipa or include_dictionary or rule.get("speech") != "dictionary"
    ]
    for rule in rules:
        pattern = rule.get("pattern")
        if not pattern:
            continue
        token = _rule_token(rule, use_ipa=use_ipa)
        text = re.sub(pattern, lambda match, token=token: match.group(1) + token, text)
    for rule in sorted(
        (item for item in rules if not item.get("pattern")),
        key=lambda item: len(item["word"]),
        reverse=True,
    ):
        text = text.replace(rule["word"], _rule_token(rule, use_ipa=use_ipa))
    return text


class PronunciationDictionary:
    def __init__(
        self,
        *,
        rules_file: Path,
        state_file: Path,
        dictionary_name: str,
        description: str,
        env_files: Iterable[Path] = (),
    ) -> None:
        self.rules_file = Path(rules_file)
        self.state_file = Path(state_file)
        self.dictionary_name = dictionary_name
        self.description = description
        self.env_files = tuple(Path(path) for path in env_files)

    def rules(self) -> list[dict[str, str]]:
        return json.loads(self.rules_file.read_text(encoding="utf-8"))

    def dictionary_rules(self) -> list[dict[str, str]]:
        # Rules marked dictionary=false are fixed with spoken substitutions
        # (inline IPA) without changing the ElevenLabs dictionary.
        return [rule for rule in self.rules() if rule.get("dictionary", True)]

    def rules_hash(self) -> str:
        payload = json.dumps(
            [{"word": rule["word"], "ipa": rule["ipa"]} for rule in self.dictionary_rules()],
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def spoken_rules_hash(self) -> str:
        payload = json.dumps(
            [
                {
                    "word": rule["word"],
                    "pattern": rule.get("pattern", ""),
                    "ipa": rule["ipa"],
                    "spoken": rule.get("spoken", ""),
                    "speech": rule.get("speech", ""),
                }
                for rule in self.rules()
            ],
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def sdk_rules(self):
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
            for rule in self.dictionary_rules()
        ]

    def rule_payload(self) -> list[dict[str, str | bool]]:
        return [
            {
                "type": "phoneme",
                "string_to_replace": rule["word"],
                "phoneme": rule["ipa"],
                "alphabet": "ipa",
                "case_sensitive": True,
                "word_boundaries": True,
            }
            for rule in self.dictionary_rules()
        ]

    def save_state(self, dictionary_id: str, version_id: str) -> dict[str, str]:
        state = {
            "pronunciation_dictionary_id": dictionary_id,
            "version_id": version_id,
            "rules_hash": self.rules_hash(),
        }
        self.state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        return state

    @staticmethod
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

    def _cli_json(self, args: list[str], body: dict | None = None) -> dict:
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
                f"Details: {self._cli_message(result)}"
            )
        return json.loads(result.stdout)

    @staticmethod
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

    def _rules_match(self, remote_rules: object) -> bool:
        local = sorted(self._rule_signature(rule) for rule in self.rule_payload())
        remote = sorted(self._rule_signature(rule) for rule in (remote_rules or []))
        return local == remote

    def _existing_dictionary(self, client):
        active = []
        cursor = None
        while True:
            page = client.pronunciation_dictionaries.list(cursor=cursor, page_size=100)
            for item in page.pronunciation_dictionaries:
                if item.archived_time_unix is not None:
                    continue
                if item.name == self.dictionary_name:
                    return client.pronunciation_dictionaries.get(item.id)
                active.append(item)
            if not page.has_more or not page.next_cursor:
                break
            cursor = page.next_cursor
        # A separate environment may only have read access. Reusing an existing
        # dictionary with identical rules avoids requiring permission to create one.
        for item in active:
            detail = client.pronunciation_dictionaries.get(item.id)
            if self._rules_match(detail.rules):
                logger.info(
                    "matching pronunciation dictionary reused",
                    extra={
                        "dictionary_name": self.dictionary_name,
                        "existing_name": item.name,
                    },
                )
                return detail
        return None

    def ensure(self) -> dict[str, str]:
        for path in self.env_files:
            load_dotenv(path)

        rules_hash = self.rules_hash()
        state = None
        if self.state_file.is_file():
            state = json.loads(self.state_file.read_text(encoding="utf-8"))
            if state.get("rules_hash") == rules_hash:
                return state

        from elevenlabs import ElevenLabs
        from elevenlabs.core.api_error import ApiError

        client = ElevenLabs()
        existing = None
        if state is None:
            existing = self._existing_dictionary(client)
        else:
            existing = client.pronunciation_dictionaries.get(
                state["pronunciation_dictionary_id"]
            )
        if existing is not None and self._rules_match(existing.rules):
            logger.info(
                "pronunciation dictionary reused",
                extra={"dictionary_name": self.dictionary_name},
            )
            return self.save_state(existing.id, existing.latest_version_id)
        if existing is not None:
            state = {
                "pronunciation_dictionary_id": existing.id,
                "version_id": existing.latest_version_id,
            }

        try:
            if state is not None:
                updated = client.pronunciation_dictionaries.rules.set(
                    state["pronunciation_dictionary_id"],
                    rules=self.sdk_rules(),
                )
                logger.info(
                    "pronunciation dictionary updated",
                    extra={"dictionary_name": self.dictionary_name},
                )
                return self.save_state(updated.id, updated.version_id)
            created = client.pronunciation_dictionaries.create_from_rules(
                name=self.dictionary_name,
                description=self.description,
                rules=self.sdk_rules(),
            )
            logger.info(
                "pronunciation dictionary created",
                extra={"dictionary_name": self.dictionary_name},
            )
            return self.save_state(created.id, created.version_id)
        except ApiError as exc:
            if exc.status_code not in {401, 403}:
                raise
            logger.info(
                "pronunciation dictionary write needs the ElevenLabs CLI login",
                extra={"dictionary_name": self.dictionary_name},
            )

        if state is not None:
            updated = self._cli_json(
                [
                    "pronunciation-dictionaries",
                    "rules",
                    "set",
                    "--pronunciation-dictionary-id",
                    state["pronunciation_dictionary_id"],
                    "--json",
                    "-",
                ],
                {"rules": self.rule_payload()},
            )
            return self.save_state(updated["id"], updated["version_id"])

        created = self._cli_json(
            ["pronunciation-dictionaries", "create_from_rules", "--json", "-"],
            {
                "name": self.dictionary_name,
                "description": self.description,
                "rules": self.rule_payload(),
            },
        )
        return self.save_state(created["id"], created["version_id"])

    def spoken_text(self, text: str, *, include_dictionary: bool = False) -> str:
        return apply_pronunciation_rules(
            text,
            self.rules(),
            use_ipa=False,
            include_dictionary=include_dictionary,
        )

    def ipa_text(self, text: str) -> str:
        return apply_pronunciation_rules(text, self.rules(), use_ipa=True)

    def locator(self):
        from livekit.plugins.elevenlabs.tts import PronunciationDictionaryLocator

        state = self.ensure()
        return PronunciationDictionaryLocator(
            pronunciation_dictionary_id=state["pronunciation_dictionary_id"],
            version_id=state["version_id"],
        )
