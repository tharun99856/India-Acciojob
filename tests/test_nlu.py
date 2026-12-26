from datetime import date

import pytest

from app import dates, nlu
from app.lang import default_language, detect_language
from app.security import mask, mask_strict

SAT = None


@pytest.mark.parametrize("text,expected", [
    ("STOP", True), ("stop", True), ("Stop.", True), ("STOP please", True), ("stop bhejna band karo", True),
    ("unsubscribe", True), ("don't message me again", True), ("message mat bhejo", True), ("मैसेज मत भेजो", True),
    ("மெசேஜ் அனுப்ப வேண்டாம்", True), ("நிறுத்துங்கள்", True), ("बंद करो", True),
    ("Stop wasting my time", False), ("bus stop ke paas", False), ("House 4, near bus stop, 411021", False),
    ("You people are useless idiots, stop wasting my time", False), ("Pagal ho kya, baar baar message kyun", False),
    ("तुम लोग बेकार हो, परेशान मत करो।", False), ("Sorry phone band tha", False),
])
def test_stop(text, expected):
    assert nlu.is_stop(text) is expected


@pytest.mark.parametrize("text,offset", [
    ("day after tomorrow", 2), ("tomorrow", 1), ("tommorow", 1), ("tmrw", 1), ("parso", 2), ("kal", 1), ("aaj", 0),
    ("परसों", 2), ("कल", 1), ("आज", 0), ("நாளை மறுநாள்", 2), ("நாளை", 1), ("நாளைக்கு", 1), ("இன்று", 0),
    ("naalai marunaal", 2), ("nalaiku", 1), ("not tomorrow, day after tomorrow", 2),
])
def test_relative_days(text, offset):
    assert dates.parse_day(text) == date(2026, 12, 26 + offset)


@pytest.mark.parametrize("text,expected", [
    ("Monday", date(2026, 12, 28)), ("tuesday evening", date(2026, 12, 29)), ("somvar", date(2026, 12, 28)),
    ("सोमवार", date(2026, 12, 28)), ("திங்கள்", date(2026, 12, 28)), ("29 Dec", date(2026, 12, 29)),
    ("Dec 29", date(2026, 12, 29)), ("29/12", date(2026, 12, 29)), ("2 Jan", date(2027, 1, 2)),
    ("29 दिसंबर", date(2026, 12, 29)), ("on the 29th", date(2026, 12, 29)),
])
def test_named_days(text, expected):
    assert dates.parse_day(text) == expected


@pytest.mark.parametrize("text,slot", [
    ("morning", "morning"), ("subah", "morning"), ("सुबह", "morning"), ("காலை", "morning"), ("10 am", "morning"),
    ("afternoon", "afternoon"), ("dopahar", "afternoon"), ("दोपहर", "afternoon"), ("மதியம்", "afternoon"),
    ("3pm", "afternoon"), ("evening", "evening"), ("shaam", "evening"), ("शाम", "evening"), ("மாலை", "evening"),
    ("7 pm", "evening"), ("Yes, but evening", "evening"), ("4 baje", "afternoon"),
])
def test_slots(text, slot):
    assert dates.parse_slot(text) == slot


def test_day_rules():
    assert dates.day_problem(date(2026, 12, 27), "morning") == "sunday"
    assert dates.day_problem(date(2026, 12, 26), "morning") == "slot_ended"
    assert dates.day_problem(date(2026, 12, 26), "evening") is None
    assert dates.day_problem(date(2026, 12, 30), "morning") == "too_far"
    assert dates.day_problem(date(2026, 12, 29), "evening") is None
    assert dates.nearest_allowed(date(2026, 12, 27), "morning") == date(2026, 12, 28)
    assert dates.nearest_allowed(date(2027, 1, 2), "morning") == date(2026, 12, 29)


@pytest.mark.parametrize("text,lang", [
    ("Main ghar pe nahi tha, parso subah theek hai", "hinglish"), ("I was travelling, come tomorrow", "en"),
    ("हाँ चाहिए", "hi"), ("ஆம் வேண்டும்", "ta"), ("STOP", None), ("yes", None), ("411021", None), ("👍", None),
    ("Sorry, 411021 hai", "hinglish"), ("Sorry, it is 400021", "en"), ("naalai maalai vaanga", None),
])
def test_language(text, lang):
    assert detect_language(text) == lang


def test_city_defaults():
    assert default_language(None, "Chennai") == "ta"
    assert default_language(None, "Patna") == "hi"
    assert default_language(None, "Pune") == "hinglish"
    assert default_language(None, "Hyderabad") == "en"
    assert default_language("ta", "Delhi") == "ta"


@pytest.mark.parametrize("text,line1,landmark,pin,bad", [
    ("The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038",
     "Flat 302, Shanti Apartments, Sector 21", "SBI ATM", "560038", None),
    ("House no is missing. Full address: B-17, Green Park Extension, landmark SBI ATM, 400021",
     "B-17, Green Park Extension", "SBI ATM", "400021", None),
    ("முகவரி தவறு. B-17, Green Park Extension, Hanuman temple அருகில், பின்கோடு 600020",
     "B-17, Green Park Extension", "Hanuman temple", "600020", None),
    ("पता गलत है। Plot 9, Lane 4, Shivaji Colony, Reliance Fresh के पास, पिनकोड 110016",
     "Plot 9, Lane 4, Shivaji Colony", "Reliance Fresh", "110016", None),
    ("Address galat hai. House 14, 2nd Cross, Kamaraj Nagar, Government school ke paas, pincode 11001",
     "House 14, 2nd Cross, Kamaraj Nagar", "Government school", None, "11001"),
    ("Flat 7 MG Road near City Mall 560001", "Flat 7 MG Road", "City Mall", "560001", None),
])
def test_address(text, line1, landmark, pin, bad):
    p = nlu.parse_address(text)
    assert (p.line1, p.landmark, p.pincode, p.bad_pincode) == (line1, landmark, pin, bad)


@pytest.mark.parametrize("text,intent", [
    ("I never ordered this. Cancel it.", "rto"), ("Nahi chahiye ab, wapas le jao", "rto"),
    ("இனி வேண்டாம், திருப்பி அனுப்புங்கள்.", "rto"), ("UPI link bhej do, abhi pay karta hoon", "prepaid"),
    ("பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?", "prepaid"), ("kal nahi, parso bhej do", "reattempt"),
    ("Aaj match kaun jeeta?", None), ("Can you recommend a good phone?", None),
])
def test_intents(text, intent):
    assert nlu.read(text).intent() == intent


def test_masking():
    assert mask("call 9876543210 or +91 98765 43210, Kavya", ["Kavya Sharma"]) == "call [PHONE] or [PHONE], [NAME]"
    assert "560038" not in mask("pincode 560038")
    assert mask_strict("flat 22") == "flat ##"
