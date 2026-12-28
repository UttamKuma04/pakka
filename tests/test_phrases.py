"""The phrase tables and the check on Sarvam's words. No model is called."""

import pytest

from pakka.ai.brain import _lower_choices, apply_time_table, guard
from pakka.ai.phrases import find_danger, find_do_not_call, names_a_time, quote_is_real, time_windows
from pakka.contracts import SecondRead, TurnContext, Understanding


@pytest.mark.parametrize(
    "text",
    [
        "There is a burning smell from the machine",
        "it smells like something is burning",
        "I saw smoke. No, not steam",
        "No, smoke is coming out",
        "it gives an electric shock",
        "there were sparks near the plug",
        "machine se jalne ki smell aa rahi hai",
        "usme se dhuan nikal raha hai",
        "dhuan nahi ruk raha",
        "wire jal raha hai",
        "chhune par current lag raha hai",
        "gas leak ho rahi hai",
        "मशीन से जलने की बदबू आ रही है",
        "धुआं निकल रहा है",
        "धुआँ आ रहा है",
        "छूने पर करंट लगता है",
        "फ्रिज में आग लग गई",
        "चिंगारी निकली",
        "बर्निंग स्मेल आ रही है",
        "the wire melted near the plug",
        "the plug has turned black",
        "प्लग काला पड़ गया",
        "near the fire station, and the wire is on fire",
        "light jal rahi hai aur jalne ki smell aa rahi hai",
        "chhune se jhunjhuni hoti hai",
        "हाथ में झनझनाहट होती है",
        "प्लग पिघल गया है",
        "फ्रिज छूने पर करेंट लग रहा है",
        "करेन्ट लगता है",
        "शार्ट सर्किट हो गया",
        "शॉर्ट सर्किट हो गया",
    ],
)
def test_danger_is_raised(text):
    assert find_danger(text)


@pytest.mark.parametrize(
    "text",
    [
        "There is no smoke",
        "no burning smell, it just does not cool",
        "dhuan nahi hai",
        "current nahi aa raha",
        "करंट नहीं आ रहा",
        "धुआं नहीं है",
        "The wifi is slow and I fired the plumber",
        "aage ka darwaza kharab hai",
        "AC mein gas refill karna hai",
        "fridge thanda nahi kar raha",
        "आगे वाला गेट",
        "the switch board is near the door",
        "black fridge, next to the plug",
        "ice cream is melting in the fridge",
        "प्लग लगा हुआ है",
        "near the fire station",
        "fire brigade office ke paas",
        "near the fire brigade ke saamne wali gali",
        "फायर स्टेशन के पास",
        "fridge ki light jal rahi hai lekin thanda nahi ho raha",
        "फ्रिज की लाइट जल रही है",
        "AC is on full blast but no cooling",
    ],
)
def test_danger_is_not_raised(text):
    assert find_danger(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Do not call me again",
        "please don't call me anymore",
        "Stop calling me",
        "mujhe call mat karna",
        "dobara phone mat kijiye",
        "mujhe dobara call nahi karna",
        "call karna band karo",
        "मुझे फ़ोन मत करना",
        "दोबारा कॉल मत कीजिए",
        "mera number hata do",
        "please do not bother me again",
        "मेरा नंबर हटा दीजिए",
        "call mat kiya karo",
        "do not message me",
        "Stop messaging me",
        "please don't text me again",
        "do not call or message me",
        "unsubscribe",
        "message mat karo",
        "mujhe message mat bhejo",
        "mujhe call mat karo pareshan kar diya hai",
        "call mat karo paise nahi dene mujhe",
        "फोन मत करो पागल कर दिया है",
        "call na karna pareshan ho gaya hoon",
        "call na kar pareshan mat kar",
        "phone na kar payment ho gaya hai",
        "कॉल ना कर पागल हो गया हूं",
        "mujhe call na kiya karo",
        "मुझे कॉल न किया जाए",
        "मुझे मैसेज मत भेजो",
    ],
)
def test_do_not_call(text):
    assert find_do_not_call(text)


def test_stop_alone_counts_only_in_writing():
    assert find_do_not_call("STOP", "whatsapp") and find_do_not_call("stop") is None


@pytest.mark.parametrize(
    "text",
    [
        "don't call me now, I am driving",
        "kal call mat karna, main bahar hoon",
        "please call me before you come",
        "aane se pehle call karna",
        "aane से पहले कॉल करना",
        "I do not want the visit",
        "mera number badal gaya hai",
        "ghar ka number 12 hai",
        "Aapne kabhi phone nahi kiya, haan aa jaiye",
        "aapne dobara call nahi kiya",
        "आपने दोबारा कॉल नहीं किया",
        "aap kabhi call nahi karte",
        "haan aa jaiye, call mat karna, ghanti bajana",
        "Technician ko bolo call mat kare, seedha aa jaye",
        "I'm in a meeting, don't call me",
        "don't message me, just call me",
        "ek minute, call cut mat karna",
        "phone band mat karna",
        "कॉल कट मत करना",
        "फोन बंद मत करना",
        "Sorry main call na kar paya, haan aa jaiye",
        "main call na kar saka",
        "मैं कॉल ना कर सका",
        "main phone na kar paega",
        "maine call na kiya, haan aa jaiye",
        "aapne phone na kiya kyunki number galat tha",
    ],
)
def test_calls_are_still_allowed(text):
    assert find_do_not_call(text) is None


@pytest.mark.parametrize(
    ("text", "windows"),
    [
        ("Come sometime after lunch, maybe", [14, 16]),
        ("lunch ke baad", [14, 16]),
        ("दोपहर के बाद", [14, 16]),
        ("in the morning", [10]),
        ("कल सुबह आ जाइए", [10]),
        ("kal shaam ko aa jao, fridge thanda nahi kar raha", [16]),
        ("शाम को", [16]),
        ("Lunch के बाद आ जाइए शायद.", [14, 16]),  # as Deepgram wrote it in a real call
        ("कल 4 बजे ke baad", [16]),
        ("सुबह AC वाले को भेजो", [10]),
        ("2 to 4 please", [14]),
        ("2-4 works", [14]),
        ("2 se 4", [14]),
        ("do se chaar baje", [14]),
        ("दो से चार", [14]),
        ("२ से ४ बजे", [14]),
        ("between 10 and 12", [10]),
        ("dopahar 2 se 4 baje", [14]),
        ("after 4", [16]),
        ("4 baje ke baad", [16]),
        ("चार बजे के बाद", [16]),
        ("around 3 pm", [14]),
        ("3:30 p.m.", [14]),
        ("saadhe teen baje", [14]),
        ("before 12", [10]),
        ("12 baje se pehle", [10]),
        ("any time after 2", [14, 16]),
        ("subah ya shaam", [10, 16]),
        ("subah nahi, shaam ko", [16]),
        ("raat ko", []),
    ],
)
def test_time_phrases(text, windows):
    assert time_windows(text) == windows


@pytest.mark.parametrize(
    "text",
    [
        "yes",
        "do not call me again",
        "after 2 days",
        "not in the morning",
        "subah se kharab hai",
        "shaam se pehle",
        "2 to 4 ki jagah 4 to 6",
        "it leaks in the evening, come in the morning",
        "Good morning, who is this?",
        "do din baad",
    ],
)
def test_unclear_times_are_left_to_the_model(text):
    assert time_windows(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "I am busy in the morning, please reschedule",
        "Subah main busy hoon, time change karo",
        "I have work until 4, can you come later",
        "I am in office till 5, come after that",
        "दो बजे तक ऑफिस में हूं, उसके बाद आइए",
        "सुबह मैं बिजी हूं",
        "meeting hai 2 baje",
        "i have some work in the morning",
        "I will be at work till 4",
        "I will work till 5",
        "my husband will work till 5",
        "mera husband 5 baje tak work karega",
    ],
)
def test_the_time_they_are_busy_is_not_the_time_they_want(text):
    assert time_windows(text) is None and names_a_time(text)


@pytest.mark.parametrize(
    ("text", "windows"),
    [
        ("subah busy hoon, shaam ko aaiye", [16]),
        ("will 4 to 6 work", [16]),
        ("will 8 pm work", []),
        ("8 pm would work for me", []),
        ("shaam ko work karega", [16]),
        ("raat 8 baje work karega", []),
        ("after work, 5 pm", [16]),
        ("office ke baad, shaam ko", [16]),
    ],
)
def test_a_free_time_after_a_busy_one_counts(text, windows):
    assert time_windows(text) == windows


@pytest.mark.parametrize(
    "line",
    [
        "Ji, aane se pehle call karenge. AC mein kya dikkat hai?",
        "The technician will bring the part. What is wrong with the AC?",
        "It is under warranty. What is wrong with the AC?",
        "जी, पार्ट ले आएंगे। AC में क्या दिक्कत है?",
    ],
)
def test_a_question_carries_no_promise(line):
    assert guard(line, "problem") is None


def test_quotes():
    assert quote_is_real("Fridge, thanda nahi", "mera fridge thanda nahi kar raha")
    assert quote_is_real("फ़्रिज ठंडा नहीं", "मेरा फ्रिज ठंडा नहीं कर रहा")
    assert not quote_is_real("washing machine leaking", "mera fridge thanda nahi kar raha")
    assert not quote_is_real("ठंडी", "ठंडा")
    assert not quote_is_real("", "anything")


@pytest.mark.parametrize(
    ("text", "goal", "expected"),
    [
        ("Okay, got it. Your visit is confirmed.", "ack", "Okay, got it."),
        ("जी, मैं समझ गई।", "ack", "जी, मैं समझ गई।"),
        (
            "Oh, that sounds annoying. Is there a landmark near your home? Thanks!",
            "landmark",
            "Oh, that sounds annoying. Is there a landmark near your home?",
        ),
        ("AC mein kya dikkat aa rahi hai?", "problem", "AC mein kya dikkat aa rahi hai?"),
    ],
)
def test_guard_keeps_safe_words(text, goal, expected):
    assert guard(text, goal) == expected


@pytest.mark.parametrize(
    ("text", "goal"),
    [
        ("We will come at 4", "ack"),
        ("Theek hai, chaar baje", "ack"),
        ("Two to four, noted", "ack"),
        ("See you in the evening", "ack"),
        ("शाम को मिलते हैं", "ack"),
        ("It is free", "ack"),
        ("₹ nahi lagega", "ack"),
        ("कोई चार्ज नहीं", "ack"),
        ("All confirmed", "ack"),
        ("Aapka slot book ho gaya", "ack"),
        ("Cancelled, thank you", "ack"),
        ("जी, पक्का", "ack"),
        ("आपकी विज़िट रद्द है", "ack"),
        ("बुक कर दिया", "ack"),
        ("Don't worry, it is safe", "ack"),
        ("Okay, anything else?", "ack"),
        ("Okay I understand that must be really very hard for you and family", "ack"),
        ("Tell me the landmark", "landmark"),
        ("What is wrong?", "ack"),
        ("Yes, we can.", "ack"),
        ("Ji, theek hai.", "ack"),  # after "can you come at four?" this is a yes
        ("Haan ji, aa jayenge.", "ack"),
        ("Theek hai, technician aa sakte hain.", "ack"),
        ("जी हाँ, ज़रूर।", "ack"),
        ("Okay, the technician comes later.", "ack"),
        ("Yes, we can. What is wrong with the AC?", "problem"),
        ("Zaroor. Ghar ke paas koi landmark?", "landmark"),
        ("", "ack"),
    ],
)
def test_guard_rejects(text, goal):
    assert guard(text, goal) is None


NOTHING_SAID = Understanding(
    language="en",
    visit_intent="none",
    answer="none",
    commitment="none",
    appliance=None,
    problem=None,
    landmark=None,
    time=None,
    question=None,
    danger=None,
    do_not_call=None,
)


def _context(awaiting):
    return TurnContext(
        lang="en",
        awaiting=awaiting,
        question_asked="",
        customer_name="Meena",
        appliance="ac",
        current_slot="tomorrow, 10 to 12",
    )


def test_time_table_is_used_only_when_the_turn_is_about_the_visit_time():
    assert apply_time_table(NOTHING_SAID, "after lunch", _context("time")).time.windows == [14, 16]
    assert apply_time_table(NOTHING_SAID, "it stops in the evening", _context("problem")).time is None


def test_fixed_values_are_read_ignoring_capitals():
    read = _lower_choices('{"outcome": "Cancel", "quote": "Please Cancel"}', SecondRead)
    assert (read.outcome, read.quote) == ("cancel", "Please Cancel")
    assert _lower_choices("not json", SecondRead) is None


@pytest.mark.parametrize("text", ["machine से current लग रहा है", "AC से जलने की बदबू आ रही है", "fridge में gas की बू है"])
def test_danger_in_mixed_script(text):
    assert find_danger(text)


@pytest.mark.parametrize("text", ["current नहीं आ रहा", "smoke नहीं है"])
def test_no_danger_in_mixed_script(text):
    assert find_danger(text) is None


@pytest.mark.parametrize(
    ("line", "lang", "ok"),
    [
        ("Okay, got it.", "en", True),
        ("Good question.", "en", True),
        ("Ji, bataate hain.", "hinglish", True),
        ("जी, बताते हैं।", "hi", True),
        ("जी, समझ गए।", "en", False),
        ("जी, समझ गए।", "hi", True),
        ("Ji, achha.", "hi", False),
        ("Samajh gaya sir.", "hinglish", False),
    ],
)
def test_sarvam_keeps_the_language_and_guesses_nothing(line, lang, ok):
    assert (guard(line, "ack", lang) is not None) == ok


@pytest.mark.parametrize(
    "text",
    [
        "I had to use the fire extinguisher on the AC",
        "we called the fire station",
        "fire brigade ko bulaya hai",
        "near the fridge there is fire",
    ],
)
def test_a_fire_stays_a_fire(text):
    assert find_danger(text)


@pytest.mark.parametrize(
    "text",
    [
        "near the fire brigade",
        "opposite fire brigade",
        "fire brigade road",
        "fire brigade wali gali",
        "fire station ke paas",
        "next to the fire station",
    ],
)
def test_a_fire_station_is_a_landmark(text):
    assert find_danger(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "main busy hoon, mera number hata do",
        "I am busy, remove my number from your list",
        "take me off, I'm busy",
        "unsubscribe me, I'm busy",
        "stop calling me, I'm driving",
        "message mat bhejo aur call karna band karo",
        "don't text me or call me again",
        "Don't message me or call me.",
        "never message me or call me again",
    ],
)
def test_for_good_means_for_good(text):
    assert find_do_not_call(text)


@pytest.mark.parametrize(
    "text",
    [
        "You never call me back, yes please come",
        "Haan confirm hai, aapko dobara call nahi karna padega",
        "mujhe dobara call nahi karna pada",
        "मुझे दोबारा कॉल नहीं करना पड़ा",
        "don't message me, just call me",
        "stop calling me at night",
    ],
)
def test_not_every_no_call_is_a_request(text):
    assert find_do_not_call(text) is None


@pytest.mark.parametrize(
    "text", ["kal subha aana", "kal sawere", "kal dophar", "tomorrow 11:30", "kal din mein nahi hoon", "haan kal 3:30 aa jaiye"]
)
def test_a_time_is_noticed(text):
    assert names_a_time(text)


@pytest.mark.parametrize("text", ["haan kal aa jaiye", "ek minute", "cancel kar do", "yes come tomorrow"])
def test_no_time_is_noticed(text):
    assert not names_a_time(text)
