"""The fine-tuning examples must match the live schema and quote only what the customer said."""

import json
from collections import Counter

import pytest

from pakka.contracts import Understanding
from pakka.settings import ROOT

LINES = (ROOT / "data" / "finetune.jsonl").read_text(encoding="utf-8").splitlines()
EXAMPLES = [json.loads(line)["messages"] for line in LINES]


def words_and_label(messages: list[dict]) -> tuple[str, Understanding]:
    words = messages[1]["content"].split("\nCustomer said: ")[1]
    return words, Understanding.model_validate_json(messages[2]["content"])


def test_count_and_languages():
    languages = Counter(words_and_label(m)[1].language for m in EXAMPLES)
    assert languages == {"hi": 4, "en": 3, "hinglish": 3}


@pytest.mark.parametrize("messages", EXAMPLES)
def test_example(messages):
    assert [m["role"] for m in messages] == ["system", "user", "assistant"]
    assert messages[0] == EXAMPLES[0][0]
    assert messages[1]["content"].startswith("Customer was asked: ")

    words, label = words_and_label(messages)
    assert set(json.loads(messages[2]["content"])) == set(Understanding.model_fields)
    is_devanagari = any("\u0900" <= ch <= "\u097f" for ch in words)
    assert is_devanagari == (label.language == "hi")
    for field, value in label.model_dump().items():
        if isinstance(value, dict):
            assert value["quote"] and value["quote"] in words, field
