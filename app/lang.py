from __future__ import annotations

import re

LANGS = ("en", "hinglish", "hi", "ta")

CITY_DEFAULT = {
    "chennai": "ta", "coimbatore": "ta", "madurai": "ta",
    "lucknow": "hi", "patna": "hi", "jaipur": "hi", "kanpur": "hi", "varanasi": "hi",
    "delhi": "hinglish", "new delhi": "hinglish", "mumbai": "hinglish", "pune": "hinglish",
    "gurugram": "hinglish", "noida": "hinglish",
    "bengaluru": "en", "bangalore": "en", "hyderabad": "en",
}

_TAMIL = re.compile(r"[\u0B80-\u0BFF]")
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_LATIN_WORD = re.compile(r"[A-Za-z]+")

HINGLISH_MARKERS = {
    "hai", "hain", "nahi", "nhi", "nahin", "kal", "parso", "parson", "parsoon", "haan", "han", "haa",
    "karo", "kar", "kardo", "bhej", "bhejo", "bhejna", "bhejdo", "chahiye", "chaiye", "chahie", "tha", "thi",
    "mein", "mai", "pe", "aaj", "aj", "bhaiya", "bhai", "theek", "thik", "sahi", "galat", "ghar", "kya",
    "kyun", "kyu", "toh", "lunga", "lungi", "pagal", "baar", "dimaag", "mat", "abhi", "wapas", "jao", "band",
    "subah", "shaam", "sham", "dopahar", "dupahar", "raat", "paisa", "paise", "nakad", "kiya", "kijiye",
    "dijiye", "karna", "hoon", "hu", "mujhe", "maine", "mera", "meri", "ke", "paas", "ka", "ki",
    "ko", "se", "liye", "wala", "batao", "accha", "acha", "achha", "ek", "jeeta", "kaun", "khao",
    "bekaar", "bekar", "aana", "aao", "jaldi", "bolo", "ji", "nai", "kab", "kaise", "kuch", "sakta",
    "sakti", "hoga", "hogi", "dena", "denge", "lena", "chhoot", "chhut", "bilkul", "matlab", "yaar",
    "phir", "pehle", "aur", "lekin", "wahi", "yeh", "woh", "vo", "unko", "humko",
    "tum", "aap", "apna", "apni", "kahan", "yahan", "wahan", "somvar", "mangalvar", "budhvar",
    "guruvar", "shukravar", "shanivar",
}

TANGLISH_MARKERS = {
    "naalai", "nalai", "naalaikku", "naalaiku", "manikku", "mani", "nalaiku", "nalaikku", "marunaal", "marunal", "indru", "inniki",
    "innaiku", "vendam", "venum", "vendum", "sari", "seri", "aama", "aamaa", "illa", "illai", "kaalai",
    "kalai", "madhiyam", "mathiyam", "maalai", "malai", "anuppunga", "vaanga", "vanga", "panam", "enna",
    "saayangalam", "sayangalam", "saayangaalam", "varungal", "varunga", "panren", "pannren", "pannuren",
    "pannunga", "panna", "kattren", "kattuven", "venda", "vendaam", "thirumbi", "anupunga", "romba", "illaiya",
}

EN_MARKERS = {
    "i", "im", "ill", "ive", "don", "doesn", "didn", "won", "can't", "cant", "me", "my", "we", "our", "you", "your",
    "the", "is", "are", "was",
    "am", "be", "will", "can", "could", "would", "should", "please", "pls", "plz", "want", "need", "don't", "dont",
    "do", "not", "have", "has", "it", "this", "that", "to", "at", "on", "in", "for", "of", "and", "but", "or",
    "come", "deliver", "delivery", "send", "tomorrow", "tmrw", "tomorow", "tommorow", "today", "tonight",
    "morning", "mrng", "evening", "evng", "afternoon", "what", "when", "where", "why", "how", "who", "sorry",
    "cancel", "return", "order", "ordered", "then", "next", "after", "before", "day", "time", "fine", "works",
    "good", "great", "thanks", "thank", "anymore", "never", "again", "with", "from", "by", "if", "just",
    "actually", "instead", "change", "make", "get", "give", "call", "home", "there", "here",
}

_BARE = {
    "yes", "y", "ok", "okay", "k", "haan", "han", "ha", "haa", "ji", "stop", "no", "nahi", "sure", "done",
    "thanks", "thank", "you", "ty", "hmm", "hm", "correct", "fine", "right", "yeah", "yep", "sari", "seri",
}


PIN_PREFIX_CITY = {
    "110": "Delhi", "400": "Mumbai", "401": "Mumbai", "411": "Pune", "412": "Pune", "226": "Lucknow",
    "800": "Patna", "801": "Patna", "600": "Chennai", "641": "Coimbatore", "560": "Bengaluru",
    "562": "Bengaluru", "500": "Hyderabad", "501": "Hyderabad", "302": "Jaipur", "303": "Jaipur",
}


def city_for_pincode(pincode: str | None) -> str | None:
    return PIN_PREFIX_CITY.get(str(pincode or "")[:3])


def default_language(preferred: str | None, city: str | None) -> str:
    p = (preferred or "").strip().lower()
    if p in ("hi", "hindi"):
        return "hi"
    if p in ("ta", "tamil"):
        return "ta"
    if p in ("en", "english"):
        return "en"
    if p in ("hinglish", "hi-latn"):
        return "hinglish"
    return CITY_DEFAULT.get((city or "").strip().lower(), "en")


def detect_language(text: str) -> str | None:
    if not text or not text.strip():
        return None
    if _TAMIL.search(text):
        return "ta"
    if _DEVANAGARI.search(text):
        return "hi"
    words = [w.lower() for w in _LATIN_WORD.findall(text)]
    if not words:
        return None
    if all(w in _BARE for w in words):
        return None
    if any(w in TANGLISH_MARKERS for w in words) and not any(w in HINGLISH_MARKERS for w in words):
        return None
    hits = sum(1 for w in words if w in HINGLISH_MARKERS)
    if hits >= 1 and (hits >= 2 or len(words) <= 4 or hits / len(words) >= 0.15):
        return "hinglish"
    if not any(w in EN_MARKERS for w in words):
        return None
    return "en"


def mirror(current: str, text: str) -> str:
    detected = detect_language(text)
    return detected or current
