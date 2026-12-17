"""Deterministic multilingual IT ticket categorization, priority assignment, and channel routing."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

CATEGORIES: Tuple[str, ...] = ("Password", "Network", "Software", "Billing", "Other")
PRIORITIES: Tuple[str, ...] = ("High", "Medium", "Low")

SUPPORTED_LANGUAGES: Tuple[Dict[str, str], ...] = (
    {"code": "en", "name": "English", "native_name": "English", "dir": "ltr"},
    {"code": "hi", "name": "Hindi", "native_name": "हिन्दी", "dir": "ltr"},
    {"code": "kn", "name": "Kannada", "native_name": "ಕನ್ನಡ", "dir": "ltr"},
    {"code": "ur", "name": "Urdu", "native_name": "اردو", "dir": "rtl"},
)
VALID_LANGUAGE_CODES = {lang["code"] for lang in SUPPORTED_LANGUAGES}

CHANNEL_MAP: Dict[str, str] = {
    "Network": "network-ops",
    "Password": "access-password",
    "Billing": "billing-software",
    "Software": "billing-software",
    "Other": "it-help",
}

CHANNELS: Tuple[Dict[str, str], ...] = (
    {
        "id": "it-help",
        "name": "it-help",
        "description": "General IT support and issue intake",
    },
    {
        "id": "network-ops",
        "name": "network-ops",
        "description": "Network-related issues and outages",
    },
    {
        "id": "access-password",
        "name": "access-password",
        "description": "Password and account access issues",
    },
    {
        "id": "billing-software",
        "name": "billing-software",
        "description": "Billing and software-related issues",
    },
)

# Precedence order for tie-breaking when multiple categories score equally.
CATEGORY_PRECEDENCE: Tuple[str, ...] = ("Password", "Network", "Billing", "Software", "Other")

# Weighted keyword phrases per category for English (base rules).
CATEGORY_RULES: Dict[str, Tuple[Tuple[str, int], ...]] = {
    "Password": (
        ("account locked", 4),
        ("locked out", 4),
        ("password reset", 4),
        ("forgot password", 4),
        ("cannot login", 3),
        ("can't login", 3),
        ("cannot log in", 3),
        ("can't log in", 3),
        ("access denied", 3),
        ("password", 3),
        ("authentication", 3),
        ("login", 2),
        ("log in", 2),
        ("sign in", 2),
        ("signin", 2),
        ("reset", 2),
        ("mfa", 2),
        ("2fa", 2),
        ("sso", 2),
        ("credentials", 2),
        ("passcode", 2),
        ("unlock", 2),
        ("auth", 2),
    ),
    "Network": (
        ("entire network down", 4),
        ("network down", 4),
        ("network outage", 4),
        ("wi-fi", 3),
        ("wifi", 3),
        ("vpn", 3),
        ("connectivity", 3),
        ("internet", 3),
        ("router", 3),
        ("network", 3),
        ("ethernet", 3),
        ("firewall", 3),
        ("packet loss", 3),
        ("connection", 2),
        ("dns", 2),
        ("bandwidth", 2),
        ("latency", 2),
        ("proxy", 2),
        ("switch", 2),
        ("lan", 2),
        ("wan", 2),
    ),
    "Billing": (
        ("credit card", 3),
        ("purchase order", 3),
        ("billing", 3),
        ("invoice", 3),
        ("payment", 3),
        ("subscription", 3),
        ("overcharge", 3),
        ("refund", 3),
        ("charge", 2),
        ("charged", 2),
        ("receipt", 2),
        ("renewal", 2),
        ("expense", 2),
    ),
    "Software": (
        ("app crash", 4),
        ("keeps crashing", 4),
        ("application", 3),
        ("software", 3),
        ("installation", 3),
        ("install", 2),
        ("update", 2),
        ("error", 2),
        ("crash", 3),
        ("crashes", 3),
        ("crashing", 3),
        ("bug", 2),
        ("freeze", 2),
        ("freezing", 2),
        ("driver", 2),
        ("plugin", 2),
        ("desktop", 2),
        ("outlook", 2),
        ("excel", 2),
        ("teams", 2),
        ("slack", 2),
        ("jira", 2),
        ("zoom", 2),
        ("figma", 2),
        ("browser", 2),
        ("app", 2),
    ),
}

HIGH_PRIORITY_KEYWORDS: Tuple[str, ...] = (
    "outage",
    "critical",
    "critical failure",
    "entire network down",
    "network down",
    "system-wide",
    "system wide",
    "business disruption",
    "production down",
    "urgent",
    "security breach",
    "security incident",
    "unauthorized access",
    "breach",
    "compromised",
    "ransomware",
    "phishing",
    "all users",
    "everyone",
    "company-wide",
    "company wide",
    "completely down",
    "emergency",
    "sev1",
    "p1",
    "data loss",
)

MEDIUM_PRIORITY_KEYWORDS: Tuple[str, ...] = (
    "repeated",
    "repeatedly",
    "intermittent",
    "intermittently",
    "recurring",
    "keeps dropping",
    "dropping",
    "keeps crashing",
    "crashing",
    "crashes",
    "crash",
    "degraded",
    "unstable",
    "slow",
    "timeout",
    "disconnecting",
    "error",
    "errors",
    "failing",
    "failed",
    "unable to",
    "cannot",
    "can't",
    "blocked",
    "not working",
    "stuck",
    "frozen",
    "freeze",
    "account locked",
    "locked out",
    "locked",
    "duplicate charge",
    "overcharge",
)

# Multilingual deterministic keyword mappings (native script + common Romanized terms).
MULTILINGUAL_CATEGORY_RULES: Dict[str, Dict[str, Tuple[Tuple[str, int], ...]]] = {
    "hi": {
        "Password": (
            ("खाता लॉक", 4),
            ("अकाउंट लॉक", 4),
            ("पासवर्ड रीसेट", 4),
            ("पासवर्ड भूल", 4),
            ("लॉगिन नहीं", 3),
            ("साइन इन नहीं", 3),
            ("पहुंच अस्वीकृत", 3),
            ("एक्सेस डिनाइड", 3),
            ("पासवर्ड", 3),
            ("प्रमाणीकरण", 3),
            ("लॉगिन", 2),
            ("लॉग इन", 2),
            ("साइन इन", 2),
            ("रीसेट", 2),
            ("अनलॉक", 2),
            ("ओटीपी", 2),
            ("khata lock", 4),
            ("account lock", 4),
            ("password bhool", 4),
            ("login nahi", 3),
        ),
        "Network": (
            ("पूरा नेटवर्क बंद", 4),
            ("नेटवर्क बंद", 4),
            ("नेटवर्क डाउन", 4),
            ("इंटरनेट बंद", 4),
            ("वाई-फाई", 3),
            ("वाईफाई", 3),
            ("वाई फाई", 3),
            ("इंटरनेट", 3),
            ("वीपीएन", 3),
            ("राउटर", 3),
            ("नेटवर्क", 3),
            ("कनेक्टिविटी", 3),
            ("कनेक्शन", 2),
            ("ईथरनेट", 3),
            ("फ़ायरवॉल", 3),
            ("फायरवॉल", 3),
            ("internet band", 4),
            ("network band", 4),
            ("wifi nahi", 3),
            ("vpn kat raha", 3),
        ),
        "Billing": (
            ("दोहरा शुल्क", 4),
            ("अधिक शुल्क", 3),
            ("क्रेडिट कार्ड", 3),
            ("बिलिंग", 3),
            ("इनवॉइस", 3),
            ("चालान", 3),
            ("भुगतान", 3),
            ("पेमेंट", 3),
            ("सदस्यता", 3),
            ("सब्सक्रिप्शन", 3),
            ("रिफंड", 3),
            ("रसीद", 2),
            ("नवीनीकरण", 2),
            ("शुल्क", 2),
            ("बिल", 2),
            ("do baar kata", 3),
            ("payment fail", 3),
        ),
        "Software": (
            ("ऐप क्रैश", 4),
            ("सॉफ्टवेयर", 3),
            ("एप्लिकेशन", 3),
            ("इंस्टॉलेशन", 3),
            ("इंस्टॉल", 2),
            ("अपडेट", 2),
            ("त्रुटि", 2),
            ("एरर", 2),
            ("क्रैश", 3),
            ("बग", 2),
            ("फ्रीज", 2),
            ("हैंग", 2),
            ("ड्राइवर", 2),
            ("प्लगइन", 2),
            ("ब्राउज़र", 2),
            ("ब्राउजर", 2),
            ("ऐप", 2),
            ("खुल नहीं रहा", 2),
            ("app hang", 3),
            ("software khul nahi", 3),
        ),
    },
    "kn": {
        "Password": (
            ("ಖಾತೆ ಲಾಕ್", 4),
            ("ಅಕೌಂಟ್ ಲಾಕ್", 4),
            ("ಪಾಸ್ವರ್ಡ್ ಮರುಹೊಂದಿಸಿ", 4),
            ("ಪಾಸ್ವರ್ಡ್ ಮರೆತಿದ್ದೇನೆ", 4),
            ("ಪ್ರವೇಶ ನಿರಾಕರಿಸಲಾಗಿದೆ", 3),
            ("ಲಾಗಿನ್ ಆಗುತ್ತಿಲ್ಲ", 3),
            ("ಪಾಸ್ವರ್ಡ್", 3),
            ("ದೃಢೀಕರಣ", 3),
            ("ಲಾಗಿನ್", 2),
            ("ಮರುಹೊಂದಿಸಿ", 2),
            ("ರೀಸೆಟ್", 2),
            ("ಅನ್ಲಾಕ್", 2),
            ("ಓಟಿಪಿ", 2),
            ("khate lock", 4),
            ("password maretu", 4),
            ("login aguttilla", 3),
        ),
        "Network": (
            ("ಇಡೀ ನೆಟ್ವರ್ಕ್ ಸ್ಥಗಿತ", 4),
            ("ನೆಟ್ವರ್ಕ್ ಸ್ಥಗಿತ", 4),
            ("ನೆಟ್ವರ್ಕ್ ಡೌನ್", 4),
            ("ಇಂಟರ್ನೆಟ್ ಸ್ಥಗಿತ", 4),
            ("ವೈ-ಫೈ", 3),
            ("ವೈಫೈ", 3),
            ("ಇಂಟರ್ನೆಟ್", 3),
            ("ವಿಪಿಎನ್", 3),
            ("ರೂಟರ್", 3),
            ("ರೌಟರ್", 3),
            ("ನೆಟ್ವರ್ಕ್", 3),
            ("ಸಂಪರ್ಕ", 2),
            ("ಕನೆಕ್ಷನ್", 2),
            ("ಫೈರ್ವಾಲ್", 3),
            ("ಈಥರ್ನೆಟ್", 3),
            ("internet illa", 4),
            ("wifi baruttilla", 3),
            ("network sari illa", 3),
        ),
        "Billing": (
            ("ಎರಡು ಬಾರಿ ಶುಲ್ಕ", 4),
            ("ಹೆಚ್ಚುವರಿ ಶುಲ್ಕ", 3),
            ("ಕ್ರೆಡಿಟ್ ಕಾರ್ಡ್", 3),
            ("ಬಿಲ್ಲಿಂಗ್", 3),
            ("ಇನ್ವಾಯ್ಸ್", 3),
            ("ಪಾವತಿ", 3),
            ("ಪೇಮೆಂಟ್", 3),
            ("ಚಂದಾದಾರಿಕೆ", 3),
            ("ಸಬ್ಸ್ಕ್ರಿಪ್ಷನ್", 3),
            ("ಮರುಪಾವತಿ", 3),
            ("ರೀಫಂಡ್", 3),
            ("ರಶೀದಿ", 2),
            ("ನವೀಕರಣ", 2),
            ("ಶುಲ್ಕ", 2),
            ("ಬಿಲ್", 2),
            ("eradu sari charge", 3),
        ),
        "Software": (
            ("ಆಪ್ ಕ್ರ್ಯಾಶ್", 4),
            ("ಅಪ್ಲಿಕೇಶನ್ ಕ್ರ್ಯಾಶ್", 4),
            ("ಸಾಫ್ಟ್ವೇರ್", 3),
            ("ಅಪ್ಲಿಕೇಶನ್", 3),
            ("ಇನ್ಸ್ಟಾಲ್", 2),
            ("ಸ್ಥಾಪನೆ", 3),
            ("ಅಪ್ಡೇಟ್", 2),
            ("ದೋಷ", 2),
            ("ಎರರ್", 2),
            ("ಕ್ರ್ಯಾಶ್", 3),
            ("ಬಗ್", 2),
            ("ಫ್ರೀಜ್", 2),
            ("ಹ್ಯಾಂಗ್", 2),
            ("ಡ್ರೈವರ್", 2),
            ("ಪ್ಲಗಿನ್", 2),
            ("ಬ್ರೌಸರ್", 2),
            ("ಆಪ್", 2),
            ("ಆ್ಯಪ್", 2),
            ("ತೆರೆಯುತ್ತಿಲ್ಲ", 2),
            ("software kelasa madtilla", 3),
        ),
    },
    "ur": {
        "Password": (
            ("اکاؤنٹ لاک", 4),
            ("کھاتہ لاک", 4),
            ("پاس ورڈ ری سیٹ", 4),
            ("پاسورڈ ری سیٹ", 4),
            ("پاس ورڈ بھول", 4),
            ("لاگ ان نہیں", 3),
            ("رسائی مسترد", 3),
            ("پاس ورڈ", 3),
            ("پاسورڈ", 3),
            ("تصدیق", 3),
            ("لاگ ان", 2),
            ("ری سیٹ", 2),
            ("ان لاک", 2),
            ("او ٹی پی", 2),
            ("account lock ho gaya", 4),
            ("password bhool", 4),
            ("login nahi ho raha", 3),
        ),
        "Network": (
            ("پورا نیٹ ورک بند", 4),
            ("نیٹ ورک بند", 4),
            ("نیٹ ورک ڈاؤن", 4),
            ("انٹرنیٹ بند", 4),
            ("وائی فائی", 3),
            ("انٹرنیٹ", 3),
            ("وی پی این", 3),
            ("راؤٹر", 3),
            ("نیٹ ورک", 3),
            ("کنکشن", 2),
            ("رابطہ", 2),
            ("فائر وال", 3),
            ("ایتھرنیٹ", 3),
            ("internet band", 4),
            ("wifi nahi chal raha", 3),
        ),
        "Billing": (
            ("دوہرا چارج", 4),
            ("اضافی چارج", 3),
            ("کریڈٹ کارڈ", 3),
            ("بلنگ", 3),
            ("انوائس", 3),
            ("ادائیگی", 3),
            ("پیمنٹ", 3),
            ("سبسکرپشن", 3),
            ("واپسی", 2),
            ("ریفنڈ", 3),
            ("رسید", 2),
            ("تجدید", 2),
            ("بل", 2),
            ("do baar paise kate", 3),
            ("adaigi nakam", 3),
        ),
        "Software": (
            ("ایپ کریش", 4),
            ("سافٹ ویئر", 3),
            ("ایپلیکیشن", 3),
            ("انسٹالیشن", 3),
            ("انسٹال", 2),
            ("اپ ڈیٹ", 2),
            ("خرابی", 2),
            ("ایرر", 2),
            ("کریش", 3),
            ("بگ", 2),
            ("فریز", 2),
            ("ہینگ", 2),
            ("ڈرائیور", 2),
            ("پلگ ان", 2),
            ("براؤزر", 2),
            ("ایپ", 2),
            ("کھل نہیں رہا", 2),
            ("software khul nahi raha", 3),
        ),
    },
}

MULTILINGUAL_HIGH_PRIORITY: Dict[str, Tuple[str, ...]] = {
    "hi": (
        "आउटेज",
        "गंभीर",
        "आपातकाल",
        "आपातकालीन",
        "तुरंत",
        "अत्यावश्यक",
        "पूरा नेटवर्क बंद",
        "सिस्टम बंद",
        "सभी उपयोगकर्ता",
        "सभी यूजर",
        "सुरक्षा उल्लंघन",
        "रैंसमवेयर",
        "डेटा हानि",
        "डेटा लॉस",
        "प्रोडक्शन डाउन",
        "उत्पादन बंद",
        "कंपनी भर",
        "क्रिटिकल",
        "पूरी तरह बंद",
    ),
    "kn": (
        "ಸ್ಥಗಿತ",
        "ಔಟೇಜ್",
        "ಗಂಭೀರ",
        "ತುರ್ತು",
        "ಅತ್ಯಾವಶ್ಯಕ",
        "ಇಡೀ ನೆಟ್ವರ್ಕ್ ಸ್ಥಗಿತ",
        "ಸಂಪೂರ್ಣ ಸ್ಥಗಿತ",
        "ಎಲ್ಲಾ ಬಳಕೆದಾರರು",
        "ಭದ್ರತಾ ಉಲ್ಲಂಘನೆ",
        "ಡೇಟಾ ನಷ್ಟ",
        "ಉತ್ಪಾದನೆ ಸ್ಥಗಿತ",
        "ಸಿಸ್ಟಮ್ ಡೌನ್",
        "ಕಂಪನಿ ವ್ಯಾಪಿ",
        "ಕ್ರಿಟಿಕಲ್",
    ),
    "ur": (
        "بندش",
        "آؤٹیج",
        "سنگین",
        "ہنگامی",
        "فوری",
        "انتہائی ضروری",
        "پورا نیٹ ورک بند",
        "سسٹم بند",
        "تمام صارفین",
        "سیکیورٹی خلاف ورزی",
        "ڈیٹا ضائع",
        "پروڈکشن بند",
        "مکمل بند",
        "کریٹیکل",
    ),
}

MULTILINGUAL_MEDIUM_PRIORITY: Dict[str, Tuple[str, ...]] = {
    "hi": (
        "बार-बार",
        "बार बार",
        "रुक-रुक कर",
        "धीमा",
        "धीमी",
        "डिस्कनेक्ट",
        "कट रहा",
        "क्रैश हो रहा",
        "क्रैश",
        "त्रुटि",
        "एरर",
        "विफल",
        "फेल",
        "काम नहीं कर रहा",
        "अटका",
        "हैंग",
        "लॉक",
        "ब्लॉक",
        "असमर्थ",
        "टाइमआउट",
        "दोहरा शुल्क",
    ),
    "kn": (
        "ಪದೇ ಪದೇ",
        "ಮತ್ತೆ ಮತ್ತೆ",
        "ನಿಧಾನ",
        "ಸಂಪರ್ಕ ಕಡಿತ",
        "ಕ್ರ್ಯಾಶ್ ಆಗುತ್ತಿದೆ",
        "ಕ್ರ್ಯಾಶ್",
        "ದೋಷ",
        "ಎರರ್",
        "ವಿಫಲ",
        "ಕೆಲಸ ಮಾಡುತ್ತಿಲ್ಲ",
        "ಅಂಟಿಕೊಂಡಿದೆ",
        "ಹ್ಯಾಂಗ್",
        "ಲಾಕ್",
        "ನಿರ್ಬಂಧಿಸಲಾಗಿದೆ",
        "ಟೈಮ್ಔಟ್",
        "ಸಾಧ್ಯವಾಗುತ್ತಿಲ್ಲ",
        "ಎರಡು ಬಾರಿ ಶುಲ್ಕ",
    ),
    "ur": (
        "بار بار",
        "وقفے وقفے سے",
        "سست",
        "منقطع",
        "کریش ہو رہا",
        "کریش",
        "خرابی",
        "ایرر",
        "ناکام",
        "کام نہیں کر رہا",
        "رکا ہوا",
        "ہینگ",
        "لاک",
        "بلاک",
        "ٹائم آؤٹ",
        "قاصر",
        "دوہرا چارج",
    ),
}

_ZERO_WIDTH_RE = re.compile(r"[\u200c\u200d\ufeff]")
_ASCII_ONLY_RE = re.compile(r"^[\x00-\x7f]+$")
_SCRIPT_CHAR_CLASS = r"a-z0-9\u0900-\u097f\u0c80-\u0cff\u0600-\u06ff"


def normalize_for_matching(text: str) -> str:
    """Strip zero-width joiners/non-joiners so Indic/Urdu typing variations match cleanly."""
    return _ZERO_WIDTH_RE.sub("", text or "").strip()


def normalize_language(language: Optional[str]) -> str:
    """Validate and normalize ticket intake language code."""
    if not language:
        return "en"
    code = str(language).strip().lower()
    if code not in VALID_LANGUAGE_CODES:
        raise ValueError(
            f"Unsupported language '{language}'. Supported languages: {', '.join(sorted(VALID_LANGUAGE_CODES))}."
        )
    return code


def _compile_pattern(term: str) -> re.Pattern[str]:
    clean_term = normalize_for_matching(term).lower()
    escaped = re.escape(clean_term)
    if _ASCII_ONLY_RE.fullmatch(clean_term):
        return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", re.IGNORECASE)

    # For non-ASCII script terms: enforce start boundary against script letters to avoid false
    # substring matches; for short (<=3 char) terms also enforce end boundary, while allowing
    # agglutinative/inflectional suffixes on longer native terms.
    if len(clean_term) <= 3:
        return re.compile(
            rf"(?<![{_SCRIPT_CHAR_CLASS}]){escaped}(?![{_SCRIPT_CHAR_CLASS}])",
            re.IGNORECASE,
        )
    return re.compile(rf"(?<![{_SCRIPT_CHAR_CLASS}]){escaped}", re.IGNORECASE)


_COMPILED_CATEGORY_RULES: Dict[str, List[Tuple[re.Pattern[str], int, str]]] = {
    category: [(_compile_pattern(term), weight, term) for term, weight in terms]
    for category, terms in CATEGORY_RULES.items()
}
_COMPILED_HIGH_RULES: List[Tuple[re.Pattern[str], str]] = [
    (_compile_pattern(term), term) for term in HIGH_PRIORITY_KEYWORDS
]
_COMPILED_MEDIUM_RULES: List[Tuple[re.Pattern[str], str]] = [
    (_compile_pattern(term), term) for term in MEDIUM_PRIORITY_KEYWORDS
]

_COMPILED_LANG_CATEGORY_RULES: Dict[str, Dict[str, List[Tuple[re.Pattern[str], int, str]]]] = {
    lang: {
        category: [(_compile_pattern(term), weight, term) for term, weight in terms]
        for category, terms in cat_map.items()
    }
    for lang, cat_map in MULTILINGUAL_CATEGORY_RULES.items()
}
_COMPILED_LANG_HIGH_RULES: Dict[str, List[Tuple[re.Pattern[str], str]]] = {
    lang: [(_compile_pattern(term), term) for term in terms]
    for lang, terms in MULTILINGUAL_HIGH_PRIORITY.items()
}
_COMPILED_LANG_MEDIUM_RULES: Dict[str, List[Tuple[re.Pattern[str], str]]] = {
    lang: [(_compile_pattern(term), term) for term in terms]
    for lang, terms in MULTILINGUAL_MEDIUM_PRIORITY.items()
}


def _active_languages(language: Optional[str]) -> Tuple[str, ...]:
    if language is None:
        return tuple(_COMPILED_LANG_CATEGORY_RULES.keys())
    code = normalize_language(language)
    if code == "en":
        return ()
    return (code,)


def classify_category(description: str, language: Optional[str] = "en") -> str:
    """Classify an IT issue description into one of the five canonical categories."""
    text = normalize_for_matching(description)
    if not text:
        return "Other"

    scores: Dict[str, int] = {cat: 0 for cat in CATEGORY_PRECEDENCE}
    for category, patterns in _COMPILED_CATEGORY_RULES.items():
        for pattern, weight, _ in patterns:
            if pattern.search(text):
                scores[category] += weight

    for lang_code in _active_languages(language):
        lang_rules = _COMPILED_LANG_CATEGORY_RULES.get(lang_code, {})
        for category, patterns in lang_rules.items():
            for pattern, weight, _ in patterns:
                if pattern.search(text):
                    scores[category] += weight

    best_category = "Other"
    best_score = 0
    for category in CATEGORY_PRECEDENCE:
        if category == "Other":
            continue
        score = scores[category]
        if score > best_score:
            best_score = score
            best_category = category

    return best_category


def assign_priority(description: str, language: Optional[str] = "en") -> str:
    """Assign Low, Medium, or High priority deterministically from keywords."""
    text = normalize_for_matching(description)
    if not text:
        return "Low"

    for pattern, _ in _COMPILED_HIGH_RULES:
        if pattern.search(text):
            return "High"

    for lang_code in _active_languages(language):
        for pattern, _ in _COMPILED_LANG_HIGH_RULES.get(lang_code, ()):
            if pattern.search(text):
                return "High"

    for pattern, _ in _COMPILED_MEDIUM_RULES:
        if pattern.search(text):
            return "Medium"

    for lang_code in _active_languages(language):
        for pattern, _ in _COMPILED_LANG_MEDIUM_RULES.get(lang_code, ()):
            if pattern.search(text):
                return "Medium"

    return "Low"


def resolve_channel(category: str) -> str:
    """Map a ticket category to its destination 7A channel ID."""
    return CHANNEL_MAP.get(category, "it-help")


def triage_ticket(description: str, language: str = "en") -> Dict[str, str]:
    """Run full deterministic triage returning category, priority, channel_id, and language."""
    lang = normalize_language(language)
    category = classify_category(description, language=lang)
    priority = assign_priority(description, language=lang)
    channel_id = resolve_channel(category)
    return {
        "language": lang,
        "category": category,
        "priority": priority,
        "channel_id": channel_id,
    }


def priority_rank(priority: str) -> int:
    """Return numeric sort rank so High < Medium < Low."""
    return {"High": 0, "Medium": 1, "Low": 2}.get(priority, 3)


def export_rules_for_client() -> Dict[str, object]:
    """Serialize deterministic triage configuration so frontend preview stays 100% synced."""
    return {
        "languages": list(SUPPORTED_LANGUAGES),
        "category_precedence": list(CATEGORY_PRECEDENCE),
        "channel_map": dict(CHANNEL_MAP),
        "english": {
            "category_rules": {k: list(v) for k, v in CATEGORY_RULES.items()},
            "high_priority": list(HIGH_PRIORITY_KEYWORDS),
            "medium_priority": list(MEDIUM_PRIORITY_KEYWORDS),
        },
        "multilingual": {
            lang: {
                "category_rules": {k: list(v) for k, v in cat_map.items()},
                "high_priority": list(MULTILINGUAL_HIGH_PRIORITY.get(lang, ())),
                "medium_priority": list(MULTILINGUAL_MEDIUM_PRIORITY.get(lang, ())),
            }
            for lang, cat_map in MULTILINGUAL_CATEGORY_RULES.items()
        },
    }
