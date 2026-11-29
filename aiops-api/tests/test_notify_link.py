"""The link in a Teams card opens the app at its public address, the same one people sign in at."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import notify  # noqa: E402

INC = {"id": 62, "entity_type": "service", "entity": "media", "title": "Failure rate increase - media"}


def link(card):
    return card["attachments"][0]["content"]["actions"][0]["url"]


def test_the_card_opens_the_public_address_with_its_folder(monkeypatch):
    monkeypatch.setattr(notify, "PUBLIC_URL", "http://cp26pt1.example:8080")
    monkeypatch.setattr(notify, "APP_URL", "https://public.example/capstone26/cp26pt1/")
    assert link(notify._card(INC, "detected")) == "https://public.example/capstone26/cp26pt1/#/problems/62"


def test_without_a_public_address_the_old_one_is_used(monkeypatch):
    monkeypatch.setattr(notify, "PUBLIC_URL", "http://cp26pt1.example:8080/")
    monkeypatch.setattr(notify, "APP_URL", "")
    assert link(notify._card(INC, "detected")) == "http://cp26pt1.example:8080/#/problems/62"
