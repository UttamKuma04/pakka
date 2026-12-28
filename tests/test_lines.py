"""The fixed sentences: complete in three languages, right script, and keys that match the menus."""

import re
from string import Formatter
from typing import get_args

import pytest

from pakka.contracts import APPLIANCES, WINDOWS, Awaiting, Lang
from pakka.lines import BUTTONS, LINES, MENUS, MESSAGES, WRITTEN, appliance_words, button, line, slot_words, window_words

LANGS = get_args(Lang)
ENGLISH_MENU = "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
DEVANAGARI = re.compile(r"[\u0900-\u097F]")

# Every line that reads out a menu, and the menu on screen at that moment.
SPOKEN_MENUS = {
    "opening": "menu",
    "menu_again": "menu",
    "firm_confirm": "menu",
    "menu_best_time": "best_time",
    "cancelled": "after_cancel",
    "change_or_cancel": "change_or_cancel",
    "offer_slot": "take_slot",
    "offer_slot_full": "take_slot",
    "firm_yes": "take_slot",
    "opening_offer": "take_offer",
    "menu_offer_again": "take_offer",
    "firm_yes_offer": "take_offer",
}


def slots_in(text: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(text) if name}


def spoken(key: str, lang: Lang) -> str:
    values = {
        "name": "मीना" if lang == "hi" else "Meena",
        "appliance": appliance_words("washing_machine", lang),
        "slot": slot_words("tomorrow", 16, lang),
        "asked": slot_words("tomorrow", 14, lang),
    }
    return line(key, lang, **{name: values[name] for name in slots_in(LINES[key]["en"])})


@pytest.mark.parametrize("key", LINES)
def test_same_slots_in_all_languages(key):
    assert set(LINES[key]) == set(LANGS)
    assert len({frozenset(slots_in(text)) for text in LINES[key].values()}) == 1


@pytest.mark.parametrize("key", LINES)
def test_right_script_and_nothing_a_voice_would_trip_on(key):
    hindi = spoken(key, "hi")
    assert DEVANAGARI.search(hindi) and not re.search(r"[A-Za-z]", hindi)
    for lang in ("en", "hinglish"):
        assert re.fullmatch(r"[A-Za-z0-9 ,.?:']+", spoken(key, lang))
    for lang in LANGS:
        assert not re.search(r"[(){}\[\]*#_/&%]", spoken(key, lang))


def test_exact_english_menu_sentence():
    assert ENGLISH_MENU in spoken("opening", "en")
    assert spoken("menu_again", "en") == ENGLISH_MENU


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("key", SPOKEN_MENUS)
def test_menu_keys_are_the_keys_spoken(key, lang):
    said = re.findall(r"\d", re.sub(r"{\w+}", "", LINES[key][lang]))
    assert said == [button for button, _ in MENUS[SPOKEN_MENUS[key]]]


def test_every_question_has_a_menu_entry():
    assert set(MENUS) == set(get_args(Awaiting))
    for awaiting in ("problem", "landmark", "time", "nothing"):
        assert MENUS[awaiting] == []


def test_times_and_appliances():
    assert window_words(14, "hi") == "दोपहर 2 से 4 बजे"
    assert window_words(14, "hinglish") == "dopahar 2 se 4 baje"
    assert slot_words("tomorrow", 14, "en") == "tomorrow, 2 to 4 in the afternoon"
    assert spoken("taken", "en") == "Done. Tomorrow, 4 to 6 in the evening, is yours."
    for lang in LANGS:
        assert all(window_words(window, lang) for window in WINDOWS)
        assert all(appliance_words(appliance, lang) for appliance in APPLIANCES)


def test_safety_names_the_emergency_number():
    assert all("112" in line("safety", lang) for lang in LANGS)


@pytest.mark.parametrize("table", [WRITTEN, MESSAGES, BUTTONS])
def test_written_texts_are_complete_and_never_mention_keys(table):
    for key, texts in table.items():
        assert set(texts) == set(LANGS), key
        assert len({frozenset(slots_in(text)) for text in texts.values()}) == 1, key
        assert DEVANAGARI.search(texts["hi"]) and not DEVANAGARI.search(texts["en"] + texts["hinglish"]), key
        assert not re.search(r"press \d|\b\d (?:dabaiye|दबाइए)", " ".join(texts.values()), re.IGNORECASE), key


def test_written_lines_take_the_same_values_as_the_spoken_ones():
    for key, texts in WRITTEN.items():
        assert slots_in(texts["en"]) <= slots_in(LINES[key]["en"]), key


@pytest.mark.parametrize("lang", LANGS)
def test_every_menu_key_has_a_short_button(lang):
    for menu in MENUS.values():
        for value, label in menu:
            assert 0 < len(button(value, label, lang)["label"]) <= 20  # WhatsApp allows 20 characters


def test_unknown_key_or_missing_slot_raises():
    with pytest.raises(KeyError):
        line("no_such_line", "en")
    with pytest.raises(KeyError):
        line("confirmed", "en")
