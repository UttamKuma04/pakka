"""Every fixed sentence code speaks, in English, Hindi and Hinglish. Facts are only ever said from here."""

import re
from typing import Literal

from pakka.contracts import Awaiting, Lang

WINDOW_WORDS: dict[int, dict[Lang, str]] = {
    10: {"en": "10 to 12 in the morning", "hi": "सुबह 10 से 12 बजे", "hinglish": "subah 10 se 12 baje"},
    12: {"en": "12 to 2 in the afternoon", "hi": "दोपहर 12 से 2 बजे", "hinglish": "dopahar 12 se 2 baje"},
    14: {"en": "2 to 4 in the afternoon", "hi": "दोपहर 2 से 4 बजे", "hinglish": "dopahar 2 se 4 baje"},
    16: {"en": "4 to 6 in the evening", "hi": "शाम 4 से 6 बजे", "hinglish": "shaam 4 se 6 baje"},
}
DAY_WORDS: dict[str, dict[Lang, str]] = {
    "tomorrow": {"en": "tomorrow,", "hi": "कल", "hinglish": "kal"},
    "day_after": {"en": "the day after tomorrow,", "hi": "परसों", "hinglish": "parson"},
}
APPLIANCE_WORDS: dict[str, dict[Lang, str]] = {
    "ac": {"en": "AC", "hi": "एसी", "hinglish": "AC"},
    "fridge": {"en": "fridge", "hi": "फ़्रिज", "hinglish": "fridge"},
    "washing_machine": {"en": "washing machine", "hi": "वॉशिंग मशीन", "hinglish": "washing machine"},
    "microwave": {"en": "microwave", "hi": "माइक्रोवेव", "hinglish": "microwave"},
}

# English labels for the buttons on screen.
MENUS: dict[Awaiting, list[tuple[str, str]]] = {
    "menu": [("1", "Confirm"), ("2", "Cancel"), ("3", "Another time")],
    "best_time": [("1", "Yes, still good"), ("2", "Cancel"), ("3", "Another time")],
    "after_cancel": [("3", "Change the time instead")],
    "change_or_cancel": [("1", "Another time"), ("2", "Cancel the visit")],
    "take_slot": [("1", "Take it"), ("2", "Keep my old time"), ("3", "Another time")],
    "take_offer": [("1", "Take it"), ("2", "No thanks")],
    "problem": [],
    "landmark": [],
    "time": [],
    "nothing": [],
}

# Hindi avoids "aapka / aapki {appliance}" because the gender changes with the appliance.
LINES: dict[str, dict[Lang, str]] = {
    "opening": {
        "en": "Hello {name}. This is an automated call from Sahaj Home Repair, and what you say is written down. It is about your "
        "{appliance} repair visit {slot}. "
        "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule. "
        "You can also just speak.",
        "hi": "नमस्ते {name} जी। यह सहज होम रिपेयर की तरफ़ से एक ऑटोमेटेड कॉल है, और आपकी बातें लिखकर रखी जाती हैं। "
        "{appliance} रिपेयर के लिए हमारे टेक्नीशियन {slot} के बीच आपके यहाँ आएँगे। "
        "कल की विज़िट कन्फ़र्म करने के लिए 1 दबाइए, कैंसल करने के लिए 2, और समय बदलने के लिए 3। "
        "आप चाहें तो बोलकर भी बता सकते हैं।",
        "hinglish": "Namaste {name} ji. Yeh Sahaj Home Repair ki taraf se ek automated call hai, aur aapki "
        "baatein likhkar rakhi jaati hain. {appliance} repair ke liye hamare technician {slot} ke beech aapke yahan "
        "aayenge. Kal ki visit confirm karne ke liye 1 dabaiye, cancel karne ke liye 2, aur samay badalne "
        "ke liye 3. Aap chahein to bolkar bhi bata sakte hain.",
    },
    "opening_offer": {
        "en": "Hello {name}. This is an automated call from Sahaj Home Repair, and what you say is written down. You are on our "
        "waiting list for {appliance} repair. A slot has opened: {slot}. "
        "Press 1 to take it, 2 if you do not want it. "
        "You can also just speak.",
        "hi": "नमस्ते {name} जी। यह सहज होम रिपेयर की तरफ़ से एक ऑटोमेटेड कॉल है, और आपकी बातें लिखकर रखी जाती हैं। "
        "{appliance} रिपेयर के लिए आप हमारी वेटिंग लिस्ट में हैं। अब {slot} का समय खाली हुआ है। "
        "यह समय लेने के लिए 1 दबाइए, और नहीं चाहिए तो 2। आप चाहें तो बोलकर भी बता सकते हैं।",
        "hinglish": "Namaste {name} ji. Yeh Sahaj Home Repair ki taraf se ek automated call hai, aur aapki "
        "baatein likhkar rakhi jaati hain. {appliance} repair ke liye aap hamari waiting list mein hain. "
        "Ab {slot} ka samay khaali hua hai. "
        "Yeh samay lene ke liye 1 dabaiye, aur nahi chahiye to 2. "
        "Aap chahein to bolkar bhi bata sakte hain.",
    },
    "opening_again": {
        "en": "Hello {name}. This is an automated call from Sahaj Home Repair about your {appliance} repair visit, "
        "and what you say is written down.",
        "hi": "नमस्ते {name} जी। {appliance} रिपेयर की आपकी विज़िट के बारे में यह सहज होम रिपेयर की तरफ़ से एक ऑटोमेटेड कॉल है, "
        "और आपकी बातें लिखकर रखी जाती हैं।",
        "hinglish": "Namaste {name} ji. {appliance} repair ki aapki visit ke baare mein yeh Sahaj Home Repair ki taraf se ek "
        "automated call hai, aur aapki baatein likhkar rakhi jaati hain.",
    },
    "menu_again": {
        "en": "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.",
        "hi": "कल की विज़िट कन्फ़र्म करने के लिए 1 दबाइए, कैंसल करने के लिए 2, और समय बदलने के लिए 3।",
        "hinglish": "Kal ki visit confirm karne ke liye 1 dabaiye, cancel karne ke liye 2, aur samay badalne ke liye 3.",
    },
    "menu_best_time": {
        "en": "Is {slot}, still the best time for you? Press 1 for yes, 2 to cancel, 3 for another time.",
        "hi": "क्या {slot} का समय अब भी आपके लिए ठीक है? हाँ के लिए 1 दबाइए, कैंसल करने के लिए 2, और किसी और समय के लिए 3।",
        "hinglish": "Kya {slot} ka samay ab bhi aapke liye theek hai? "
        "Haan ke liye 1 dabaiye, cancel karne ke liye 2, aur kisi aur samay ke liye 3.",
    },
    "menu_offer_again": {
        "en": "The free slot is {slot}. Press 1 to take it, 2 if you do not want it.",
        "hi": "{slot} का समय खाली है। यह समय लेने के लिए 1 दबाइए, और नहीं चाहिए तो 2।",
        "hinglish": "{slot} ka samay khaali hai. Yeh samay lene ke liye 1 dabaiye, aur nahi chahiye to 2.",
    },
    "wrong_key": {
        "en": "That key is not valid.",
        "hi": "यह बटन सही नहीं है।",
        "hinglish": "Yeh button sahi nahi hai.",
    },
    "too_many_wrong": {
        "en": "No problem, a person from our team will call you. Thank you. Goodbye.",
        "hi": "कोई बात नहीं, हमारी टीम से कोई आपको कॉल करेगा। धन्यवाद, नमस्ते।",
        "hinglish": "Koi baat nahi, hamari team se koi aapko call karega. Dhanyavaad, namaste.",
    },
    "confirmed": {
        "en": "Thank you, your visit {slot}, is confirmed.",
        "hi": "धन्यवाद, {slot} की आपकी विज़िट कन्फ़र्म हो गई है।",
        "hinglish": "Dhanyavaad, {slot} ki aapki visit confirm ho gayi hai.",
    },
    "cancelled": {
        "en": "Your visit is cancelled. If you meant to change the time, press 3.",
        "hi": "आपकी विज़िट कैंसल हो गई है। अगर आपको सिर्फ़ समय बदलना था, तो 3 दबाइए।",
        "hinglish": "Aapki visit cancel ho gayi hai. Agar aapko sirf samay badalna tha, to 3 dabaiye.",
    },
    "change_or_cancel": {
        "en": "No problem. Press 1 for another time, or 2 to cancel the visit.",
        "hi": "कोई बात नहीं। किसी और समय के लिए 1 दबाइए, या विज़िट कैंसल करने के लिए 2।",
        "hinglish": "Koi baat nahi. Kisi aur samay ke liye 1 dabaiye, ya visit cancel karne ke liye 2.",
    },
    "ask_time": {
        "en": "What time would suit you? You can say a day or a time of day.",
        "hi": "आपके लिए कौन सा समय ठीक रहेगा? आप दिन या समय, कुछ भी बता सकते हैं।",
        "hinglish": "Aapke liye kaun sa samay theek rahega? Aap din ya samay, kuch bhi bata sakte hain.",
    },
    "current_fits": {
        "en": "Your booked time, {slot}, already fits. Press 1 to keep it, 3 for another time.",
        "hi": "आपकी विज़िट पहले से ही {slot} के बीच है, यानी आपके बताए समय पर। यही समय रखने के लिए 1 दबाइए, और किसी और समय के लिए 3।",
        "hinglish": "Aapki visit pehle se hi {slot} ke beech hai, yaani aapke bataye samay par. "
        "Yahi samay rakhne ke liye 1 dabaiye, aur kisi aur samay ke liye 3.",
    },
    "offer_slot": {
        "en": "I can hold {slot}, for you. Press 1 to take it, 2 to keep your old time, 3 for another time.",
        "hi": "हम आपके लिए {slot} का समय रख सकते हैं। यह समय लेने के लिए 1 दबाइए, पुराना समय रखने के लिए 2, और किसी और समय के लिए 3।",
        "hinglish": "Hum aapke liye {slot} ka samay rakh sakte hain. "
        "Yeh samay lene ke liye 1 dabaiye, purana samay rakhne ke liye 2, aur kisi aur samay ke liye 3.",
    },
    "offer_slot_full": {
        "en": "Sorry, {asked}, is full. The nearest free time is {slot}. Press 1 to take it, 2 to keep your old time, 3 for another time.",
        "hi": "माफ़ कीजिए, {asked} का समय भर चुका है। सबसे नज़दीकी खाली समय {slot} का है। "
        "यह समय लेने के लिए 1 दबाइए, पुराना समय रखने के लिए 2, और किसी और समय के लिए 3।",
        "hinglish": "Maaf kijiye, {asked} ka samay bhar chuka hai. Sabse nazdeeki khaali samay {slot} ka "
        "hai. Yeh samay lene ke liye 1 dabaiye, purana samay rakhne ke liye 2, aur kisi aur samay ke liye 3.",
    },
    "firm_yes": {
        "en": "Just to be sure, is {slot}, definite? Press 1 for yes, 2 to keep your old time, 3 for another time.",
        "hi": "बस एक बार पूछ लें, क्या {slot} का समय पक्का है? हाँ के लिए 1 दबाइए, पुराना समय रखने के लिए 2, और किसी और समय के लिए 3।",
        "hinglish": "Bas ek baar pooch lein, kya {slot} ka samay pakka hai? "
        "Haan ke liye 1 dabaiye, purana samay rakhne ke liye 2, aur kisi aur samay ke liye 3.",
    },
    "firm_yes_offer": {
        "en": "Just to be sure, is {slot}, definite? Press 1 for yes, 2 for no.",
        "hi": "बस एक बार पूछ लें, क्या {slot} का समय पक्का है? हाँ के लिए 1 दबाइए, और नहीं के लिए 2।",
        "hinglish": "Bas ek baar pooch lein, kya {slot} ka samay pakka hai? Haan ke liye 1 dabaiye, aur nahi ke liye 2.",
    },
    "firm_confirm": {
        "en": "Just to be sure, is {slot}, definite? Press 1 to confirm, 2 to cancel, 3 for another time.",
        "hi": "बस एक बार पूछ लें, क्या {slot} का समय पक्का है? कन्फ़र्म करने के लिए 1 दबाइए, कैंसल करने के लिए 2, और किसी और समय के लिए 3।",
        "hinglish": "Bas ek baar pooch lein, kya {slot} ka samay pakka hai? "
        "Confirm karne ke liye 1 dabaiye, cancel karne ke liye 2, aur kisi aur samay ke liye 3.",
    },
    "taken": {
        "en": "Done. {slot}, is yours.",
        "hi": "हो गया। {slot} का समय अब आपका है।",
        "hinglish": "Ho gaya. {slot} ka samay ab aapka hai.",
    },
    "kept": {
        "en": "Your visit stays {slot}.",
        "hi": "ठीक है, आपकी विज़िट {slot} ही रहेगी।",
        "hinglish": "Theek hai, aapki visit {slot} hi rahegi.",
    },
    "offer_declined": {
        "en": "No problem. You stay on the waiting list. Goodbye.",
        "hi": "कोई बात नहीं। आपका नाम वेटिंग लिस्ट में बना रहेगा। धन्यवाद, नमस्ते।",
        "hinglish": "Koi baat nahi. Aapka naam waiting list mein bana rahega. Dhanyavaad, namaste.",
    },
    "slot_just_went": {
        "en": "Sorry, that time was just taken.",
        "hi": "माफ़ कीजिए, वह समय अभी-अभी किसी और ने ले लिया।",
        "hinglish": "Maaf kijiye, woh samay abhi abhi kisi aur ne le liya.",
    },
    "no_slots": {
        "en": "I could not find a free time that suits you. A person from our team will call you.",
        "hi": "माफ़ कीजिए, आपके हिसाब का कोई खाली समय नहीं मिला। हमारी टीम से कोई आपको कॉल करेगा।",
        "hinglish": "Maaf kijiye, aapke hisaab ka koi khaali samay nahi mila. Hamari team se koi aapko call karega.",
    },
    "ask_problem": {
        "en": "What is the problem with your {appliance}?",
        "hi": "{appliance} में क्या दिक्कत आ रही है?",
        "hinglish": "{appliance} mein kya dikkat aa rahi hai?",
    },
    "ask_landmark": {
        "en": "Is there a landmark near your home that will help the technician find it?",
        "hi": "अपने घर के पास का कोई लैंडमार्क बता दीजिए, ताकि टेक्नीशियन आसानी से पहुँच सकें।",
        "hinglish": "Apne ghar ke paas ka koi landmark bata dijiye, taaki technician aasani se pahunch sakein.",
    },
    "ask_again": {
        "en": "Sorry, I did not get that.",
        "hi": "माफ़ कीजिए, बात ठीक से समझ नहीं आई।",
        "hinglish": "Maaf kijiye, baat theek se samajh nahi aayi.",
    },
    "goodbye": {
        "en": "Thank you. Goodbye.",
        "hi": "धन्यवाद, नमस्ते।",
        "hinglish": "Dhanyavaad, namaste.",
    },
    "safety": {
        "en": "Please stop using it. If it is safe to reach, switch it off and unplug it. "
        "If you see smoke, sparks or fire, leave the room and call 112. "
        "A person from our team will call you right away.",
        "hi": "कृपया इसका इस्तेमाल तुरंत बंद कर दीजिए। अगर बिना ख़तरे के पहुँच सकें, तो स्विच बंद करके प्लग "
        "निकाल दीजिए। अगर धुआँ, चिंगारी या आग दिखे, तो कमरे से बाहर निकल जाइए और 112 पर कॉल कीजिए। "
        "हमारी टीम से कोई आपको तुरंत कॉल करेगा।",
        "hinglish": "Kripya iska istemaal turant band kar dijiye. Agar bina khatre ke pahunch sakein, "
        "to switch band karke plug nikaal dijiye. "
        "Agar dhuan, chingaari ya aag dikhe, to kamre se baahar nikal jaiye aur 112 par call kijiye. "
        "Hamari team se koi aapko turant call karega.",
    },
    "do_not_call": {
        "en": "Sorry for the trouble. We will not call you again. Goodbye.",
        "hi": "आपको हुई परेशानी के लिए माफ़ कीजिए। अब हम आपको कॉल नहीं करेंगे। नमस्ते।",
        "hinglish": "Aapko hui pareshani ke liye maaf kijiye. Ab hum aapko call nahi karenge. Namaste.",
    },
    "human_will_call": {
        "en": "A person from our team will call you about this. Goodbye.",
        "hi": "इस बारे में हमारी टीम से कोई आपको कॉल करेगा। धन्यवाद, नमस्ते।",
        "hinglish": "Is baare mein hamari team se koi aapko call karega. Dhanyavaad, namaste.",
    },
    "keys_only": {
        "en": "Sorry, I am having trouble understanding speech right now. Please use the keys.",
        "hi": "माफ़ कीजिए, अभी आवाज़ समझने में दिक्कत हो रही है। कृपया फ़ोन के बटन दबाकर जवाब दीजिए।",
        "hinglish": "Maaf kijiye, abhi aawaaz samajhne mein dikkat ho rahi hai. Kripya phone ke button dabakar jawab dijiye.",
    },
    "unclear_end": {
        "en": "Sorry, I could not understand that. A person from our team will call you. Goodbye.",
        "hi": "माफ़ कीजिए, बात ठीक से समझ नहीं आई। हमारी टीम से कोई आपको कॉल करेगा। धन्यवाद, नमस्ते।",
        "hinglish": "Maaf kijiye, baat theek se samajh nahi aayi. Hamari team se koi aapko call karega. Dhanyavaad, namaste.",
    },
    "location_sent": {
        "en": "I am also sending you a WhatsApp message. You can share your location there.",
        "hi": "हम आपको व्हाट्सऐप पर भी एक मैसेज भेज रहे हैं। आप वहाँ अपनी लोकेशन शेयर कर सकते हैं।",
        "hinglish": "Hum aapko WhatsApp par bhi ek message bhej rahe hain. Aap wahan apni location share kar sakte hain.",
    },
    "got_location": {
        "en": "Thank you, we got your location.",
        "hi": "धन्यवाद, आपकी लोकेशन मिल गई।",
        "hinglish": "Dhanyavaad, aapki location mil gayi.",
    },
    "person_here": {
        "en": "One moment please. A person from our team is answering you now.",
        "hi": "एक पल रुकिए। अब हमारी टीम से एक व्यक्ति आपको जवाब दे रहे हैं।",
        "hinglish": "Ek pal rukiye. Ab hamari team se ek vyakti aapko jawab de rahe hain.",
    },
    "closed": {
        "en": "This call is already finished. A person will see your message.",
        "hi": "यह कॉल पूरी हो चुकी है। हमारी टीम से कोई आपका संदेश देख लेगा।",
        "hinglish": "Yeh call poori ho chuki hai. Hamari team se koi aapka message dekh lega.",
    },
}


# The same questions in WhatsApp, where the choices are buttons and nobody has to press a key.
WRITTEN: dict[str, dict[Lang, str]] = {
    "menu_again": {
        "en": "Should the technician come tomorrow as booked?",
        "hi": "क्या टेक्नीशियन कल तय समय पर आएँ?",
        "hinglish": "Kya technician kal tay samay par aayein?",
    },
    "menu_best_time": {
        "en": "Is {slot}, still the best time for you?",
        "hi": "क्या {slot} का समय अब भी आपके लिए ठीक है?",
        "hinglish": "Kya {slot} ka samay ab bhi aapke liye theek hai?",
    },
    "cancelled": {
        "en": "Your visit is cancelled. If you only meant to change the time, tap the button.",
        "hi": "आपकी विज़िट कैंसल हो गई है। अगर आपको सिर्फ़ समय बदलना था, तो नीचे का बटन दबाइए।",
        "hinglish": "Aapki visit cancel ho gayi hai. Agar aapko sirf samay badalna tha, to neeche ka button dabaiye.",
    },
    "change_or_cancel": {
        "en": "No problem. Do you want another time, or should we cancel the visit?",
        "hi": "कोई बात नहीं। आपको कोई और समय चाहिए, या विज़िट कैंसल कर दें?",
        "hinglish": "Koi baat nahi. Aapko koi aur samay chahiye, ya visit cancel kar dein?",
    },
    "current_fits": {
        "en": "Your booked time, {slot}, already fits. Shall we keep it?",
        "hi": "आपकी विज़िट पहले से ही {slot} के बीच है। यही समय रखें?",
        "hinglish": "Aapki visit pehle se hi {slot} ke beech hai. Yahi samay rakhein?",
    },
    "offer_slot": {
        "en": "We can hold {slot}, for you. Does that suit you?",
        "hi": "हम आपके लिए {slot} का समय रख सकते हैं। क्या यह ठीक है?",
        "hinglish": "Hum aapke liye {slot} ka samay rakh sakte hain. Kya yeh theek hai?",
    },
    "offer_slot_full": {
        "en": "Sorry, {asked}, is full. The nearest free time is {slot}. Does that suit you?",
        "hi": "माफ़ कीजिए, {asked} का समय भर चुका है। सबसे नज़दीकी खाली समय {slot} का है। क्या यह ठीक है?",
        "hinglish": "Maaf kijiye, {asked} ka samay bhar chuka hai. Sabse nazdeeki khaali samay {slot} ka hai. Kya yeh theek hai?",
    },
    "firm_yes": {
        "en": "Just to be sure, is {slot}, definite?",
        "hi": "बस एक बार पूछ लें, क्या {slot} का समय पक्का है?",
        "hinglish": "Bas ek baar pooch lein, kya {slot} ka samay pakka hai?",
    },
    "wrong_key": {
        "en": "Please use one of the buttons.",
        "hi": "कृपया नीचे दिए गए बटनों में से एक चुनिए।",
        "hinglish": "Kripya neeche diye gaye buttons mein se ek chuniye.",
    },
    "keys_only": {
        "en": "Sorry, I did not get that. Please use the buttons.",
        "hi": "माफ़ कीजिए, बात समझ नहीं आई। कृपया बटन से जवाब दीजिए।",
        "hinglish": "Maaf kijiye, baat samajh nahi aayi. Kripya button se jawab dijiye.",
    },
    "do_not_call": {
        "en": "Sorry for the trouble. We will not call or message you again.",
        "hi": "आपको हुई परेशानी के लिए माफ़ कीजिए। अब हम आपको कॉल या मैसेज नहीं करेंगे।",
        "hinglish": "Aapko hui pareshani ke liye maaf kijiye. Ab hum aapko call ya message nahi karenge.",
    },
    "goodbye": {"en": "Thank you.", "hi": "धन्यवाद।", "hinglish": "Dhanyavaad."},
    "closed": {
        "en": "Thank you. A person from our team will read this.",
        "hi": "धन्यवाद। हमारी टीम से कोई आपका मैसेज पढ़ लेगा।",
        "hinglish": "Dhanyavaad. Hamari team se koi aapka message padh lega.",
    },
}
WRITTEN["firm_confirm"] = WRITTEN["firm_yes"]

# Messages that Pakka sends by itself, beside a call or after it.
MESSAGES: dict[str, dict[Lang, str]] = {
    "missed_call": {
        "en": "Hello {name}, this is Sahaj Home Repair. We just tried to call you about your {appliance} repair visit {slot}. "
        "Should the technician come as booked?",
        "hi": "नमस्ते {name} जी, यह सहज होम रिपेयर है। {appliance} रिपेयर की आपकी विज़िट के बारे में हमने अभी कॉल किया था। "
        "समय: {slot}। क्या टेक्नीशियन इसी समय आएँ?",
        "hinglish": "Namaste {name} ji, yeh Sahaj Home Repair hai. {appliance} repair ki aapki visit ke baare mein humne abhi "
        "call kiya tha. Samay: {slot}. Kya technician isi samay aayein?",
    },
    "ask_location": {
        "en": "Sahaj Home Repair: share your location here, so the technician finds your home easily. You can also just say a landmark.",
        "hi": "सहज होम रिपेयर: अपनी लोकेशन यहाँ शेयर कीजिए, ताकि टेक्नीशियन आसानी से पहुँच सकें। आप कॉल पर लैंडमार्क भी बता सकते हैं।",
        "hinglish": "Sahaj Home Repair: apni location yahan share kijiye, taaki technician aasani se pahunch sakein. "
        "Aap call par landmark bhi bata sakte hain.",
    },
    "keep": {
        "en": "Confirmed: your {appliance} repair visit is {slot}.",
        "hi": "पक्का हो गया: {appliance} रिपेयर की आपकी विज़िट {slot} के बीच है।",
        "hinglish": "Pakka ho gaya: {appliance} repair ki aapki visit {slot} ke beech hai.",
    },
    "move": {
        "en": "Your {appliance} repair visit has a new time: {slot}.",
        "hi": "{appliance} रिपेयर की आपकी विज़िट का नया समय: {slot}।",
        "hinglish": "{appliance} repair ki aapki visit ka naya samay: {slot}.",
    },
    "take": {
        "en": "Your {appliance} repair visit is booked: {slot}.",
        "hi": "{appliance} रिपेयर की आपकी विज़िट बुक हो गई है: {slot}।",
        "hinglish": "{appliance} repair ki aapki visit book ho gayi hai: {slot}.",
    },
    "cancel": {
        "en": "Your {appliance} repair visit is cancelled. If this is a mistake, please reply here.",
        "hi": "{appliance} रिपेयर की आपकी विज़िट कैंसल हो गई है। अगर यह ग़लती से हुआ है, तो यहीं जवाब दीजिए।",
        "hinglish": "{appliance} repair ki aapki visit cancel ho gayi hai. Agar yeh galti se hua hai, to yahin jawab dijiye.",
    },
}

# What the menu labels say on a customer's WhatsApp buttons.
BUTTONS: dict[str, dict[Lang, str]] = {
    "Confirm": {"en": "Yes, come", "hi": "हाँ, आइए", "hinglish": "Haan, aaiye"},
    "Cancel": {"en": "Cancel", "hi": "कैंसल", "hinglish": "Cancel"},
    "Another time": {"en": "Another time", "hi": "कोई और समय", "hinglish": "Koi aur samay"},
    "Yes, still good": {"en": "Yes, still good", "hi": "हाँ, ठीक है", "hinglish": "Haan, theek hai"},
    "Change the time instead": {"en": "Change the time", "hi": "समय बदलें", "hinglish": "Samay badlein"},
    "Cancel the visit": {"en": "Cancel the visit", "hi": "विज़िट कैंसल करें", "hinglish": "Visit cancel karein"},
    "Take it": {"en": "Yes, that suits me", "hi": "हाँ, ठीक है", "hinglish": "Haan, theek hai"},
    "Keep my old time": {"en": "Keep my old time", "hi": "पुराना समय रखें", "hinglish": "Purana samay rakhein"},
    "No thanks": {"en": "No thanks", "hi": "नहीं चाहिए", "hinglish": "Nahi chahiye"},
    "Something changed": {"en": "Something changed", "hi": "कुछ बदल गया है", "hinglish": "Kuch badal gaya hai"},
}


def button(value: str, label: str, lang: Lang) -> dict:
    return {"value": value, "label": BUTTONS[label][lang]}


def message(key: str, lang: Lang, **slots: str) -> str:
    return MESSAGES[key][lang].format(**slots)


def line(key: str, lang: Lang, *, written: bool = False, **slots: str) -> str:
    """The sentence to say. Slots are ready-made words. An unknown key or a missing slot raises KeyError."""
    text = (WRITTEN if written and key in WRITTEN else LINES)[key][lang].format(**slots)
    # A slot such as "tomorrow, ..." can open a sentence, so capitalise sentence starts.
    return re.sub(r"(^|[.?!] )([a-z])", lambda m: m[1] + m[2].upper(), text)


def window_words(window: int, lang: Lang) -> str:
    return WINDOW_WORDS[window][lang]


def slot_words(label: Literal["tomorrow", "day_after"], window: int, lang: Lang) -> str:
    return f"{DAY_WORDS[label][lang]} {window_words(window, lang)}"


def appliance_words(appliance: str, lang: Lang) -> str:
    return APPLIANCE_WORDS[appliance][lang]
