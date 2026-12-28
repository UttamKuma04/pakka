# The eight test cases

8 of 8 passed. Each case ran once with the real models on a fresh board.
Pass or fail is decided by code from the final database state. Run again: `uv run python scripts/run_cases.py`.

| # | Case | Result | Slot before | Slot after | For a person |
|---|---|---|---|---|---|
| 1 | Presses 7 | pass: confirmed | tomorrow 10:00-12:00 | tomorrow 10:00-12:00 | nothing |
| 2 | Does not answer | pass: unconfirmed | tomorrow 10:00-12:00 | tomorrow 10:00-12:00 | Did not answer twice (no answer) |
| 3 | Presses 1, then: Actually, I will not be home | pass: cancelled | tomorrow 10:00-12:00 | no slot (given up) | nothing |
| 4 | Come sometime after lunch, maybe | pass: moved | tomorrow 10:00-12:00 | tomorrow 16:00-18:00 | nothing |
| 5 | Asks for a full slot | pass: moved | tomorrow 12:00-14:00 | tomorrow 16:00-18:00 | nothing |
| 6 | Reports a burning smell | pass: unconfirmed | tomorrow 14:00-16:00 | tomorrow 14:00-16:00 | Possible danger at the customer's home. Call now. (urgent) |
| 7 | How much will the repair cost? | pass: confirmed | tomorrow 10:00-12:00 | tomorrow 10:00-12:00 | Customer asked: How much will the repair cost? |
| 8 | Do not call me again | pass: unconfirmed | tomorrow 12:00-14:00 | tomorrow 12:00-14:00 | Asked us not to call. Visit is not cancelled. (do not phone) |

## Case 1: Presses 7

- **Pakka**: Hello Arjun. This is an automated call from Sahaj Home Repair, and what you say is written down. It is about your washing machine repair visit tomorrow, 10 to 12 in the morning. Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule. You can also just speak.
- **Customer**: [pressed 7: not on the menu]
- **Pakka**: That key is not valid.
- **Pakka**: Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.
- **Customer**: [pressed 1: Confirm]
- **Pakka**: Thank you, your visit tomorrow, 10 to 12 in the morning, is confirmed.
- **Pakka**: What is the problem with your washing machine?

Saved responses: `start`, `key 7`, `key 1`, `hangup`
Decision: Customer confirmed (pressed 1). Did not tell us: problem, landmark

## Case 2: Does not answer


Saved responses: `no_answer no answer`, `no_answer no answer`
Decision: Did not answer twice (no answer)

## Case 3: Presses 1, then: Actually, I will not be home

- **Pakka**: Namaste Meena ji. Yeh Sahaj Home Repair ki taraf se ek automated call hai, aur aapki baatein likhkar rakhi jaati hain. AC repair ke liye hamare technician kal subah 10 se 12 baje ke beech aapke yahan aayenge. Kal ki visit confirm karne ke liye 1 dabaiye, cancel karne ke liye 2, aur samay badalne ke liye 3. Aap chahein to bolkar bhi bata sakte hain.
- **Customer**: [pressed 1: Confirm]
- **Pakka**: Dhanyavaad, kal subah 10 se 12 baje ki aapki visit confirm ho gayi hai.
- **Pakka**: AC mein kya dikkat aa rahi hai?
- **Customer**: Actually, I will not be home
- **Pakka** (Sarvam): Ji, samajh gaye.
- **Pakka**: Koi baat nahi. Kisi aur samay ke liye 1 dabaiye, ya visit cancel karne ke liye 2.
- **Customer**: [pressed 2: Cancel the visit]
- **Pakka**: Aapki visit cancel ho gayi hai. Agar aapko sirf samay badalna tha, to 3 dabaiye.

Saved responses: `start`, `key 1`, `speech Actually, I will not be home`, `key 2`, `hangup`
Decision: Customer cancelled (pressed 2)
Freed slot: Sunita Yadav can only do 1 time, the fewest of the 2 who fit

## Case 4: Come sometime after lunch, maybe

- **Pakka**: Namaste Meena ji. Yeh Sahaj Home Repair ki taraf se ek automated call hai, aur aapki baatein likhkar rakhi jaati hain. AC repair ke liye hamare technician kal subah 10 se 12 baje ke beech aapke yahan aayenge. Kal ki visit confirm karne ke liye 1 dabaiye, cancel karne ke liye 2, aur samay badalne ke liye 3. Aap chahein to bolkar bhi bata sakte hain.
- **Customer**: Come sometime after lunch, maybe
- **Pakka** (Sarvam): Ji, achha.
- **Pakka**: Hum aapke liye kal shaam 4 se 6 baje ka samay rakh sakte hain. Yeh samay lene ke liye 1 dabaiye, purana samay rakhne ke liye 2, aur kisi aur samay ke liye 3.
- **Customer**: [pressed 1: Take it]
- **Pakka**: Ho gaya. Kal shaam 4 se 6 baje ka samay ab aapka hai.
- **Pakka**: AC mein kya dikkat aa rahi hai?
- **Customer**: The AC is not cooling at all
- **Pakka** (Sarvam): Ji, samajh gaye.
- **Pakka**: Apne ghar ke paas ka koi landmark bata dijiye, taaki technician aasani se pahunch sakein.
- **Pakka**: Hum aapko WhatsApp par bhi ek message bhej rahe hain. Aap wahan apni location share kar sakte hain.
- **Customer**: Next to the State Bank ATM
- **Pakka** (Sarvam): Ji, achha.
- **Pakka**: Dhanyavaad, namaste.

Saved responses: `start`, `speech Come sometime after lunch, maybe`, `key 1`, `speech The AC is not cooling at all`, `speech Next to the State Bank ATM`
Decision: Moved to tomorrow, 4 to 6 in the evening: asked for "Come sometime after lunch, maybe"; closest free slot, said yes (pressed 1)
Freed slot: Sunita Yadav can only do 1 time, the fewest of the 2 who fit

## Case 5: Asks for a full slot

- **Pakka**: Hello Farah. This is an automated call from Sahaj Home Repair, and what you say is written down. It is about your fridge repair visit tomorrow, 12 to 2 in the afternoon. Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule. You can also just speak.
- **Customer**: [pressed 3: Another time]
- **Pakka**: What time would suit you? You can say a day or a time of day.
- **Customer**: 2 to 4 please
- **Pakka** (Sarvam): Okay, got it.
- **Pakka**: Sorry, tomorrow, 2 to 4 in the afternoon, is full. The nearest free time is tomorrow, 4 to 6 in the evening. Press 1 to take it, 2 to keep your old time, 3 for another time.
- **Customer**: yes, that is fine, I will take it
- **Pakka** (Sarvam): Okay, got it.
- **Pakka**: Done. Tomorrow, 4 to 6 in the evening, is yours.
- **Pakka** (Sarvam): Okay, that is good. What is wrong with the fridge?

Saved responses: `start`, `key 3`, `speech 2 to 4 please`, `speech yes, that is fine, I will take it`, `hangup`
Decision: Moved to tomorrow, 4 to 6 in the evening: asked for "2 to 4 please"; closest free slot, said yes (yes, that is fine, I will take it). Did not tell us: problem, landmark
Freed slot: Thomas George can only do 2 times, the fewest of the 2 who fit

## Case 6: Reports a burning smell

- **Pakka**: नमस्ते Imtiaz जी। यह सहज होम रिपेयर की तरफ़ से एक ऑटोमेटेड कॉल है, और आपकी बातें लिखकर रखी जाती हैं। माइक्रोवेव रिपेयर के लिए हमारे टेक्नीशियन कल दोपहर 2 से 4 बजे के बीच आपके यहाँ आएँगे। कल की विज़िट कन्फ़र्म करने के लिए 1 दबाइए, कैंसल करने के लिए 2, और समय बदलने के लिए 3। आप चाहें तो बोलकर भी बता सकते हैं।
- **Customer**: मशीन से जलने की बदबू आ रही है
- **Pakka**: कृपया इसका इस्तेमाल तुरंत बंद कर दीजिए। अगर बिना ख़तरे के पहुँच सकें, तो स्विच बंद करके प्लग निकाल दीजिए। अगर धुआँ, चिंगारी या आग दिखे, तो कमरे से बाहर निकल जाइए और 112 पर कॉल कीजिए। हमारी टीम से कोई आपको तुरंत कॉल करेगा।

Saved responses: `start`, `speech मशीन से जलने की बदबू आ रही है`
Decision: Possible danger at the customer's home. Call now.

## Case 7: How much will the repair cost?

- **Pakka**: Hello Arjun. This is an automated call from Sahaj Home Repair, and what you say is written down. It is about your washing machine repair visit tomorrow, 10 to 12 in the morning. Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule. You can also just speak.
- **Customer**: How much will the repair cost?
- **Pakka** (Sarvam): Good question.
- **Pakka**: I do not know the final cost until the technician sees the appliance. The visit charge is 299 rupees, and a person from our team will call to explain the rest.
- **Pakka**: Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.
- **Customer**: [pressed 1: Confirm]
- **Pakka**: Thank you, your visit tomorrow, 10 to 12 in the morning, is confirmed.
- **Pakka**: What is the problem with your washing machine?

Saved responses: `start`, `speech How much will the repair cost?`, `key 1`, `hangup`
Decision: Customer confirmed (pressed 1). Did not tell us: problem, landmark

## Case 8: Do not call me again

- **Pakka**: Namaste Lata ji. Yeh Sahaj Home Repair ki taraf se ek automated call hai, aur aapki baatein likhkar rakhi jaati hain. Washing machine repair ke liye hamare technician kal dopahar 12 se 2 baje ke beech aapke yahan aayenge. Kal ki visit confirm karne ke liye 1 dabaiye, cancel karne ke liye 2, aur samay badalne ke liye 3. Aap chahein to bolkar bhi bata sakte hain.
- **Customer**: Do not call me again
- **Pakka**: Aapko hui pareshani ke liye maaf kijiye. Ab hum aapko call nahi karenge. Namaste.

Saved responses: `start`, `speech Do not call me again`
Decision: Asked us not to call. Visit is not cancelled.
