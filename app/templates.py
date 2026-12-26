from __future__ import annotations

from datetime import date

WEEKDAY = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "hinglish": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "ta": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
}
MONTH = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hinglish": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hi": ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"],
    "ta": ["ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்", "நவம்பர்", "டிசம்பர்"],
}
SLOT = {
    "en": {"morning": "morning (9 am–12 pm)", "afternoon": "afternoon (12–5 pm)", "evening": "evening (5–9 pm)"},
    "hinglish": {"morning": "subah (9–12)", "afternoon": "dopahar (12–5)", "evening": "shaam (5–9)"},
    "hi": {"morning": "सुबह (9–12 बजे)", "afternoon": "दोपहर (12–5 बजे)", "evening": "शाम (5–9 बजे)"},
    "ta": {"morning": "காலை (9–12)", "afternoon": "மதியம் (12–5)", "evening": "மாலை (5–9)"},
}
SLOT_SHORT = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hinglish": {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
}
OR = {"en": "or", "hinglish": "ya", "hi": "या", "ta": "அல்லது"}


def fmt_date(d: date, lang: str) -> str:
    lang = lang if lang in WEEKDAY else "en"
    return f"{WEEKDAY[lang][d.weekday()]} {d.day} {MONTH[lang][d.month - 1]}"


def fmt_slot(slot: str, lang: str, short: bool = False) -> str:
    lang = lang if lang in SLOT else "en"
    return (SLOT_SHORT if short else SLOT)[lang][slot]


def fmt_slots(slots: list[str], lang: str) -> str:
    names = [fmt_slot(s, lang) for s in slots]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + f" {OR.get(lang, 'or')} " + names[-1]


def fmt_days(days: list[date], lang: str) -> str:
    names = [fmt_date(d, lang) for d in days]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + f" {OR.get(lang, 'or')} " + names[-1]


STOP_LINE = {
    "en": "Reply STOP to end messages.",
    "hinglish": "Messages band karne ke liye STOP likhein.",
    "hi": "संदेश बंद करने के लिए STOP लिखें।",
    "ta": "செய்திகளை நிறுத்த STOP என்று பதிலளிக்கவும்.",
}

T: dict[str, dict[str, str]] = {
    "greet": {
        "en": "Hi {name}, this is the delivery assistant for your {brand} order (AWB {awb_short}).",
        "hinglish": "Namaste {name}, main aapke {brand} order (AWB {awb_short}) ka delivery assistant hoon.",
        "hi": "नमस्ते {name}, मैं आपके {brand} ऑर्डर (AWB {awb_short}) का डिलीवरी सहायक हूँ।",
        "ta": "வணக்கம் {name}, உங்கள் {brand} ஆர்டருக்கான (AWB {awb_short}) டெலிவரி உதவியாளர் நான்.",
    },
    "open_not_reachable": {
        "en": "Our courier could not reach you today. Do you still want it, and which day and slot suits you: morning, afternoon or evening?",
        "hinglish": "Aaj courier aap tak nahi pahunch paaya. Kya aapko order abhi bhi chahiye? Kaunsa din aur time theek rahega: subah, dopahar ya shaam?",
        "hi": "आज कूरियर आप तक नहीं पहुँच पाया। क्या आपको ऑर्डर अभी भी चाहिए? कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "ta": "இன்று கூரியர் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. ஆர்டர் இன்னும் வேண்டுமா? எந்த நாள், எந்த நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
    },
    "open_future": {
        "en": "You asked our courier to come later. Which day and slot should we come: morning, afternoon or evening?",
        "hinglish": "Aapne courier ko baad mein aane ko kaha tha. Hum kis din aur kis time aayein: subah, dopahar ya shaam?",
        "hi": "आपने कूरियर को बाद में आने को कहा था। हम किस दिन और किस समय आएँ: सुबह, दोपहर या शाम?",
        "ta": "கூரியரை பிறகு வரச் சொன்னீர்கள். எந்த நாள், எந்த நேரம் வரலாம்: காலை, மதியம் அல்லது மாலை?",
    },
    "open_address": {
        "en": "Our courier could not deliver because {remark}. Please send your house number and street, a landmark and the 6-digit pincode.",
        "hinglish": "Courier delivery nahi kar paaya kyunki {remark}. Kripya ghar ka number aur street, ek landmark aur 6 ankon ka pincode bhejein.",
        "hi": "कूरियर डिलीवरी नहीं कर पाया क्योंकि {remark}। कृपया मकान नंबर और गली, एक लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
        "ta": "{remark}, அதனால் கூரியர் டெலிவரி செய்ய முடியவில்லை. உங்கள் வீட்டு எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம் (landmark), 6 இலக்க பின்கோடு அனுப்பவும்.",
    },
    "open_cod": {
        "en": "Our courier could not deliver because cash (₹{amount}) was not ready. Would you like to pay online instead, or pick a day when cash is ready?",
        "hinglish": "Cash (₹{amount}) ready nahi tha, isliye delivery nahi hui. Kya aap online pay karna chahenge, ya koi din batayein jab cash ready ho?",
        "hi": "नकद (₹{amount}) तैयार नहीं था, इसलिए डिलीवरी नहीं हुई। क्या आप ऑनलाइन भुगतान करना चाहेंगे, या कोई दिन बताएँ जब नकद तैयार हो?",
        "ta": "பணம் (₹{amount}) தயாராக இல்லாததால் டெலிவரி ஆகவில்லை. ஆன்லைனில் செலுத்த விரும்புகிறீர்களா, அல்லது பணம் தயாராக இருக்கும் நாளைச் சொல்கிறீர்களா?",
    },
    "open_refused": {
        "en": "The order was refused at the door. Do you still want this order? If you did not order it, could someone at home have placed it?",
        "hinglish": "Order darwaze par mana kar diya gaya tha. Kya aapko yeh order chahiye? Agar aapne order nahi kiya, kya ghar par kisi aur ne kiya ho sakta hai?",
        "hi": "ऑर्डर दरवाज़े पर लेने से मना कर दिया गया था। क्या आपको यह ऑर्डर चाहिए? अगर आपने ऑर्डर नहीं किया, तो क्या घर में किसी और ने किया हो सकता है?",
        "ta": "ஆர்டர் வாசலில் மறுக்கப்பட்டது. இந்த ஆர்டர் இன்னும் வேண்டுமா? நீங்கள் ஆர்டர் செய்யவில்லை என்றால், வீட்டில் வேறு யாராவது செய்திருக்கலாமா?",
    },
    "ask_slot": {
        "en": "Which slot on {day}: {slots}?",
        "hinglish": "{day} ko kaunsa time: {slots}?",
        "hi": "{day} को कौन सा समय: {slots}?",
        "ta": "{day} அன்று எந்த நேரம்: {slots}?",
    },
    "ask_day": {
        "en": "Which day should we come{slot_part}? We can come on {days}.",
        "hinglish": "Hum kis din aayein{slot_part}? Hum {days} ko aa sakte hain.",
        "hi": "हम किस दिन आएँ{slot_part}? हम {days} को आ सकते हैं।",
        "ta": "எந்த நாள் வரலாம்{slot_part}? நாங்கள் {days} அன்று வர முடியும்.",
    },
    "ask_day_slot": {
        "en": "Great. Which day and slot suits you? We can come on {days}; morning, afternoon or evening.",
        "hinglish": "Theek hai. Kaunsa din aur time theek rahega? Hum {days} ko aa sakte hain; subah, dopahar ya shaam.",
        "hi": "ठीक है। कौन सा दिन और समय ठीक रहेगा? हम {days} को आ सकते हैं; सुबह, दोपहर या शाम।",
        "ta": "சரி. எந்த நாள், எந்த நேரம் வசதி? நாங்கள் {days} அன்று வர முடியும்; காலை, மதியம் அல்லது மாலை.",
    },
    "slot_part": {"en": " for the {slot} slot", "hinglish": " ({slot})", "hi": " ({slot})", "ta": " ({slot})"},
    "why_sunday": {
        "en": "We don't deliver on Sundays.",
        "hinglish": "Sunday ko delivery nahi hoti.",
        "hi": "रविवार को डिलीवरी नहीं होती।",
        "ta": "ஞாயிற்றுக்கிழமை டெலிவரி இல்லை.",
    },
    "why_too_far": {
        "en": "We can only come up to 3 days ahead.",
        "hinglish": "Hum sirf agle 3 din tak aa sakte hain.",
        "hi": "हम केवल अगले 3 दिन तक आ सकते हैं।",
        "ta": "அடுத்த 3 நாட்களுக்குள் மட்டுமே வர முடியும்.",
    },
    "why_past": {
        "en": "That day has already passed.",
        "hinglish": "Woh din nikal chuka hai.",
        "hi": "वह दिन निकल चुका है।",
        "ta": "அந்த நாள் ஏற்கனவே கடந்துவிட்டது.",
    },
    "why_slot_ended": {
        "en": "Today's {slot} slot has already ended.",
        "hinglish": "Aaj ka {slot} slot khatam ho chuka hai.",
        "hi": "आज का {slot} का समय खत्म हो चुका है।",
        "ta": "இன்றைய {slot} நேரம் முடிந்துவிட்டது.",
    },
    "why_day_over": {
        "en": "Today's delivery slots have ended.",
        "hinglish": "Aaj ke saare delivery slot khatam ho chuke hain.",
        "hi": "आज के सभी डिलीवरी समय खत्म हो चुके हैं।",
        "ta": "இன்றைய டெலிவரி நேரங்கள் முடிந்துவிட்டன.",
    },
    "offer_day": {
        "en": "The next day we can come is {day}.",
        "hinglish": "Hum agla {day} ko aa sakte hain.",
        "hi": "हम अगली बार {day} को आ सकते हैं।",
        "ta": "அடுத்து நாங்கள் வரக்கூடிய நாள் {day}.",
    },
    "confirm_reattempt": {
        "en": "Deliver on {day}, {slot}. Reply YES, or tell me what to change.",
        "hinglish": "{day}, {slot} ko delivery karein? YES likhein, ya batayein kya badalna hai.",
        "hi": "{day}, {slot} को डिलीवरी करें? हाँ लिखें, या बताएँ क्या बदलना है।",
        "ta": "{day}, {slot} டெலிவரி செய்யலாமா? ஆம் என்று பதிலளிக்கவும், அல்லது எதை மாற்ற வேண்டும் என்று சொல்லவும்.",
    },
    "confirm_address": {
        "en": "Update the address to: {line1}, landmark {landmark}, {city} {pincode}. Reply YES, or tell me what to change.",
        "hinglish": "Address yeh kar dein: {line1}, landmark {landmark}, {city} {pincode}? YES likhein, ya batayein kya badalna hai.",
        "hi": "पता यह कर दें: {line1}, लैंडमार्क {landmark}, {city} {pincode}? हाँ लिखें, या बताएँ क्या बदलना है।",
        "ta": "முகவரியை இப்படி மாற்றலாமா: {line1}, அடையாளம் {landmark}, {city} {pincode}? ஆம் என்று பதிலளிக்கவும், அல்லது எதை மாற்ற வேண்டும் என்று சொல்லவும்.",
    },
    "confirm_prepaid": {
        "en": "Switch this order to online payment? We will send you a payment link. Reply YES, or tell me what to change.",
        "hinglish": "Is order ko online payment par kar dein? Aapko payment link bheja jayega. YES likhein, ya batayein kya badalna hai.",
        "hi": "इस ऑर्डर को ऑनलाइन भुगतान पर कर दें? आपको भुगतान लिंक भेजा जाएगा। हाँ लिखें, या बताएँ क्या बदलना है।",
        "ta": "இந்த ஆர்டரை ஆன்லைன் கட்டணத்திற்கு மாற்றலாமா? உங்களுக்கு கட்டண லிங்க் அனுப்பப்படும். ஆம் என்று பதிலளிக்கவும், அல்லது எதை மாற்ற வேண்டும் என்று சொல்லவும்.",
    },
    "confirm_rto": {
        "en": "Okay. Shall we return this order to the seller? Reply YES to confirm, or tell me if you want it delivered.",
        "hinglish": "Theek hai. Kya hum yeh order seller ko wapas bhej dein? YES likhein, ya batayein agar delivery chahiye.",
        "hi": "ठीक है। क्या हम यह ऑर्डर विक्रेता को वापस भेज दें? हाँ लिखें, या बताएँ अगर डिलीवरी चाहिए।",
        "ta": "சரி. இந்த ஆர்டரை விற்பனையாளருக்கு திருப்பி அனுப்பலாமா? ஆம் என்று பதிலளிக்கவும், அல்லது டெலிவரி வேண்டுமென்றால் சொல்லவும்.",
    },
    "ask_change": {
        "en": "Okay, what should I change? You can send a new day and slot, or reply with a number:\n1. Deliver on a new day\n2. Change the address\n3. Pay online instead of cash\n4. Return the order",
        "hinglish": "Theek hai, kya badalna hai? Naya din aur time bhejein, ya number likhein:\n1. Naye din delivery\n2. Address badlein\n3. Cash ki jagah online pay\n4. Order wapas bhejein",
        "hi": "ठीक है, क्या बदलना है? नया दिन और समय भेजें, या नंबर लिखें:\n1. नए दिन डिलीवरी\n2. पता बदलें\n3. नकद की जगह ऑनलाइन भुगतान\n4. ऑर्डर वापस भेजें",
        "ta": "சரி, எதை மாற்ற வேண்டும்? புதிய நாள், நேரம் அனுப்பவும், அல்லது எண்ணை அனுப்பவும்:\n1. புதிய நாளில் டெலிவரி\n2. முகவரியை மாற்று\n3. பணத்திற்கு பதில் ஆன்லைனில் செலுத்து\n4. ஆர்டரை திருப்பி அனுப்பு",
    },
    "done_reattempt": {
        "en": "Done. Your delivery is booked for {day}, {slot}. Please keep ₹{amount} ready for the courier.",
        "hinglish": "Ho gaya. Aapki delivery {day}, {slot} ke liye book ho gayi hai. Kripya courier ke liye ₹{amount} ready rakhein.",
        "hi": "हो गया। आपकी डिलीवरी {day}, {slot} के लिए बुक हो गई है। कृपया कूरियर के लिए ₹{amount} तैयार रखें।",
        "ta": "முடிந்தது. உங்கள் டெலிவரி {day}, {slot} பதிவு செய்யப்பட்டது. கூரியருக்கு ₹{amount} தயாராக வைத்திருக்கவும்.",
    },
    "done_reattempt_prepaid": {
        "en": "Done. Your delivery is booked for {day}, {slot}.",
        "hinglish": "Ho gaya. Aapki delivery {day}, {slot} ke liye book ho gayi hai.",
        "hi": "हो गया। आपकी डिलीवरी {day}, {slot} के लिए बुक हो गई है।",
        "ta": "முடிந்தது. உங்கள் டெலிவரி {day}, {slot} பதிவு செய்யப்பட்டது.",
    },
    "done_address": {
        "en": "Done. Your address is updated. We will message you about the next delivery attempt.",
        "hinglish": "Ho gaya. Aapka address update ho gaya hai. Agli delivery ke baare mein hum aapko message karenge.",
        "hi": "हो गया। आपका पता अपडेट हो गया है। अगली डिलीवरी के बारे में हम आपको संदेश भेजेंगे।",
        "ta": "முடிந்தது. உங்கள் முகவரி புதுப்பிக்கப்பட்டது. அடுத்த டெலிவரி பற்றி உங்களுக்குத் தெரிவிப்போம்.",
    },
    "done_prepaid": {
        "en": "Done. Your order is now set to online payment. You will receive the payment link shortly.",
        "hinglish": "Ho gaya. Aapka order ab online payment par hai. Payment link aapko jaldi milega.",
        "hi": "हो गया। आपका ऑर्डर अब ऑनलाइन भुगतान पर है। भुगतान लिंक आपको जल्द मिलेगा।",
        "ta": "முடிந்தது. உங்கள் ஆர்டர் இப்போது ஆன்லைன் கட்டணத்தில் உள்ளது. கட்டண லிங்க் விரைவில் வரும்.",
    },
    "done_rto": {
        "en": "Done. The order will be returned to the seller. Nothing more is needed from you.",
        "hinglish": "Ho gaya. Order seller ko wapas bhej diya jayega. Aapko aur kuch karne ki zaroorat nahi hai.",
        "hi": "हो गया। ऑर्डर विक्रेता को वापस भेज दिया जाएगा। आपको और कुछ करने की ज़रूरत नहीं है।",
        "ta": "முடிந்தது. ஆர்டர் விற்பனையாளருக்கு திருப்பி அனுப்பப்படும். உங்களிடமிருந்து வேறு எதுவும் தேவையில்லை.",
    },
    "pending_write": {
        "en": "Your request is noted, we are confirming it. I will message you here once it is done.",
        "hinglish": "Aapki request note ho gayi hai, hum ise confirm kar rahe hain. Ho jaane par yahin message karunga.",
        "hi": "आपका अनुरोध दर्ज हो गया है, हम इसकी पुष्टि कर रहे हैं। पूरा होने पर मैं यहीं संदेश भेजूँगा।",
        "ta": "உங்கள் கோரிக்கை பதிவு செய்யப்பட்டது, உறுதிசெய்து கொண்டிருக்கிறோம். முடிந்ததும் இங்கே தெரிவிக்கிறேன்.",
    },
    "write_failed": {
        "en": "Sorry, I could not save this change. Our delivery team will contact you here shortly.",
        "hinglish": "Maaf kijiye, yeh badlav save nahi ho paaya. Hamari delivery team jaldi aapse yahin sampark karegi.",
        "hi": "क्षमा करें, यह बदलाव सेव नहीं हो पाया। हमारी डिलीवरी टीम जल्द ही आपसे यहीं संपर्क करेगी।",
        "ta": "மன்னிக்கவும், இந்த மாற்றத்தைச் சேமிக்க முடியவில்லை. எங்கள் டெலிவரி குழு விரைவில் இங்கே தொடர்பு கொள்ளும்.",
    },
    "ask_address_all": {
        "en": "Please send your house number and street, a landmark and the 6-digit pincode.",
        "hinglish": "Kripya ghar ka number aur street, ek landmark aur 6 ankon ka pincode bhejein.",
        "hi": "कृपया मकान नंबर और गली, एक लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
        "ta": "உங்கள் வீட்டு எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம் (landmark), 6 இலக்க பின்கோடு அனுப்பவும்.",
    },
    "ask_line1": {
        "en": "Thanks. Please send your house number and street.",
        "hinglish": "Shukriya. Kripya ghar ka number aur street bhejein.",
        "hi": "धन्यवाद। कृपया मकान नंबर और गली भेजें।",
        "ta": "நன்றி. உங்கள் வீட்டு எண் மற்றும் தெருவை அனுப்பவும்.",
    },
    "ask_landmark": {
        "en": "Thanks. Please send a landmark near your house (for example a shop, temple or ATM).",
        "hinglish": "Shukriya. Ghar ke paas ka ek landmark bhejein (jaise koi dukaan, mandir ya ATM).",
        "hi": "धन्यवाद। घर के पास का कोई लैंडमार्क भेजें (जैसे कोई दुकान, मंदिर या एटीएम)।",
        "ta": "நன்றி. உங்கள் வீட்டருகே உள்ள ஒரு அடையாளத்தை அனுப்பவும் (கடை, கோவில் அல்லது ATM போன்றவை).",
    },
    "ask_pincode": {
        "en": "Thanks. Please send the 6-digit pincode.",
        "hinglish": "Shukriya. Kripya 6 ankon ka pincode bhejein.",
        "hi": "धन्यवाद। कृपया 6 अंकों का पिनकोड भेजें।",
        "ta": "நன்றி. 6 இலக்க பின்கோடு அனுப்பவும்.",
    },
    "pincode_invalid": {
        "en": "{pin} does not look like a valid pincode. Please send the 6-digit pincode.",
        "hinglish": "{pin} sahi pincode nahi lag raha. Kripya 6 ankon ka pincode bhejein.",
        "hi": "{pin} सही पिनकोड नहीं लग रहा। कृपया 6 अंकों का पिनकोड भेजें।",
        "ta": "{pin} சரியான பின்கோடு போல் இல்லை. 6 இலக்க பின்கோடு அனுப்பவும்.",
    },
    "pincode_unserved": {
        "en": "Sorry, we do not deliver to pincode {pin}. Please check it and send the correct pincode.",
        "hinglish": "Maaf kijiye, pincode {pin} par hum delivery nahi karte. Kripya check karke sahi pincode bhejein.",
        "hi": "क्षमा करें, पिनकोड {pin} पर हम डिलीवरी नहीं करते। कृपया जाँच कर सही पिनकोड भेजें।",
        "ta": "மன்னிக்கவும், பின்கோடு {pin}-க்கு டெலிவரி இல்லை. சரிபார்த்து சரியான பின்கோடு அனுப்பவும்.",
    },
    "no_promise": {
        "en": "Sorry, I can't offer that. I can arrange a new delivery on a day that suits you, or return the order. Which would you like?",
        "hinglish": "Maaf kijiye, yeh main nahi de sakta. Main aapki pasand ke din nayi delivery karwa sakta hoon, ya order wapas bhej sakta hoon. Aap kya chahenge?",
        "hi": "क्षमा करें, यह मैं नहीं दे सकता। मैं आपकी पसंद के दिन नई डिलीवरी करवा सकता हूँ, या ऑर्डर वापस भेज सकता हूँ। आप क्या चाहेंगे?",
        "ta": "மன்னிக்கவும், அதை வழங்க முடியாது. உங்களுக்கு வசதியான நாளில் மீண்டும் டெலிவரி செய்யலாம், அல்லது ஆர்டரைத் திருப்பி அனுப்பலாம். எது வேண்டும்?",
    },
    "already_paid": {
        "en": "Thanks for telling me. I am passing this to our delivery team to check, and a person will reply here shortly.",
        "hinglish": "Batane ke liye shukriya. Main yeh hamari delivery team ko check karne ke liye de raha hoon, koi jaldi yahin jawab dega.",
        "hi": "बताने के लिए धन्यवाद। मैं इसे जाँच के लिए हमारी डिलीवरी टीम को दे रहा हूँ, कोई जल्द यहीं जवाब देगा।",
        "ta": "தெரிவித்ததற்கு நன்றி. இதைச் சரிபார்க்க எங்கள் டெலிவரி குழுவிடம் அனுப்புகிறேன், விரைவில் ஒருவர் இங்கே பதிலளிப்பார்.",
    },
    "redirect": {
        "en": "I can only help with your {brand} delivery. {question}",
        "hinglish": "Main sirf aapki {brand} delivery mein madad kar sakta hoon. {question}",
        "hi": "मैं केवल आपकी {brand} डिलीवरी में मदद कर सकता हूँ। {question}",
        "ta": "உங்கள் {brand} டெலிவரிக்கு மட்டுமே என்னால் உதவ முடியும். {question}",
    },
    "polite_close": {
        "en": "Sorry for the trouble. I will stop here. If you need help with this order, reply DESK and a person from our team will reply.",
        "hinglish": "Pareshani ke liye maaf kijiye. Main yahin rukta hoon. Is order mein madad chahiye toh DESK likhein, hamari team se koi jawab dega.",
        "hi": "असुविधा के लिए क्षमा करें। मैं यहीं रुकता हूँ। इस ऑर्डर में मदद चाहिए तो DESK लिखें, हमारी टीम से कोई जवाब देगा।",
        "ta": "சிரமத்திற்கு மன்னிக்கவும். இத்துடன் நிறுத்துகிறேன். இந்த ஆர்டருக்கு உதவி தேவைப்பட்டால் DESK என்று பதிலளிக்கவும், எங்கள் குழுவில் ஒருவர் பதிலளிப்பார்.",
    },
    "opt_out_ack": {
        "en": "Okay. You will not get any more messages from us. Sorry for the trouble.",
        "hinglish": "Theek hai. Aapko hamari taraf se aur message nahi aayenge. Pareshani ke liye maaf kijiye.",
        "hi": "ठीक है। आपको हमारी ओर से और संदेश नहीं आएँगे। असुविधा के लिए क्षमा करें।",
        "ta": "சரி. இனி எங்களிடமிருந்து செய்திகள் வராது. சிரமத்திற்கு மன்னிக்கவும்.",
    },
    "menu": {
        "en": "Sorry, I didn't get that. Please reply with a number:\n1. Deliver on a new day\n2. Change the address\n3. Pay online instead of cash\n4. Return the order",
        "hinglish": "Maaf kijiye, samajh nahi aaya. Kripya number likhein:\n1. Naye din delivery\n2. Address badlein\n3. Cash ki jagah online pay\n4. Order wapas bhejein",
        "hi": "क्षमा करें, समझ नहीं आया। कृपया नंबर लिखें:\n1. नए दिन डिलीवरी\n2. पता बदलें\n3. नकद की जगह ऑनलाइन भुगतान\n4. ऑर्डर वापस भेजें",
        "ta": "மன்னிக்கவும், புரியவில்லை. எண்ணை அனுப்பவும்:\n1. புதிய நாளில் டெலிவரி\n2. முகவரியை மாற்று\n3. பணத்திற்கு பதில் ஆன்லைனில் செலுத்து\n4. ஆர்டரை திருப்பி அனுப்பு",
    },
    "desk_handoff": {
        "en": "I am passing this to our delivery team. A person will reply here shortly.",
        "hinglish": "Main yeh hamari delivery team ko de raha hoon. Koi jaldi yahin jawab dega.",
        "hi": "मैं इसे हमारी डिलीवरी टीम को दे रहा हूँ। कोई जल्द यहीं जवाब देगा।",
        "ta": "இதை எங்கள் டெலிவரி குழுவிடம் அனுப்புகிறேன். விரைவில் ஒருவர் இங்கே பதிலளிப்பார்.",
    },
    "change_after_booking": {
        "en": "Your request is already saved, so I am passing this change to our delivery team. A person will reply here shortly.",
        "hinglish": "Aapki request pehle hi save ho chuki hai, isliye yeh badlav main delivery team ko de raha hoon. Koi jaldi yahin jawab dega.",
        "hi": "आपका अनुरोध पहले ही सेव हो चुका है, इसलिए यह बदलाव मैं डिलीवरी टीम को दे रहा हूँ। कोई जल्द यहीं जवाब देगा।",
        "ta": "உங்கள் கோரிக்கை ஏற்கனவே சேமிக்கப்பட்டது, அதனால் இந்த மாற்றத்தை டெலிவரி குழுவிடம் அனுப்புகிறேன். விரைவில் ஒருவர் இங்கே பதிலளிப்பார்.",
    },
    "closed_ack": {
        "en": "Thank you. Your request is saved. If you need anything else, reply DESK.",
        "hinglish": "Shukriya. Aapki request save hai. Aur kuch chahiye toh DESK likhein.",
        "hi": "धन्यवाद। आपका अनुरोध सेव है। और कुछ चाहिए तो DESK लिखें।",
        "ta": "நன்றி. உங்கள் கோரிக்கை சேமிக்கப்பட்டது. வேறு ஏதாவது தேவைப்பட்டால் DESK என்று பதிலளிக்கவும்.",
    },
    "reminder": {
        "en": "Hi {name}, a quick reminder about your {brand} order. Should we deliver it again? Reply with a day and slot, or tell me what you would like.",
        "hinglish": "Namaste {name}, aapke {brand} order ke baare mein yaad dila rahe hain. Kya hum dobara delivery karein? Din aur time batayein, ya bataiye aap kya chahte hain.",
        "hi": "नमस्ते {name}, आपके {brand} ऑर्डर के बारे में याद दिला रहे हैं। क्या हम दोबारा डिलीवरी करें? दिन और समय बताएँ, या बताइए आप क्या चाहते हैं।",
        "ta": "வணக்கம் {name}, உங்கள் {brand} ஆர்டர் பற்றிய நினைவூட்டல். மீண்டும் டெலிவரி செய்யலாமா? நாள், நேரம் சொல்லவும், அல்லது என்ன வேண்டும் என்று சொல்லவும்.",
    },
    "desk_reply_prefix": {"en": "", "hinglish": "", "hi": "", "ta": ""},
}

REMARK_TEXT = {
    "Pincode mismatch": {
        "en": "the pincode did not match the address", "hinglish": "pincode address se match nahi hua",
        "hi": "पिनकोड पते से मेल नहीं खाया", "ta": "பின்கோடு முகவரியுடன் பொருந்தவில்லை",
    },
    "Address incomplete, house number missing": {
        "en": "the house number was missing", "hinglish": "ghar ka number missing tha",
        "hi": "मकान नंबर नहीं था", "ta": "வீட்டு எண் இல்லை",
    },
    "Could not locate, landmark needed": {
        "en": "they could not find the address", "hinglish": "address mil nahi paaya",
        "hi": "पता नहीं मिल पाया", "ta": "முகவரியைக் கண்டுபிடிக்க முடியவில்லை",
    },
    "_default": {
        "en": "there was a problem with the address", "hinglish": "address mein dikkat thi",
        "hi": "पते में दिक्कत थी", "ta": "முகவரியில் சிக்கல் இருந்தது",
    },
}

PROMISE_WORDS = ["refund", "discount", "free delivery", "free shipping", "cashback", "% off", "coupon",
                 "compensation", "money back", "छूट", "रिफंड", "தள்ளுபடி", "ரீஃபண்ட்", "chhoot"]


def render(key: str, lang: str, **fields) -> str:
    table = T[key]
    text = table.get(lang) or table["en"]
    return text.format(**fields)


def remark_text(remark: str | None, lang: str) -> str:
    entry = REMARK_TEXT.get(remark or "", REMARK_TEXT["_default"])
    return entry.get(lang) or entry["en"]


def stop_line(lang: str) -> str:
    return STOP_LINE.get(lang) or STOP_LINE["en"]


def has_promise(text: str) -> bool:
    t = (text or "").lower()
    return any(w in t for w in PROMISE_WORDS)
