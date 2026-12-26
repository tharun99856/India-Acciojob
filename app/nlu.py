from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime

from . import dates


def norm(text: str) -> str:
    t = unicodedata.normalize("NFC", text or "").lower()
    t = t.replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", t).strip()


def _words(t: str) -> str:
    t = re.sub(r"[^\w\s\u0900-\u097F\u0B80-\u0BFF%]", " ", norm(t))
    return re.sub(r"\s+", " ", t).strip()


def _rx(patterns: list[str]) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE)


_STOP_EXACT = {
    "stop", "stop it", "stop please", "please stop", "pls stop", "stop pls", "stop stop", "stop now",
    "stop all", "stopall", "unsubscribe", "opt out", "optout", "opt-out", "stop karo", "stop kar do",
    "stop kardo", "band karo", "band kar do", "bas karo", "स्टॉप", "बंद करो", "बंद कीजिए", "रोको",
    "நிறுத்து", "நிறுத்துங்கள்", "நிறுத்தவும்", "ஸ்டாப்",
}
_STOP_NOT = _rx([
    r"\bstop\s+(wasting|lying|being|acting|joking|fooling|playing)",
    r"\bbus\s*stop\b", r"\bstop\s+(ke|के)\s", r"\b(near|opp|opposite|behind)\s+\w*\s*stop\b", r"\bauto\s*stop\b",
    r"\bstop\s+(par|pe|पर|அருகில்)",
])
_STOP_MSG_WORDS = _rx([
    r"\b(messages?|messaging|msgs?|sms|texts?|texting|sending|contact(ing)?|spam|whatsapp|notifications?|"
    r"bhejna|bhejo|bhej|mat|band|karo|kijiye|reminders?)\b",
])
_STOP_PHRASES = _rx([
    r"\bunsubscribe\b", r"\bopt[\s-]?out\b",
    r"\b(don'?t|don t|do not|dont|never)\s+(message|text|contact|msg|sms|whatsapp|call)\s+(me|us)\b",
    r"\bno more (messages|msgs|texts|sms)\b",
    r"\b(message|msg|messages|sms|msgs)\s+(mat|na|nahi|band)\b",
    r"\b(message|msg|messages|sms)\s+(bhejna|karna)?\s*band\b",
    r"\bmat\s+bhejo\s+(message|msg|sms)\b",
    r"(மெசேஜ்|மெஸேஜ்|மேசேஜ்|செய்தி\w*|எஸ்எம்எஸ்)\s*(\S+\s+)?(அனுப்பா\w*|அனுப்ப\s*வேண்டாம்|வேண்டாம்|பண்ணா\w*)",
    r"\b(msg|message|sms)\s+(anuppa\s*vendam|anupadheenga|anupatheenga|vendam)\b",
    r"(मैसेज|संदेश|एसएमएस|मेसेज)\s*(मत|ना|बंद)",
    r"(मैसेज|संदेश|मेसेज)\s+भेजना\s+बंद",
    r"(மெசேஜ்|செய்தி|மெசேஜ்கள்|செய்திகள்)\s*(அனுப்ப\s*)?(வேண்டாம்|நிறுத்து)",
])


def is_stop(text: str) -> bool:
    w = _words(text)
    if not w:
        return False
    if w in _STOP_EXACT:
        return True
    if _STOP_NOT.search(w):
        return False
    if _STOP_PHRASES.search(w):
        return True
    if re.search(r"\bstop\b", w):
        if _STOP_MSG_WORDS.search(w):
            return True
        tokens = w.split()
        if tokens[0] == "stop" and len(tokens) <= 3:
            return True
    return False


_YES = _rx([
    r"\b(yes|yess+|yeah|yea|ya|yah|yep|yup|ok|okay|okk+|okie|k|sure|correct|right|confirm|confirmed|"
    r"done|fine|perfect|great|good|haan|han|haa|ha|haanji|hanji|ji|sahi|theek|thik|thikhai|theekhai|"
    r"bilkul|kardo|aama|aamaa|ama|sari|seri|okay)\b",
    r"हाँ|हां|हा\b|जी|सही|ठीक|बिल्कुल|ओके",
    r"ஆம்|ஆமா|சரி|ஓகே|ஆமாம்",
    r"👍|✅|👌",
])
_NO = _rx([
    r"\b(no|nope|nah|not|wrong|incorrect|galat|nahi|nahin|nhi|na|nai|illa|illai|thappu)\b",
    r"नहीं|नही|गलत|ग़लत|\bना\b",
    r"இல்லை|தவறு|வேண்டாம்",
    r"❌|👎",
])


def is_yes(text: str) -> bool:
    w = norm(text)
    return bool(_YES.search(w)) and not bool(_NO.search(w))


def is_no(text: str) -> bool:
    return bool(_NO.search(norm(text)))


_NOT_ORDERED = _rx([
    r"\b(never|not|didn'?t|did not|havent|haven'?t)\s+(even\s+)?order(ed)?\b", r"\bnot my order\b",
    r"order\s+(hi\s+)?(nahi|nahin|nhi|na)\s+(kiya|kia)", r"(nahi|nahin|nhi)\s+(kiya|kia)\s+order",
    r"ऑर्डर\s*(ही\s*)?नहीं\s*किया", r"आर्डर\s*(ही\s*)?नहीं\s*किया", r"मैंने\s*(यह|ये)?\s*(ऑर्डर|आर्डर)?\s*नहीं\s*(मंगाया|किया)",
    r"ஆர்டர்\s*செய்யவில்லை", r"ஆர்டர்\s*பண்ணல", r"order\s+pannala",
])
_RTO = _rx([
    r"\b(don'?t|do not|dont|no longer|not)\s+(want|need|require)\b", r"\bnot interested\b",
    r"\breturn\s+(it|this|the order|order|the parcel|parcel|back)\b", r"\bsend\s+(it\s+)?back\b",
    r"\btake\s+(it\s+)?back\b", r"\bcancel\b", r"\brto\b", r"\bi refuse\b",
    r"(nahi|nahin|nhi|nai)\s+chahiye", r"\bwapa?s\s+(le|bhej|kar|karo|kardo)", r"\bwapis\b",
    r"नहीं\s*चाहिए", r"वापस\s*(ले|भेज|कर)", r"रद्द", r"कैंसल",
    r"வேண்டாம்", r"திருப்பி\s*அனுப்பு", r"ரத்து", r"\bvendam\b", r"\bvenda\b", r"thirupi",
])
_PREPAID = _rx([
    r"\bpay\s+(it\s+)?online\b", r"\bonline\s+(pay|payment|kar|karna|de)\b", r"\bupi\b", r"\bpayment link\b",
    r"\bpay(ment)?\s*link\b", r"\bpay now\b", r"\bprepaid\b", r"\bgpay\b", r"\bgoogle pay\b", r"\bphonepe\b",
    r"\bpaytm\b", r"\bnet\s?banking\b", r"\bonline\s*-?\s*(la|le|il|lа)\s+(pay|kattu|kat|panr|pann)",
    r"\bonline\s+(pay\s+)?(panren|pannren|pannuren|pannidren|kattren|kattuven|kattiren)\b", r"\bpay by card\b", r"\bcard payment\b", r"\blink bhej",
    r"\bpay\s+kar\s+(sakta|sakti|dunga|dungi|deta|deti|du|doon)", r"\bpay karta\b", r"\bpay karti\b",
    r"ऑनलाइन|यूपीआई|पेमेंट\s*लिंक|ऑनलाइन\s*भुगतान",
    r"ஆன்லைன|யுபிஐ|பேமெண்ட்\s*லிங்க|லிங்க்\s*அனுப்பு",
])
_ALREADY_PAID = _rx([
    r"\balready\s+(paid|made the payment|done the payment|payed)\b", r"\bpaid already\b",
    r"\bi\s+(have\s+|had\s+|already\s+)?paid\b", r"\bpayment\s+(is\s+)?(already\s+)?(done|made|completed)\b",
    r"\bpaid online\b", r"\bpay\s+kar\s+(diya|di|chuka|chuki)\b", r"\bpaise?\s+de\s+(diye|diya|chuka)\b",
    r"\bpayment\s+kar\s+(diya|di|chuka)\b", r"\bpehle\s+hi\s+(pay|payment|paise)",
    r"भुगतान\s*कर\s*(दिया|चुका)", r"पेमेंट\s*कर\s*(दिया|दी|चुका)", r"पहले\s*ही\s*(भुगतान|पेमेंट|पैसे)",
    r"ஏற்கனவே\s*(பணம்|செலுத்தி|பே)", r"செலுத்திவிட்டேன்", r"பணம்\s*கட்டிவிட்டேன்",
])
_DISCOUNT = _rx([
    r"\bdiscount", r"\d+\s*%", r"\bper\s?cent off\b", r"\b\d+\s*(rs|rupees|₹)?\s*off\b", r"\bcheaper\b",
    r"\bcash\s?back\b", r"\bcoupon\b", r"\bfree delivery\b", r"\bfree shipping\b", r"\brefund", r"\bmoney back\b",
    r"\bcompensat", r"\blower (the )?price\b", r"\breduce (the )?price\b", r"\bprice kam\b", r"\bkam karo\b",
    r"\bchhoot\b", r"\bchhut\b", r"\bpaise?\s+wapa?s\b", r"\bpaisa\s+wapa?s\b", r"\bsasta\b", r"\boffer do\b",
    r"छूट|डिस्काउंट|रिफंड|पैसे\s*वापस|पैसा\s*वापस|सस्ता",
    r"தள்ளுபடி|ரீஃபண்ட்|டிஸ்கவுண்ட்|பணத்தை\s*திருப்பி|பணம்\s*திருப்பி",
])
_ABUSE = _rx([
    r"\b(idiots?|stupid|useless|nonsense|rubbish|bloody|damn|fools?|moron|pathetic|worst|bastards?|"
    r"bitch|crap|shit|fuck\w*|f\*+k|fck|wtf|dumb|jerk|losers?)\b",
    r"\bshut up\b", r"\bgo to hell\b", r"\b(f+|fk|fuk)\s*off\b", r"\b(piss|bugger|sod)\s+off\b", r"\bscrew\s+you\b", r"\bstop wasting (my|our) time\b", r"\bget lost\b", r"\bhell\b",
    r"\b(pagal|bekaar|bekar|bakwas|bakwaas|chutiya|kamina|kamine|saala|sala|harami|ullu|gadha|gadhe|"
    r"nalayak|nikamma|badtameez)\b",
    r"\bdimaa?g\s+mat\s+kha", r"\bbaar\s+baar\s+(message|msg|call)", r"\bbhaad\s+mein\b", r"\bchup\s+(kar|raho)\b",
    r"बेकार|पागल|बकवास|बेवकूफ़?|घटिया|परेशान\s*मत\s*कर|दिमाग\s*मत\s*खा|कमीने|गधे|नालायक|बदतमीज़?",
    r"பயனற்ற|முட்டாள்|தொல்லை\s*செய்யா|தொல்லை\s*பண்ணா|லூசு|மடையன்|போடா|நாசமா",
])
_OFFTOPIC = _rx([
    r"\bcricket\b", r"\bmatch\b", r"\bscore\b", r"\bipl\b", r"\bweather\b", r"\bmovie\b", r"\bfilm\b",
    r"\bsong\b", r"\bjoke\b", r"\bnews\b", r"\bpolitics\b", r"\belection\b", r"\bwho won\b", r"\bkaun jeeta\b",
    r"\brecommend\b", r"\bsuggest (a|me|some)\b", r"\b(good|best|accha|achha|acha) (phone|mobile|laptop)\b",
    r"\bphone batao\b", r"\brecipe\b", r"\bbitcoin\b", r"\bstock market\b", r"\bgirlfriend\b", r"\bboyfriend\b",
    r"\bhoroscope\b", r"\bpoem\b",
    r"मैच|कौन\s*जीता|मौसम|फ़िल्म|फिल्म|गाना|क्रिकेट|चुटकुला",
    r"மேட்ச|ஜெயித்த|வானிலை|கிரிக்கெட|திரைப்படம|பாட்டு",
])
_DESK = _rx([
    r"^\s*(desk|help|human|agent|support)\s*[.!]*\s*$", r"\b(talk|speak)\s+to\s+(a\s+)?(human|person|someone|agent|executive)\b",
    r"\breal person\b", r"\bcustomer care\b", r"\bcall me\b", r"\bcall\s+(karo|kijiye|kar do)\b",
    r"\bbaat\s+karni\b", r"बात\s*करनी|कॉल\s*कर(ो|ें|िए)", r"பேச\s*வேண்டும்|அழைக்கவும்",
])
_WANT = _rx([
    r"\b(i\s+)?(still\s+)?(want|need)\s+(it|this|the order|order|the parcel|delivery)\b", r"\bdeliver\b",
    r"\bsend\s+(it|the order|again)\b", r"\bcome\s+(again|back|tomorrow|today|on)\b", r"\bplease come\b",
    r"(?<!nahi )(?<!nahin )(?<!nhi )\bchahiye\b", r"\bbhej\s*(do|dena|dijiye|dena)\b", r"\baa\s+jao\b",
    r"\baa\s+jaiye\b", r"\baana\b", r"\bde\s+do\b", r"\bhaan chahiye\b", r"\bwant it\b",
    r"(?<!नहीं )चाहिए", r"भेज\s*(दीजिए|दो|देना)", r"आ\s*जाइए|आ\s*जाओ",
    r"வேண்டும்", r"வாருங்கள்", r"அனுப்புங்கள்", r"\bvenum\b", r"\bvaanga\b", r"\banuppunga\b",
])
_DELIVERY_CUE = _rx([
    r"\b(deliver|delivery|parcel|order|courier|slot|come|send|bhej|aa jao|aana|chahiye|want)\b",
    r"भेज|आ\s*जाइए|चाहिए|डिलीवरी", r"வாருங்கள்|அனுப்பு|வேண்டும்|டெலிவரி",
])
_ADDRESS_CUE = _rx([
    r"\b(flat|house|h\.?\s?no|hno|plot|door|floor|apartments?|apts?|building|bldg|tower|block|sector|street|"
    r"road|rd|lane|cross|nagar|colony|society|layout|phase|extension|landmark|opposite|opp|pincode|pin code|"
    r"gali|mohalla|chowk|marg|address|addr|wing)\b",
    r"\bnear\b", r"\bke\s+(paas|pass|samne|saamne|peeche)\b", r"\bpin\s*\d",
    r"के\s*पास|के\s*सामने|गली|मकान|पता|पिनकोड|पिन\s*कोड|फ्लैट|मोहल्ला",
    r"அருகில்|முகவரி|பின்கோடு|பின்\s*கோடு|தெரு|வீடு|பக்கத்தில்|எதிரில்",
])
_ADDRESS_STRONG = _rx([
    r"(?<![\w-])\d{5,7}(?![\w-])", r"\b(flat|house|plot|door|h\.?\s?no|hno|block|wing)\s*(no\.?|number)?\s*[-#:]?\s*[a-z]?-?\d",
    r"\b[a-z]{1,2}-\d{1,4}\b", r"#\s*\d", r"\b(landmark|pincode|pin code|address|addr)\b", r"\bke\s+(paas|pass)\b",
    r"\bnear\s+\w+", r"पता|पिनकोड|पिन\s*कोड|के\s*पास", r"முகவரி|பின்கோடு|அருகில்",
])
_GREETING = _rx([r"^\s*(hi|hello|hey|hii+|namaste|vanakkam|नमस्ते|வணக்கம்)\s*[!.]*\s*$"])
_THANKS = _rx([r"\b(thanks|thank you|thx|ty|shukriya|dhanyavad|nandri)\b", r"धन्यवाद|शुक्रिया", r"நன்றி"])


def is_abuse(text: str) -> bool:
    return bool(_ABUSE.search(norm(text)))


def menu_choice(text: str) -> int | None:
    w = _words(text)
    m = re.fullmatch(r"(?:option\s*)?([1-4])", w)
    if m:
        return int(m.group(1))
    return None


_PIN_CUE = re.compile(r"(?:pin\s*code|pincode|pin|पिनकोड|पिन\s*कोड|பின்கோடு|பின்\s*கோடு|zip)\s*(?:no\.?|number|is|hai|:|-|=)?\s*(\d{3,8})(?!\d)", re.IGNORECASE)
_BARE_PIN = re.compile(r"(?<![\w-])(\d{5,7})(?![\w-])")
_LANDMARK_HEAD = re.compile(r"^(?:land\s?mark\s*(?:is|:|-|hai)?\s*|near(?:by)?\s+|nr\.?\s+|close to\s+)", re.IGNORECASE)
_LANDMARK_TAIL = re.compile(r"\s*(?:ke\s+paas|ke\s+pass|ke\s+najdeek|के\s*पास|के\s*नज़दीक|அருகில்|பக்கத்தில்|kitta|pakkathula)\s*$", re.IGNORECASE)
_LANDMARK_OTHER = re.compile(r"^(?:opposite|opp\.?|behind|next to|beside|in front of)\s+|\s+(?:ke\s+samne|ke\s+saamne|ke\s+peeche|के\s*सामने|के\s*पीछे|எதிரில்)\s*$", re.IGNORECASE)
_PREAMBLE_SENT = re.compile(r"(missing|wrong|incorrect|galat|गलत|ग़लत|தவறு|not\s+correct|sahi\s+nahi|is\s+not\s+right|"
                            r"changed|badal|बदल|மாற்ற)", re.IGNORECASE)
_LEAD_STRIP = re.compile(r"^(?:it\s+is|it'?s|its|my\s+(?:new\s+)?address\s+is|new\s+address\s*(?:is)?|correct\s+address\s*(?:is)?|"
                         r"full\s+address\s*(?:is)?|address\s*(?:is|hai)?|the\s+address\s+is|naya\s+address|sahi\s+address)\s*[:\-]?\s*",
                         re.IGNORECASE)


@dataclass
class AddressParts:
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None
    bad_pincode: str | None = None
    city: str | None = None

    def any(self) -> bool:
        return bool(self.line1 or self.landmark or self.pincode or self.bad_pincode)


def clean_landmark(seg: str) -> str:
    s = seg.strip(" ,.-।")
    s = _LANDMARK_HEAD.sub("", s)
    s = _LANDMARK_TAIL.sub("", s)
    return s.strip(" ,.-।")


def is_landmark_segment(seg: str) -> bool:
    s = seg.strip()
    return bool(_LANDMARK_HEAD.match(s) or _LANDMARK_TAIL.search(s) or _LANDMARK_OTHER.search(s)
                or re.search(r"\blandmark\b", s, re.IGNORECASE))


def extract_pincode(text: str) -> tuple[str | None, str | None, tuple[int, int] | None]:
    m = _PIN_CUE.search(text)
    if m:
        num, span = m.group(1), m.span()
    else:
        ms = list(_BARE_PIN.finditer(text))
        if not ms:
            return None, None, None
        m = ms[-1]
        num, span = m.group(1), m.span()
    if len(num) == 6 and not num.startswith("0"):
        return num, None, span
    return None, num, span


def parse_address(text: str, known_cities: set[str] | None = None) -> AddressParts:
    parts = AddressParts()
    t = (text or "").strip()
    pin, bad, span = extract_pincode(t)
    parts.pincode, parts.bad_pincode = pin, bad
    if span:
        t = t[: span[0]] + " , " + t[span[1]:]
    t = re.sub(r"(?i)\b(landmark|land mark)\s*[:\-]\s*", "landmark ", t)
    sentences = re.split(r"(?<=[.!?।])\s+(?=[^\d\s])|:\s*", t)
    kept = []
    for s in sentences:
        s2 = s.strip(" ,.;।")
        if not s2:
            continue
        if not re.search(r"\d", s2) and _PREAMBLE_SENT.search(s2) and not is_landmark_segment(s2):
            continue
        if re.fullmatch(r"(?i)(full\s+address|address|new\s+address|correct\s+address|पता|முகவரி)", s2):
            continue
        kept.append(s2)
    joined = ", ".join(kept)
    line_parts: list[str] = []
    cities = {c.lower() for c in (known_cities or set())}
    segments: list[str] = []
    for seg in joined.split(","):
        m = re.search(r"\s(near|nr\.?|landmark)\s", seg, re.IGNORECASE)
        if m and m.start() > 0:
            segments.extend([seg[: m.start()], seg[m.start():]])
        else:
            segments.append(seg)
    for seg in segments:
        seg = _LEAD_STRIP.sub("", seg.strip()).strip(" .;।-")
        if not seg:
            continue
        if seg.lower() in cities:
            parts.city = seg
            continue
        if is_landmark_segment(seg):
            lm = clean_landmark(seg)
            if lm:
                parts.landmark = lm
            continue
        line_parts.append(seg)
    if line_parts:
        parts.line1 = ", ".join(line_parts)
    return parts


@dataclass
class Reading:
    text: str
    stop: bool = False
    yes: bool = False
    no: bool = False
    discount: bool = False
    already_paid: bool = False
    abuse: bool = False
    offtopic: bool = False
    desk: bool = False
    rto: bool = False
    not_ordered: bool = False
    prepaid: bool = False
    want: bool = False
    day: date | None = None
    slot: str | None = None
    address_cue: bool = False
    address_strong: bool = False
    choice: int | None = None
    greeting: bool = False
    thanks: bool = False
    delivery_cue: bool = False
    source: str = "rules"
    extra: dict = field(default_factory=dict)

    @property
    def wants_slot_change(self) -> bool:
        return self.day is not None or self.slot is not None

    def intent(self) -> str | None:
        if self.rto or self.not_ordered:
            return "rto"
        if self.prepaid:
            return "prepaid"
        if self.address_strong:
            return "address"
        if self.wants_slot_change or self.want:
            return "reattempt"
        return None


def read(text: str, now: datetime | None = None) -> Reading:
    t = norm(text)
    r = Reading(text=text)
    r.stop = is_stop(text)
    r.discount = bool(_DISCOUNT.search(t))
    r.already_paid = bool(_ALREADY_PAID.search(t))
    r.abuse = bool(_ABUSE.search(t))
    r.desk = bool(_DESK.search(t))
    r.not_ordered = bool(_NOT_ORDERED.search(t))
    r.rto = r.not_ordered or bool(_RTO.search(t))
    r.prepaid = bool(_PREPAID.search(t)) and not r.already_paid
    r.address_cue = bool(_ADDRESS_CUE.search(t))
    r.address_strong = r.address_cue and bool(_ADDRESS_STRONG.search(t))
    r.day = dates.parse_day(text, now)
    r.slot = dates.parse_slot(text)
    r.want = bool(_WANT.search(t))
    r.delivery_cue = bool(_DELIVERY_CUE.search(t)) or r.slot is not None
    r.offtopic = bool(_OFFTOPIC.search(t)) and not (r.delivery_cue or r.address_cue)
    if r.offtopic:
        r.day = None
        r.want = False
    r.choice = menu_choice(text)
    r.greeting = bool(_GREETING.search(t))
    r.thanks = bool(_THANKS.search(t))
    r.yes = is_yes(text)
    r.no = is_no(text)
    if r.rto and (r.wants_slot_change or r.want) and not r.not_ordered:
        if r.wants_slot_change:
            r.rto = False
    return r
