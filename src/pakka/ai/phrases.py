"""Phrase tables in English, Hinglish and Hindi. Plain code, so they work when every model is down."""

import re
import unicodedata

from pakka.contracts import WINDOWS

CLAUSE_MARKS = re.compile(r"[,.;:!?।\n]+")


def normalise(text: str) -> str:
    """Lower case, no punctuation, one spelling for Hindi letters that are written two ways."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = text.replace("\u093c", "").replace("ँ", "ं")  # nukta; chandrabindu -> bindu
    text = re.sub(r"['’\u200c\u200d]", "", text)
    kept = (str(unicodedata.digit(c)) if c.isdecimal() else c if unicodedata.category(c)[0] in "LM" else " " for c in text)
    return " ".join("".join(kept).split())


def clauses(text: str) -> list[str]:
    return [c for part in CLAUSE_MARKS.split(text) if (c := normalise(part))]


# Speech recognition often mixes scripts in one sentence: "Lunch के बाद". These words are then read in Latin letters.
LATIN = {
    normalise(hindi): latin
    for hindi, latin in zip(
        [
            "के",
            "की",
            "का",
            "से",
            "तक",
            "या",
            "ना",
            "न",
            "मत",
            "नहीं",
            "नही",
            "बाद",
            "पहले",
            "बजाय",
            "जगह",
            "बजे",
            "कल",
            "आज",
            "अभी",
            "सुबह",
            "सवेरे",
            "दोपहर",
            "शाम",
            "रात",
            "लंच",
            "खाने",
            "ऑफिस",
            "टाइम",
            "मॉर्निंग",
            "आफ्टरनून",
            "इवनिंग",
            "कभी",
            "भी",
            "पूरा",
            "दिन",
            "है",
            "रहा",
            "रही",
            "रहे",
            "आ",
            "लग",
            "लगा",
            "लगी",
            "लगता",
            "लगती",
            "मार",
            "मारा",
            "मारता",
            "दे",
            "देता",
            "गैस",
            "लीक",
            "स्मेल",
            "बदबू",
            "बू",
            "महक",
            "गंध",
            "जल",
            "जलने",
            "जली",
            "करंट",
            "झटका",
            "झटके",
            "शॉक",
            "आग",
            "कॉल",
            "फोन",
            "दोबारा",
            "दुबारा",
            "बंद",
        ],
        [
            "ke",
            "ki",
            "ka",
            "se",
            "tak",
            "ya",
            "na",
            "na",
            "mat",
            "nahi",
            "nahi",
            "baad",
            "pehle",
            "bajay",
            "jagah",
            "baje",
            "kal",
            "aaj",
            "abhi",
            "subah",
            "savere",
            "dopahar",
            "shaam",
            "raat",
            "lunch",
            "khane",
            "office",
            "time",
            "morning",
            "afternoon",
            "evening",
            "kabhi",
            "bhi",
            "poora",
            "din",
            "hai",
            "raha",
            "rahi",
            "rahe",
            "aa",
            "lag",
            "laga",
            "lagi",
            "lagta",
            "lagti",
            "maar",
            "maara",
            "maarta",
            "de",
            "deta",
            "gas",
            "leak",
            "smell",
            "badbu",
            "bu",
            "mehak",
            "gandh",
            "jal",
            "jalne",
            "jali",
            "current",
            "jhatka",
            "jhatke",
            "shock",
            "aag",
            "call",
            "phone",
            "dobara",
            "dubara",
            "band",
        ],
        strict=True,
    )
}


def one_script(clause: str) -> str:
    """A clause that mixes both scripts, with its known Hindi words in Latin letters. Any other clause is unchanged."""
    mixed = re.search(r"[a-z]", clause) and re.search(r"[\u0900-\u097f]", clause)
    return " ".join(LATIN.get(w, w) for w in clause.split()) if mixed else clause


def both_readings(text: str) -> list[str]:
    """For warnings: every clause as heard, and again in one script, so neither reading can lose one."""
    heard = clauses(text)
    return heard + [other for c in heard if (other := one_script(c)) != c]


def _table(*phrases: str) -> re.Pattern:
    """Whole words only. Python's \\b breaks on Hindi vowel signs, so words are bounded by spaces."""
    return re.compile(rf"(?<!\S)(?:{'|'.join(phrases)})(?!\S)")


# --- danger -----------------------------------------------------------------------------------------

SMELL = r"(?:smell|badb[ou]o?|boo|bu|mehak|gandh)"
SMELL_HI = r"(?:स्मेल|बदबू|बू|महक|गंध)"
DANGER = _table(
    # English
    rf"(?:burning|burnt|burned|gas|smoky) (?:\S+ )?{SMELL}",
    r"smell(?:s|ing)? (?:of |like )?(?:something |some )?(?:burning|burnt|gas|smoke)",
    r"burning|smok(?:e|ing)|spark(?:s|ing|ed)?|(?:electric )?shocks?|got shocked|short circuit",
    r"(?:on |caught |catching )?fire|flames?|gas (?:is )?leak(?:s|ing|age)?|leaking gas",
    r"explo(?:ded|sion)|blast|tingl(?:es|ing)",
    r"(?:wire|plug|socket|cable|switch|board)s?(?: \S+){0,4} (?:melt(?:ed|ing|s)?|burnt?|turned black|gone black)",
    r"melted (?:\S+ )?(?:wire|plug|socket|cable|switch|board)",
    # Hinglish
    rf"jal(?:ne|i|a|ti)?(?: \S+){{0,2}} {SMELL}|jal (?:rah[aie]|gay[aie]|gai)",
    r"dhu[auw]*a+n?|aag|chin?ga+ri(?:ya+n?)?|jhat?t?k[ae]|shot circuit",
    rf"gas ki {SMELL}|gas leak|jh(?:un|an)jh(?:un|an)\S*",
    r"(?:wire|plug|socket|switch|board|taar)(?: \S+){0,3} (?:pighal|kaal[aie] (?:pad|ho))",
    r"(?:curr?ent|karr?ant|karr?ent) (?:sa )?"
    r"(?:lag|lag[aie]|lagt[aie]|lagne|ma+r|ma+rt?[aie]|aa|aat[aie]|de|det[aie])",
    # Hindi, including English words written in Devanagari
    rf"जल(?:ने|ी|ा|ती)?(?: \S+){{0,2}} {SMELL_HI}|जल (?:रह[ाीे]|गय[ाीे]|गई)|बर्निंग",
    r"धु[ंआएवूँ]+[ांं]*|धूआं|आग|फायर|स्मोक|चि[ंन]गारी|चिनगारी|चिंगारियां|स्पार्क(?:िंग)?|झटक[ाे]|शॉक",
    r"झ[नुंं]+झ[नुं]+\S*|(?:तार|वायर|प्लग|सॉकेट|स्विच|बोर्ड)(?: \S+){0,3} (?:पिघल|काल[ाीे] (?:पड|हो))",
    rf"कर(?:ं|ें|े?न्?)ट|श[ॉाो]र्ट सर्किट|ब्लास्ट|गैस (?:लीक|की {SMELL_HI})",
)
# "Near the fire station" answers our own question about a landmark, and a fridge light that is on is no fire.
# "We called the fire station" is a fire, so words for a place must stand right next to it.
FIRE_HOUSE = r"(?:(?:brigade|ब्रिगेड)(?: (?:station|office|chowk|स्टेशन|ऑफिस|चौक))?|station|office|chowk|स्टेशन|ऑफिस|चौक)"
FIRE_PLACE = re.compile(
    rf"(?:^| )(?:near|opposite|opp|behind|beside|next to|in front of|close to)(?: the| a)? \| {FIRE_HOUSE}(?: |$)"
    rf"|\| {FIRE_HOUSE} (?:(?:ke|के) (?:paas|pass|sa+mne|bagal|pe+che|पास|सामने|बगल|पीछे)|road|lane|gali|wali|building|colony|circle"
    r"|रोड|गली|वाली)(?: |$)"
    r"|^(?:the )?\| (?:station|chowk|स्टेशन|चौक)(?: hai| है)?$"
)
LIGHT_IS_ON = re.compile(r"(?:^| )(?:lights?|bulb|batti|led|लाइट|बल्ब|बत्ती)(?: bhi| to| भी| तो)?$")
NOT_BEFORE = re.compile(r"(?:^| )(?:no|not|without|isnt|never|bina|बिना)(?: any| a)?$")
NAHI = r"(?:nahi+n?|nhi|nai|नहीं|नही)"
NAHI_BEFORE_VERB = re.compile(rf"(?:^| ){NAHI}$")
# "dhuan nahi hai" is a no; "dhuan nahi ruk raha" (the smoke is not stopping) is not.
NOT_AFTER = re.compile(rf"^(?:bhi )?{NAHI}(?:$| (?:h[aeo]\S*|th[aei]|aa|a|nikal|lag|dikh|है|हैं|था|थी|हो|आ|निकल|लग|दिख)(?: |$))")


def find_danger(text: str) -> str | None:
    """The first danger phrase that is not plainly denied. When unsure it is raised."""
    for clause in both_readings(text):
        for m in DANGER.finditer(clause):
            before, after = clause[: m.start()].strip(), clause[m.end() :].strip()
            denied = NOT_BEFORE.search(before) or NOT_AFTER.search(after)
            if m[0].startswith(("jal ", "जल ")):
                denied = denied or NAHI_BEFORE_VERB.search(before)
            if m[0].startswith(("jal rah", "जल रह")):
                denied = denied or LIGHT_IS_ON.search(before)
            if m[0].endswith(("fire", "फायर")):
                denied = denied or FIRE_PLACE.search(f"{before} | {after}".strip())
            if m[0] == "blast":
                denied = denied or before.endswith("full")
            if not denied:
                return m[0]
    return None


# --- do not call ------------------------------------------------------------------------------------

PHONE = r"(?:calls?|phone|fon|contact|कॉल|काल|फोन)"
MESSAGE = r"(?:messages?|msgs?|sms|texts?|whatsapp|मैसेज|मेसेज|एसएमएस|व्हाट्सएप|व्हाट्सऐप)"
DO_HI = r"(?:kar\S*|kij\S*|kiya|kiye|कर\S*|कीजि\S*|किया)"
# A request, never the past: "aapne kabhi phone nahi kiya" is a complaint that nobody called.
REQUEST_HI = r"(?:karna|karo|kare|karen|karein|kariye\S*|kariega|kijiye\S*|kijiega|करना|करो|करे|करें|करिए\S*|करिये|कीजिए\S*|कीजिये)"
SEND_HI = r"(?:bhej\S*|भेज\S*)"
VERBS = r"(?:call|calling|phone|phoning|ring|ringing|contact|contacting|message|messaging|msg|text|texting|whatsapp)"
NOT_YOU = r"(?<!you )(?<!people )(?<!guys )(?<!they )"  # "you never call me back" is a complaint
FOREVER = r"(?:again|ever|anymore|dobara|dubara|phir se|fir se|aage se|kabhi|दोबारा|दुबारा|फिर से|आगे से|कभी)"
# These can only mean "for good".
REMOVE_ME = _table(
    r"(?:remove|delete|block) (?:my|this) number|take (?:me|my number) off|unsubscribe|(?:not|never|dont) (?:bother|disturb) me (?:again|ever|anymore)",
    r"(?:mera |yeh |ye )?number (?:hata|delete|nikal|remove)\S*(?: kar)? (?:do|dijiye|dena|kijiye)",
    r"(?:मेरा |यह |ये )?नंबर (?:हटा|डिलीट|निकाल)\S*(?: कर)? (?:दो|दीजिए|देना)",
)
# "Stop calling me" is for good too, unless they name a time: "stop calling me at night".
STOP_IT = _table(
    r"(?:stop|no more) (?:calls|calling|phoning|messages|messaging|texting|texts)",
    rf"{PHONE} (?:karna|करना) (?:band|बंद) {DO_HI}",
)
NOT_CUT = r"(?!(?:cut|ka+t|band|disconnect|hold|cancel|कट|काट|बंद|डिस्कनेक्ट|होल्ड|कैंसल) )"  # "call cut mat karna": stay on the line
# "Main call na kar paya" (I could not call) and "aapne call na kiya" (you did not call) ask for nothing.
COULD = r"(?:pa+(?:y[aei]\S*|in?|e\S*|o\S*|un\S*|t[aei])?|sak\S*|पा(?:[यईएऊओ]\S*|त[ाेी])?|सक\S*)(?!\S)"
NOT_COULD = rf"(?! (?:kar|कर) {COULD})(?! (?:kiya|किया)(?! (?:kar|kij|ja|कर|कीज|जा)))"
# These often mean "not now".
DO_NOT_CALL = _table(
    rf"(?:do not|dont|{NOT_YOU}never|stop) (?:ever )?(?:{VERBS} (?:(?:me|us) )?(?:or|and|aur|ya) )*{VERBS}"
    r" (?:me|us|here|again|this number|my number|anymore)(?: again| anymore| ever)?",
    rf"(?:{FOREVER} )?{PHONE} (?:{NOT_CUT}\S+ )?(?:mat|मत|(?:na|ना|न){NOT_COULD}) {DO_HI}|mat (?:karo|kariye|kijiye) {PHONE}",
    rf"{MESSAGE} (?:\S+ )?(?:mat|na|मत|ना|न) (?:{DO_HI}|{SEND_HI})|mat (?:karo|kariye|kijiye|bhejo|bhejiye) {MESSAGE}",
    rf"{FOREVER}(?: \S+){{0,2}} (?:{PHONE}|{MESSAGE})(?: bhi| भी)? {NAHI} (?:{REQUEST_HI}|{SEND_HI})(?! pad\S*| पड\S*)",
)
ONLY_FOR_NOW = _table(
    r"now|today|tomorrow|before|after|until|till|during|morning|evening|night|if|unless",
    r"abhi|aaj|kal|subah|sha+m|raat|se pehle|ke baad|agar|अभी|आज|कल|सुबह|शाम|रात|से पहले|के बाद|अगर",
)
FOR_EVER = _table(FOREVER)
# Said anywhere in the turn, these mean "not this time": a model reads such a turn instead.
JUST_THIS_TIME = _table(
    r"busy|meeting|driving|just come|come directly|seedh[ae]|direct|ghanti|bell|knock",
    r"बिजी|व्यस्त|मीटिंग|ड्राइव\S*|सीधे|सीधा|घंटी",
)
CALL_INSTEAD = _table(
    r"(?<!or )(?<!and )(?<!ya )(?<!aur )call me(?! again| anymore| ever)",
    r"(?:call|phone) (?:karo|kar\S*|kij\S*)(?! band| mat)|(?:कॉल|फोन) (?:करो|कर\S*|कीजि\S*)(?! बंद| मत)",
)
OPT_OUT = ("stop", "unsubscribe", "stop please", "please stop")


def find_do_not_call(text: str, channel: str = "call") -> str | None:
    """A request never to be called or messaged. "Don't call me now" is not one, unless they also say "again"."""
    if channel == "whatsapp" and normalise(text) in OPT_OUT:
        return text
    whole = normalise(text)
    for clause in both_readings(text):
        if m := REMOVE_ME.search(clause):
            return m[0]
        for_good, for_now = FOR_EVER.search(clause), ONLY_FOR_NOW.search(clause)
        for m in (*STOP_IT.finditer(clause), *DO_NOT_CALL.finditer(clause)):
            if not for_good and (for_now or (m.re is DO_NOT_CALL and JUST_THIS_TIME.search(whole))):
                continue
            only_messages = not re.search(rf"{PHONE}|phoning|ring|contact", m[0])
            if only_messages and CALL_INSTEAD.search(whole):
                continue  # "don't message me, call me"
            return m[0]
    return None


# --- time of day ------------------------------------------------------------------------------------

NUMBER_WORDS = {
    word: hour
    for hour, words in {
        1: "one ek एक dedh डेढ",
        2: "two do दो dhai ढाई",
        3: "three teen tin तीन",
        4: "four char chaar चार",
        5: "five panch paanch पांच",
        6: "six che chhe chah छह छः छे",
        7: "seven saat सात",
        8: "eight aath आठ",
        9: "nine nau नौ",
        10: "ten das dus दस",
        11: "eleven gyarah gyara ग्यारह",
        12: "twelve barah bara baarah बारह",
    }.items()
    for word in words.split()
}
START = r"(?<!\S)"
# As people really type them: subah, subeh, subha; savere, sawere; dopahar, dopehar, dophar.
SUBAH, SAVERE, DOPAHAR = r"sub(?:[ae]h|ha)", r"sa[vw]er[ea]", r"(?:dop(?:[ae]h|h)|dupah)ar"
NUM = rf"(\d{{1,2}}|{'|'.join(NUMBER_WORDS)})(?: (am|pm))?"
BAJE = r"(?: (?:baje|bje|oclock|o clock|बजे))"
# "after 2 days" and "at one place" are not times of day.
NOT_A_COUNT = (
    r"(?!\S)(?! (?:days?|hours?|minutes?|weeks?|months?|years?|times?|places?|people|of|din|ghante|saal|baar"
    r"|दिन|घंटे|साल|बार))"
)
TIMES = [
    (re.compile(rf"{START}{NUM}{BAJE}? (?:to|se|till|until|से) {NUM}{BAJE}?{NOT_A_COUNT}"), "between"),
    (re.compile(rf"{START}between {NUM}{BAJE}? and {NUM}{BAJE}?{NOT_A_COUNT}"), "between"),
    (re.compile(rf"{START}{NUM}{BAJE}? (?:ke |के )?(?:baad|बाद){NOT_A_COUNT}"), "after"),
    (re.compile(rf"{START}(?:after|past|post) {NUM}{BAJE}?{NOT_A_COUNT}"), "after"),
    (re.compile(rf"{START}{NUM}{BAJE}? (?:se pehle|se pahle|tak|से पहले|तक){NOT_A_COUNT}"), "before"),
    (re.compile(rf"{START}(?:before|by|till|until) {NUM}{BAJE}?{NOT_A_COUNT}"), "before"),
    (re.compile(rf"{START}{NUM}{BAJE}{NOT_A_COUNT}"), "at"),
    (re.compile(rf"{START}(?:around|at|about) {NUM}{NOT_A_COUNT}"), "at"),
    (re.compile(r"(?<!\S)(\d{1,2}) (am|pm)(?!\S)"), "at"),
]
# Tried in this order; matched words are removed, so "after lunch" is not read again as "lunch".
PARTS_OF_DAY = [
    (_table(rf"after lunch|(?:lunch|khane|{DOPAHAR}) ke baad|late afternoon"), [14, 16]),
    (_table(r"(?:लंच|खाने|दोपहर) के बाद|second half|after noon"), [14, 16]),
    (_table(rf"before (?:lunch|noon)|(?:lunch|{DOPAHAR}) se pehle|(?:लंच|दोपहर) से पहले"), [10]),
    (_table(r"first half"), [10, 12]),
    (_table(r"after (?:work|office)|office ke baad|ऑफिस के बाद"), [16]),
    (
        _table(r"any ?time|kabhi bhi|kisi bhi (?:time|samay)|कभी भी|all day|whole day|poora din|पूरा दिन"),
        [10, 12, 14, 16],
    ),
    (_table(rf"(?:early )?morning|{SUBAH}|{SAVERE}|सुबह|सवेरे|मॉर्निंग"), [10]),
    (_table(r"lunch(?: ?time)?|noon|लंच(?: टाइम)?"), [12]),
    (_table(rf"afternoon|{DOPAHAR}|दोपहर|आफ्टरनून"), [12, 14]),
    (_table(r"evening|sha+m|saam|शाम|इवनिंग"), [16]),
    (_table(r"night|tonight|raat|रात"), []),
]
# The table only reads plain statements. "Not", "instead of", "broken since morning" go to the model.
NOT_PLAIN = _table(
    r"no|not|cant|cannot|dont|wont|except|instead|rather|since|every",
    rf"{NAHI}|mat|na|bajay\S*|jagah|मत|ना|न|बजाय|जगह",
    rf"(?:{SUBAH}|{SAVERE}|sha+m|raat|सुबह|सवेरे|शाम|रात) (?:se|tak|से|तक)|(?:{DOPAHAR}|दोपहर) (?:se|tak|से|तक)(?! pehle| पहले)",
    r"(?:before|after|by|till|until) (?:the )?(?:morning|afternoon|evening|night)",
    # The time they are busy is not the time they want.
    r"busy|(?<!after )work|meeting|(?:in|at) (?:the |my )?office|office (?:me|mein|men|hoon|hun|hu)|out|vyast",
    r"बिजी|व्यस्त|मीटिंग|ऑफिस (?:में|हूं|हूँ)",
)
OR = _table(r"or|ya|या")
# Too vague for the table, but enough to know that a time may have been named. "do" (give) and "ek" (a) are too common.
MAYBE_A_TIME = _table(
    r"\d+",
    *(w for w in NUMBER_WORDS if w not in ("one", "ek", "एक", "do", "दो", "che")),
    r"din (?:me|mein|men|ke|ko)|दिन (?:में|के|को)|day ?time",
)


def _hour(word: str, half: str | None) -> int:
    hour = NUMBER_WORDS.get(word) or int(word)
    if half == "am":
        return hour % 12
    return hour + 12 if hour < 8 else hour  # visits run 10 to 6, so a bare 4 is 4 pm


def _fit(kind: str, hours: list[int]) -> list[int]:
    if kind == "at":
        return [w for w in WINDOWS if w <= hours[0] < w + 2]
    start, end = {"between": hours, "after": [hours[0], 18], "before": [10, hours[0]]}[kind]
    inside = [w for w in WINDOWS if w >= start and w + 2 <= end]
    return inside or [w for w in WINDOWS if w < end and w + 2 > start]


# "Will 8 pm work for you?" is about a time that suits, not about a job.
SUITS = _table(
    r"(?<!\bi )(?:will|would|does|can|could|may|might|should)(?: (?!(?:i|be|have|get|finish|leave|come|go) )\S+){0,4}"
    r" work(?! (?:till|until) )",
    r"work for (?:me|you|us)",
    r"(?<!tak )(?<!तक )work (?:karega|karegi|करेगा|करेगी)",
)


def _clause_windows(clause: str) -> list[int] | None:
    rest, found = clause, []
    for pattern, kind in TIMES:
        while m := pattern.search(rest):
            hours = [_hour(word, half) for word, half in zip(m.groups()[::2], m.groups()[1::2])]
            found.append(_fit(kind, hours))
            rest = f"{rest[: m.start()]} | {rest[m.end() :]}"
    for pattern, windows in PARTS_OF_DAY:
        rest, hits = pattern.subn("|", rest)
        found += [windows] * hits
    if not found or NOT_PLAIN.search(SUITS.sub(" ", clause)):
        return None
    if OR.search(clause):
        return sorted({w for windows in found for w in windows})
    both = [w for w in found[0] if all(w in windows for windows in found)]
    return both if both or not any(found) else None


def _time_clauses(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"\b([ap])\.\s?m\b\.?", r"\1m", text)
    text = re.sub(r"(\d)([ap]m)\b", r"\1 \2", text)
    text = re.sub(r"(\d{1,2})[:.]\d{2}", r"\1", text)  # 4:30 is inside the same window as 4
    text = re.sub(r"(\d)\s*[-–—]\s*(\d)", r"\1 to \2", text)
    text = re.sub(r"good (morning|afternoon|evening)|(?:sa+dhe|sawa|साढ़े|साढ़े|सवा) ", " ", text)
    return [one_script(clause) for clause in clauses(text)]


def names_a_time(text: str) -> bool:
    """Any clock time or part of the day, also in words the table cannot read ("not in the morning", "3:30", "din mein")."""
    return any(p.search(clause) for clause in _time_clauses(text) for p in (MAYBE_A_TIME, *(p for p, _ in (*TIMES, *PARTS_OF_DAY))))


def time_windows(text: str) -> list[int] | None:
    """Start hours of the visit windows that fit the words.

    None = no plain time phrase (the model decides). [] = a clear time that no window covers ("raat ko").
    """
    found = [w for clause in _time_clauses(text) if (w := _clause_windows(clause)) is not None]
    return found[0] if found and all(w == found[0] for w in found) else None


# --- quotes -----------------------------------------------------------------------------------------


def quote_is_real(quote: str, text: str) -> bool:
    """At least half the quoted words were really said."""
    words, said = normalise(quote).split(), set(normalise(text).split())
    return bool(words) and sum(w in said for w in words) * 2 >= len(words)
