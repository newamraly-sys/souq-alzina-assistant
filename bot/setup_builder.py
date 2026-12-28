"""بناء تجهيزة حوض سمك متكاملة من المخزون الفعلي.

الوحدة حتمية بالكامل ولا تعتمد على استدعاء نموذج لغوي:
- تفهم نية «جهّز لي حوض / حوض كامل / تجهيزة حوض» ونوع السمك والميزانية والمقاس.
- تصنّف أصناف الشيت ديناميكياً إلى أدوار (حوض، فلتر، سخان، جرش، مزيل كلور، طعام).
- تختار التجهيزة داخل الميزانية إن أمكن، وتذكر النواقص بصدق دون اختراع أصناف.
- تدعم المتابعة من سجل المحادثة مثل «طيب في حدود 1000».
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

from shared_core import (
    DEFAULT_SHOP_WHATSAPP,
    detect_animal_types,
    format_item_price,
    format_price,
    has_prior_user_history,
    is_live_fish_category,
    normalize_arabic,
    normalize_msisdn,
    token_forms,
)


# ==========================================
# قواعد أنواع الأسماك
# ==========================================

@dataclass(frozen=True)
class FishRule:
    key: str
    label: str
    terms: Tuple[str, ...]
    min_length_cm: int
    min_liters: int
    tropical: bool
    low_flow: bool = False
    note: str = ""


FISH_RULES: Tuple[FishRule, ...] = (
    FishRule(
        key="betta",
        label="الفيتا",
        terms=("فايتر", "بيتا", "فيتا", "fighter", "betta"),
        min_length_cm=25,
        min_liters=15,
        tropical=True,
        low_flow=True,
        note=(
            "الفيتا تحتاج حوضاً صغيراً بفلتر هادئ وسخان، "
            "والذكر يُربّى منفرداً."
        ),
    ),
    FishRule(
        key="goldfish",
        label="الجولدن فيش",
        terms=("جولدن فيش", "جولد فيش", "جولدفش", "جولدن", "goldfish"),
        min_length_cm=50,
        min_liters=50,
        tropical=False,
        note=(
            "الجولدن فيش سمك مياه باردة؛ السخان غير مطلوب عادةً، "
            "ويحتاج حوضاً أكبر وفلترة قوية."
        ),
    ),
    FishRule(
        key="guppy",
        label="الجوبي",
        terms=("جوبي", "جابي", "guppy"),
        min_length_cm=40,
        min_liters=30,
        tropical=True,
        note="الجوبي سمك استوائي مسالم ومناسب للمبتدئين.",
    ),
    FishRule(
        key="molly",
        label="المولي",
        terms=("مولي", "molly"),
        min_length_cm=40,
        min_liters=50,
        tropical=True,
    ),
    FishRule(
        key="platy",
        label="البلاتي",
        terms=("بلاتي", "platy"),
        min_length_cm=40,
        min_liters=40,
        tropical=True,
    ),
    FishRule(
        key="angel",
        label="الأنجل فيش",
        terms=("انجل فيش", "انجل", "angel"),
        min_length_cm=60,
        min_liters=90,
        tropical=True,
        note="الأنجل يحتاج حوضاً أطول وأعلى وقد يفترس الأسماك الصغيرة.",
    ),
    FishRule(
        key="tetra",
        label="التترا/النيون",
        terms=("تترا", "نيون", "tetra", "neon"),
        min_length_cm=40,
        min_liters=40,
        tropical=True,
    ),
    FishRule(
        key="cory",
        label="الكوريدوراس",
        terms=("كوريدوراس", "كوري", "corydoras", "cory"),
        min_length_cm=40,
        min_liters=40,
        tropical=True,
    ),
    FishRule(
        key="gourami",
        label="الجورامي",
        terms=("جورامي", "جرامي", "gourami"),
        min_length_cm=40,
        min_liters=50,
        tropical=True,
    ),
    FishRule(
        key="discus",
        label="الديسكس",
        terms=("ديسكس", "discus"),
        min_length_cm=60,
        min_liters=90,
        tropical=True,
        note="الديسكس حساس لدرجة الحرارة ونقاء المياه ويحتاج متابعة أدق.",
    ),
    FishRule(
        key="oscar",
        label="الأوسكار",
        terms=("اوسكار", "oscar"),
        min_length_cm=60,
        min_liters=100,
        tropical=True,
        note="الأوسكار سمك كبير الشراهة ويحتاج فلترة قوية ومساحة واسعة.",
    ),
    FishRule(
        key="barb",
        label="البارب",
        terms=("بارب", "barb"),
        min_length_cm=40,
        min_liters=40,
        tropical=True,
    ),
    FishRule(
        key="danio",
        label="الدانويو",
        terms=("دانويو", "دانجر", "danio"),
        min_length_cm=40,
        min_liters=40,
        tropical=True,
    ),
    FishRule(
        key="pleco",
        label="البليكو",
        terms=("بليكو", "بليكوستوموس", "pleco"),
        min_length_cm=50,
        min_liters=60,
        tropical=True,
    ),
    FishRule(
        key="koi",
        label="الكوي",
        terms=("كوي", "koi"),
        min_length_cm=80,
        min_liters=200,
        tropical=False,
        note="الكوي يحتاج مساحة كبيرة وفلترة قوية وليس مناسباً للأحواض الصغيرة.",
    ),
)

FISH_RULES_BY_KEY: Dict[str, FishRule] = {r.key: r for r in FISH_RULES}


# ==========================================
# عناوين الأدوار
# ==========================================

ROLE_LABELS = {
    "tank": "الحوض",
    "filter": "الفلتر",
    "heater": "السخان",
    "substrate": "الجرش/الحصى",
    "conditioner": "مزيل الكلور/معالج المياه",
    "food": "طعام الأسماك",
    "extra": "إضافة مقترحة",
}

_REQUIRED_ROLE_ORDER = (
    "tank",
    "filter",
    "heater",
    "substrate",
    "conditioner",
    "food",
)

_EXTRA_KIND_LABELS = {
    "decor": "ديكور مقترح",
    "pump": "مضخة مقترحة",
    "lighting": "إضاءة مقترحة",
    "equipment": "مستلزمات مقترحة",
    "supplies": "إضافة مقترحة",
}


# ==========================================
# تطبيع ومطابقة نصية
# ==========================================

def _clean_text(raw: Any) -> str:
    """تطبيع نص الطلب/الاسم مع الحفاظ على الأرقام والفواصل المفيدة."""
    text = str(raw or "")
    # حذف فواصل الآلاف قبل التطبيع (1,500 -> 1500).
    text = re.sub(r"(?<=\d)[,٬](?=\d{3}\b)", "", text)
    # توحيد علامات الضرب قبل أن تطمسها normalize_arabic.
    text = re.sub(r"[×*]", "x", text)
    return normalize_arabic(text)


def _loose_token_forms(token: str) -> set:
    """صور الكلمة مع واو/فاء العطف وحروف الجر البسيطة الملتصقة."""
    tok = normalize_arabic(token)
    if not tok:
        return set()
    forms = set(token_forms(tok))
    if len(tok) > 3 and tok[0] in ("و", "ف"):
        forms.update(token_forms(tok[1:]))
    if len(tok) > 3 and tok[0] in ("ل", "ب", "ك"):
        rest = tok[1:]
        if len(rest) >= 2:
            forms.update(token_forms(rest))
    return forms


def _contains_phrase_loose(norm_text: str, needle_norm: str) -> bool:
    if not norm_text or not needle_norm:
        return False
    if f" {needle_norm} " in f" {norm_text} ":
        return True
    hay_tokens = norm_text.split()
    needle_tokens = needle_norm.split()
    if not needle_tokens or len(needle_tokens) > len(hay_tokens):
        return False
    hay_forms = [_loose_token_forms(tok) for tok in hay_tokens]
    needle_forms = [token_forms(tok) for tok in needle_tokens]
    size = len(needle_tokens)
    for start in range(len(hay_forms) - size + 1):
        if all(
            hay_forms[start + i] & needle_forms[i]
            for i in range(size)
        ):
            return True
    return False


def _normalize_terms(raw_terms: Sequence[str]) -> Tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            normalize_arabic(t) for t in raw_terms if normalize_arabic(t)
        )
    )


_SETUP_STRONG_CUES = _normalize_terms(
    (
        "تجهيزه", "تجهيز", "باكدج", "كيت حوض", "بدايه حوض",
        "طقم تجهيز", "setup", "starter kit",
    )
)

_SETUP_REQUEST_VERBS = _normalize_terms(
    (
        "عايز", "عاوز", "محتاج", "نفسي", "عايزه", "محتاجه",
        "ابغي", "ابغى", "اريد", "ممكن", "هات", "جهز", "جهزلي",
        "حضرلي", "اعمل", "اعملي", "ابدا", "عطيني", "اعطيني",
        "وريني", "وفرلي", "ركب", "اشتري",
    )
)

_PRICE_QUESTION_WORDS = _normalize_terms(
    ("بكام", "بكم", "كام", "سعر", "اسعار", "ثمن")
)

_EXPLICIT_SETUP_VERBS = _normalize_terms(
    (
        "جهز", "جهزلي", "حضرلي", "اعمل", "اعملي", "ابدا", "ركب",
        "وفرلي", "هاتلي تجهيزه", "عايز تجهيزه",
    )
)

_LOOKUP_QUESTION_WORDS = _PRICE_QUESTION_WORDS + _normalize_terms(
    (
        "متوفر", "توفر", "متاح", "موجود", "عندكم", "عندك", "تبيع",
        "بتبيع", "للبيع", "بتجيبوا", "تجيبوا", "فيه", "هل",
    )
)

_TANK_WORDS = _normalize_terms(
    ("حوض", "احواض", "اكواريوم", "اكوابريوم", "تانك", "aquarium", "tank")
)

_COMPLETE_WORDS = _normalize_terms(("كامل", "متكامل", "كله", "كل حاجه"))

_CONFIRMATION_WORDS = _normalize_terms(
    ("طيب", "تمام", "اوك", "اوكي", "ماشي", "خلاص", "يلا")
)

_CONDITIONER_TERMS = _normalize_terms(
    (
        "كلور", "كلورامين", "معالج مياه", "معالج ماء", "معالج مياه الاحواض",
        "مزيل مياه", "بكتيريا", "انزيم", "محلول",
    )
)

_LOW_FLOW_FILTER_TERMS = _normalize_terms(
    ("هادئ", "هدوء", "بيتا", "فايتر", "جمبري", "صغير", "اسفنجي")
)

_HIGH_FLOW_FILTER_TERMS = _normalize_terms(
    ("كانستر", "قوي", "قويه", "خارجي")
)

_STANDARD_HEATERS = (25, 50, 75, 100, 150, 200, 300)


def _has_any_word(norm_text: str, words: Sequence[str]) -> bool:
    if not norm_text:
        return False
    for word in words:
        if _contains_phrase_loose(norm_text, word):
            return True
    return False


def _match_fish_rule(norm_text: str) -> Optional[FishRule]:
    best_rule: Optional[FishRule] = None
    best_len = 0
    for rule in FISH_RULES:
        for term in rule.terms:
            term_norm = normalize_arabic(term)
            if not term_norm:
                continue
            if _contains_phrase_loose(norm_text, term_norm) and len(term_norm) > best_len:
                best_rule = rule
                best_len = len(term_norm)
    return best_rule


def _has_tank_word(norm_text: str) -> bool:
    return _has_any_word(norm_text, tuple(_TANK_WORDS))


# ==========================================
# استخراج الميزانية والمقاس
# ==========================================

def _strip_size_expressions(norm_text: str) -> str:
    text = re.sub(
        r"\d+(?:\.\d+)?\s*x\s*\d+(?:\.\d+)?\s*x\s*\d+(?:\.\d+)?",
        " ",
        norm_text,
    )
    text = re.sub(
        r"\d+(?:\.\d+)?\s*(?:سم|سنتيمتر|cm)(?=\s|$)",
        " ",
        text,
    )
    text = re.sub(
        r"\d+(?:\.\d+)?\s*(?:لتر|لترا|liters?|l)(?=\s|$)",
        " ",
        text,
    )
    return text


def _parse_budget(norm_text: str, *, allow_bare: bool = False) -> Optional[float]:
    if not norm_text:
        return None
    cleaned = _strip_size_expressions(norm_text)
    cue_pattern = (
        r"(?:في\s+حدود|حدود|ميزانيتي|بميزانيه|ميزانيه(?:\s+تقريبيه)?|"
        r"بحد\s+اقصي|اقصي|اقل\s+من|تحت|لغايه|لحد|تقريبا|حوالي)\s*"
        r"(\d{2,7})(?!\d)"
    )
    patterns = (
        cue_pattern,
        r"(?:^|\s)ب\s*(\d{2,7})(?=\s|$)",
        r"(?:^|\s)(\d{2,7})\s*(?:جنيه|جنيها|ج|egp|le|pound)(?=\s|$)",
    )
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            try:
                value = float(match.group(1))
            except ValueError:
                continue
            if 10 <= value <= 1_000_000:
                return value
    if allow_bare:
        numbers = re.findall(r"(?<![a-z0-9])(\d{2,7})(?![a-z0-9])", cleaned)
        if len(numbers) == 1:
            try:
                value = float(numbers[0])
            except ValueError:
                return None
            if 50 <= value <= 1_000_000:
                return value
    return None


def _parse_size(norm_text: str) -> Tuple[Optional[int], Optional[int]]:
    """استخراج (الطول التقريبي سم، السعة لتر) من نص."""
    if not norm_text:
        return None, None
    length: Optional[int] = None
    liters: Optional[int] = None

    dims = re.search(
        r"(\d{2,3})\s*x\s*(\d{2,3})\s*x\s*(\d{2,3})", norm_text
    )
    if dims:
        a, b, c = (int(dims.group(1)), int(dims.group(2)), int(dims.group(3)))
        length = a
        liters = int(round((a * b * c) / 1000.0))

    liters_match = re.search(
        r"(\d{2,4})\s*(?:لتر|لترا|liters?|l)(?=\s|$)", norm_text
    )
    if liters_match:
        try:
            liters = int(float(liters_match.group(1)))
        except ValueError:
            pass

    cm_matches = re.findall(
        r"(\d{2,3})\s*(?:سم|سنتيمتر|cm)(?=\s|$)", norm_text
    )
    if cm_matches and length is None:
        try:
            length = max(int(float(v)) for v in cm_matches)
        except ValueError:
            length = None

    if length is None:
        size_cue = re.search(
            r"(?:مقاس|طول|طولها|طوله)\s*(\d{2,3})(?!\d)", norm_text
        )
        if size_cue:
            try:
                length = int(size_cue.group(1))
            except ValueError:
                length = None
    return length, liters


def _parse_watts(item: dict) -> Optional[int]:
    text = _clean_text(" ".join(
        str(item.get(k) or "") for k in ("product", "aliases", "notes", "specs")
    ))
    match = re.search(r"(\d{2,3})\s*(?:واط|وات|w|watt)(?=\s|$)", text)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def _parse_tank_metrics(item: dict) -> Tuple[Optional[int], Optional[int]]:
    text = _clean_text(" ".join(
        str(item.get(k) or "") for k in ("product", "aliases", "notes", "specs")
    ))
    return _parse_size(text)


def _item_price(item: dict) -> float:
    if not isinstance(item, dict):
        return 0.0
    try:
        value = float(item.get("price") or 0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value) or value <= 0:
        return 0.0
    return value


def _item_text(item: dict) -> str:
    return _clean_text(" ".join(
        str(item.get(k) or "")
        for k in ("product", "aliases", "notes", "specs", "category")
    ))


# ==========================================
# فهم الطلب
# ==========================================

@dataclass(frozen=True)
class SetupRequest:
    query: str
    fish_key: Optional[str] = None
    fish_label: Optional[str] = None
    budget: Optional[float] = None
    tank_length_cm: Optional[int] = None
    tank_liters: Optional[int] = None
    inherited_from_history: bool = False
    needs_more_info: bool = False


@dataclass
class SetupPlan:
    request: SetupRequest
    selected: Dict[str, dict] = field(default_factory=dict)
    extras: List[dict] = field(default_factory=list)
    extra_roles: List[str] = field(default_factory=list)
    missing_roles: List[str] = field(default_factory=list)
    missing_role_unavailable: Dict[str, List[dict]] = field(default_factory=dict)
    fish_suggestions: List[dict] = field(default_factory=list)
    total: float = 0.0
    has_unknown_price: bool = False
    budget_remaining: Optional[float] = None
    over_budget_by: Optional[float] = None
    notes: List[str] = field(default_factory=list)
    needs_more_info: bool = False
    inventory_unavailable: bool = False

    @property
    def items(self) -> List[dict]:
        return list(self.selected.values()) + list(self.extras)

    @property
    def fish_rule(self) -> Optional[FishRule]:
        return FISH_RULES_BY_KEY.get(self.request.fish_key or "")


def _extract_fields(norm_text: str, *, allow_bare_budget: bool = False) -> dict:
    rule = _match_fish_rule(norm_text)
    animals = detect_animal_types(norm_text)
    if rule is not None:
        fish_key = rule.key
        fish_label = rule.label
    elif "fish" in animals:
        fish_key = "general"
        fish_label = "الأسماك"
    else:
        fish_key = None
        fish_label = None
    length, liters = _parse_size(norm_text)
    budget = _parse_budget(norm_text, allow_bare=allow_bare_budget)
    return {
        "fish_key": fish_key,
        "fish_rule": rule,
        "fish_label": fish_label,
        "budget": budget,
        "length": length,
        "liters": liters,
        "animals": animals,
    }


def _mentions_nonfish_animal(fields: dict) -> bool:
    animals = set(fields.get("animals") or ())
    if not animals:
        return False
    nonfish = animals - {"fish"}
    if not nonfish:
        return False
    return not fields.get("fish_key")


def _is_price_only_question(norm_text: str) -> bool:
    if not _has_any_word(norm_text, _PRICE_QUESTION_WORDS):
        return False
    if _parse_budget(norm_text) is not None:
        return False
    if _has_any_word(norm_text, _SETUP_REQUEST_VERBS):
        return False
    return True


def _is_direct_setup_query(query: Any) -> bool:
    norm = _clean_text(query)
    if not norm:
        return False
    fields = _extract_fields(norm)
    if _mentions_nonfish_animal(fields):
        return False

    has_tank = _has_tank_word(norm)
    has_verb = _has_any_word(norm, _SETUP_REQUEST_VERBS)
    price_only = _is_price_only_question(norm)

    strong_cue = any(
        _contains_phrase_loose(norm, cue) for cue in _SETUP_STRONG_CUES
    )
    if strong_cue:
        return True

    if _contains_phrase_loose(norm, normalize_arabic("حوض كامل")):
        if not price_only:
            return True

    if has_tank and _has_any_word(norm, _EXPLICIT_SETUP_VERBS):
        if not price_only:
            return True

    if has_verb and has_tank:
        if _has_any_word(norm, _COMPLETE_WORDS) and not price_only:
            return True
        # طلب حوض محدد بالميزانية/المقاس تجهيزة، أما «عايز حوض للجوبي»
        # فهو سؤال كتالوج عادي عن الأحواض ولا نختطفه.
        if not price_only and (
            fields["budget"] is not None
            or fields["length"]
            or fields["liters"]
        ):
            return True
    return False


def _history_messages(history: Any, max_messages: int = 12) -> list:
    if not history:
        return []
    try:
        messages = list(history)[-max_messages:]
    except TypeError:
        return []
    return messages


def _history_setup_fields(history: Any) -> Optional[dict]:
    """تجميع حقول آخر جلسة تجهيزة من رسائل العميل داخل السجل القريب."""
    user_texts: List[str] = []
    for item in _history_messages(history):
        if isinstance(item, dict):
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "").strip()
        elif isinstance(item, str):
            role, content = "user", item.strip()
        else:
            continue
        if role in ("user", "human") and content and not content.startswith("[صورة"):
            user_texts.append(content)
    if not user_texts:
        return None

    start_idx = None
    for i, text in enumerate(user_texts):
        if _is_direct_setup_query(text):
            start_idx = i
    if start_idx is None:
        return None

    fields = _extract_fields(_clean_text(user_texts[start_idx]))
    for text in user_texts[start_idx + 1:]:
        norm = _clean_text(text)
        if not norm:
            continue
        extra_fields = _extract_fields(norm, allow_bare_budget=True)
        if _mentions_nonfish_animal(extra_fields):
            continue
        fields = _merge_fields(fields, extra_fields)
    return fields


def _merge_fields(base: dict, override: dict) -> dict:
    merged = dict(base)
    if override.get("fish_key"):
        merged["fish_key"] = override["fish_key"]
        merged["fish_label"] = override["fish_label"]
        merged["fish_rule"] = override.get("fish_rule")
    if override.get("budget") is not None:
        merged["budget"] = override["budget"]
    if override.get("length"):
        merged["length"] = override["length"]
    if override.get("liters"):
        merged["liters"] = override["liters"]
    if override.get("animals"):
        merged["animals"] = override["animals"]
    return merged


def _looks_like_setup_followup(query: Any, norm: str, fields: dict) -> bool:
    if not norm:
        return False
    if _mentions_nonfish_animal(fields):
        return False
    # أسئلة السعر/التوفر العادية لا نختطفها لمتابعة التجهيزة.
    if _has_any_word(norm, _LOOKUP_QUESTION_WORDS):
        return False
    if (
        fields.get("budget") is not None
        or fields.get("length")
        or fields.get("liters")
    ):
        return True
    has_tank = _has_tank_word(norm)
    if fields.get("fish_key") and not has_tank:
        return True
    tokens = set(norm.split())
    if tokens and tokens <= {normalize_arabic(w) for w in _CONFIRMATION_WORDS}:
        return True
    return False


def parse_setup_request(query: Any, history: Any = None) -> Optional[SetupRequest]:
    """إرجاع طلب تجهيزة إن كانت الرسالة (أو متابعتها) تخص تجهيز حوض سمك."""
    raw_query = str(query or "").strip()
    norm = _clean_text(raw_query)
    if not norm:
        return None

    direct = _is_direct_setup_query(raw_query)
    previous_fields = _history_setup_fields(history)
    current_fields = _extract_fields(norm, allow_bare_budget=not direct)

    if not direct:
        if previous_fields is None:
            return None
        if not _looks_like_setup_followup(raw_query, norm, current_fields):
            return None
        fields = _merge_fields(previous_fields, current_fields)
        inherited = True
    else:
        fields = dict(current_fields)
        inherited = False
        if previous_fields is not None:
            # نكمل الحقول الناقصة من آخر تجهيزة حديثة في نفس المحادثة.
            merged = _merge_fields(previous_fields, current_fields)
            if merged != current_fields:
                inherited = True
            fields = merged

    if _mentions_nonfish_animal(fields):
        return None

    fish_key = fields.get("fish_key")
    fish_label = fields.get("fish_label")
    budget = fields.get("budget")
    length = fields.get("length")
    liters = fields.get("liters")
    fish_unknown = fish_key in (None, "general")
    needs_more = fish_unknown and budget is None and not length and not liters

    return SetupRequest(
        query=raw_query,
        fish_key=fish_key,
        fish_label=fish_label,
        budget=budget,
        tank_length_cm=int(length) if length else None,
        tank_liters=int(liters) if liters else None,
        inherited_from_history=inherited,
        needs_more_info=needs_more,
    )


# ==========================================
# تصنيف أصناف المخزون إلى أدوار
# ==========================================

def _is_live_item(item: dict, profile: Any) -> bool:
    return (
        getattr(profile, "section", "") == "live_fish"
        or is_live_fish_category(item.get("category", ""))
    )


def _is_aquarium_context(item: dict, profile: Any) -> bool:
    return bool(
        getattr(profile, "section", "") == "aquarium_supplies"
        or "aquarium_supplies" in getattr(profile, "kinds", ())
        or "fish" in getattr(profile, "animals", ())
    )


def _is_conditioner_item(item: dict, profile: Any) -> bool:
    if "care" not in getattr(profile, "kinds", ()):
        return False
    text = _item_text(item)
    return any(
        _contains_phrase_loose(text, term) for term in _CONDITIONER_TERMS
    )


def _classify_item_role(item: dict, profile: Any) -> Optional[str]:
    if not isinstance(item, dict) or not str(item.get("product") or "").strip():
        return None
    if _is_live_item(item, profile):
        return None
    kinds = getattr(profile, "kinds", frozenset())
    if getattr(profile, "is_food", False):
        if "fish" in getattr(profile, "animals", ()):
            return "food"
        return None
    if not _is_aquarium_context(item, profile):
        return None
    if "tank" in kinds:
        return "tank"
    if "filter" in kinds:
        return "filter"
    if "heater" in kinds:
        return "heater"
    if "substrate" in kinds:
        return "substrate"
    if _is_conditioner_item(item, profile):
        return "conditioner"
    return None


def _classify_extra_kind(item: dict, profile: Any) -> Optional[str]:
    if not isinstance(item, dict) or not str(item.get("product") or "").strip():
        return None
    if _is_live_item(item, profile):
        return None
    if getattr(profile, "is_food", False):
        return None
    if _classify_item_role(item, profile) is not None:
        return None
    if not _is_aquarium_context(item, profile):
        return None
    kinds = getattr(profile, "kinds", frozenset())
    if kinds & {"care", "shampoo", "litter"}:
        return None
    if kinds & {"decor", "tank_decor"}:
        return "decor"
    if "pump" in kinds:
        return "pump"
    if "lighting" in kinds:
        return "lighting"
    if kinds & {"equipment", "aerator", "skimmer"}:
        return "equipment"
    if "plant" in kinds or "plants" in kinds:
        return "plant"
    # صنف جديد في قسم لوازم الأسماك لم يُعرف نوعه الدقيق: يظهر كخيار إضافي.
    if getattr(profile, "section", "") == "aquarium_supplies":
        return "supplies"
    return None


def _tank_rank(
    item: dict,
    request: SetupRequest,
    rule: Optional[FishRule],
) -> tuple:
    length, liters = _parse_tank_metrics(item)
    target_len = request.tank_length_cm or (rule.min_length_cm if rule else 40)
    target_liters = request.tank_liters or (rule.min_liters if rule else None)

    penalty = 0.0
    if target_len:
        if length is None:
            penalty += 20.0
        elif length < target_len:
            penalty += 200.0 + (target_len - length) * 6.0
        else:
            if request.tank_length_cm:
                penalty += abs(length - target_len)
            else:
                penalty += (length - target_len) * 1.5

    if target_liters:
        if liters is None:
            penalty += 10.0
        elif liters < target_liters:
            penalty += 160.0 + (target_liters - liters) * 2.0
        else:
            penalty += (liters - target_liters) * 0.5

    price = _item_price(item)
    unknown = 0.0 if price > 0 else 80.0
    return (
        penalty + unknown,
        price if price > 0 else 1e18,
        normalize_arabic(item.get("product", "")),
    )


def _heater_target_watts(
    tank: Optional[dict],
    request: SetupRequest,
) -> Optional[int]:
    if tank is not None:
        length, liters = _parse_tank_metrics(tank)
        if liters and liters > 0:
            target = liters
        elif length and length > 0:
            if length <= 35:
                target = 25
            elif length <= 50:
                target = 50
            elif length <= 65:
                target = 75
            elif length <= 85:
                target = 100
            else:
                target = 150
        else:
            return None
    elif request.tank_liters:
        target = request.tank_liters
    elif request.tank_length_cm:
        length = request.tank_length_cm
        target = 25 if length <= 35 else 50 if length <= 50 else 75 if length <= 65 else 100
    else:
        return None
    for watt in _STANDARD_HEATERS:
        if watt >= target:
            return watt
    return _STANDARD_HEATERS[-1]


def _role_rank(
    role: str,
    item: dict,
    request: SetupRequest,
    rule: Optional[FishRule],
    tank: Optional[dict],
) -> tuple:
    price = _item_price(item)
    unknown_penalty = 0.0 if price > 0 else 100.0
    score = unknown_penalty
    text = _item_text(item)

    if role == "heater":
        target_w = _heater_target_watts(tank, request)
        watts = _parse_watts(item)
        if target_w and watts:
            if watts < target_w:
                score += 30.0 + (target_w - watts) * 0.2
            else:
                score += (watts - target_w) * 0.15
        elif target_w:
            score += 8.0
    elif role == "filter" and rule is not None and rule.low_flow:
        if any(_contains_phrase_loose(text, term) for term in _LOW_FLOW_FILTER_TERMS):
            score -= 6.0
        if any(_contains_phrase_loose(text, term) for term in _HIGH_FLOW_FILTER_TERMS):
            score += 5.0
    elif role == "food" and rule is not None:
        if any(
            _contains_phrase_loose(text, normalize_arabic(term))
            for term in rule.terms
        ):
            score -= 7.0

    return (
        score,
        0 if price > 0 else 1,
        price if price > 0 else 1e18,
        normalize_arabic(item.get("product", "")),
    )


def _best_role_item(
    role: str,
    candidates: Sequence[dict],
    request: SetupRequest,
    rule: Optional[FishRule],
    tank: Optional[dict],
) -> Optional[dict]:
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda it: _role_rank(role, it, request, rule, tank),
    )


def _cheapest_item(candidates: Sequence[dict]) -> Optional[dict]:
    if not candidates:
        return None
    priced = [it for it in candidates if _item_price(it) > 0]
    pool = priced or list(candidates)
    return min(
        pool,
        key=lambda it: (
            _item_price(it) if _item_price(it) > 0 else 1e18,
            normalize_arabic(it.get("product", "")),
        ),
    )


def _find_fish_suggestions(
    items: Sequence[dict],
    request: SetupRequest,
    profile_getter: Any,
) -> List[dict]:
    if request.fish_key not in FISH_RULES_BY_KEY:
        return []
    rule = FISH_RULES_BY_KEY[request.fish_key]
    found = []
    for it in items:
        if not isinstance(it, dict) or not it.get("available"):
            continue
        profile = profile_getter(it)
        if not _is_live_item(it, profile):
            continue
        text = _item_text(it)
        if any(
            _contains_phrase_loose(text, normalize_arabic(term))
            for term in rule.terms
        ):
            found.append(it)
            if len(found) >= 2:
                break
    return found


def _build_role_candidates(
    items: Sequence[dict],
    profile_getter: Any,
) -> Tuple[Dict[str, List[dict]], List[Tuple[str, dict, Any]]]:
    candidates: Dict[str, List[dict]] = {}
    extras_raw: List[Tuple[str, dict, Any]] = []
    for it in items:
        if not isinstance(it, dict) or not str(it.get("product") or "").strip():
            continue
        profile = profile_getter(it)
        role = _classify_item_role(it, profile)
        if role is not None:
            if it.get("available"):
                candidates.setdefault(role, []).append(it)
            continue
        extra_kind = _classify_extra_kind(it, profile)
        if extra_kind is not None and it.get("available"):
            extras_raw.append((extra_kind, it, profile))
    return candidates, extras_raw


def _find_unavailable_role_items(
    role: str,
    items: Sequence[Any],
    profile_getter: Any,
) -> List[dict]:
    """أصناف المخزون التي تصنّف إلى هذا الدور لكنها غير متوفرة حالياً."""
    found: List[dict] = []
    seen = set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        try:
            if _classify_item_role(it, profile_getter(it)) != role:
                continue
        except Exception:
            continue
        if it.get("available"):
            continue
        product = str(it.get("product") or "").strip()
        if not product or product in seen:
            continue
        seen.add(product)
        found.append(it)
    return found


def build_setup_plan(
    items: Sequence[Any],
    request_or_query: Any,
    history: Any = None,
) -> Optional[SetupPlan]:
    """بناء خطة التجهيزة من المخزون الفعلي."""
    if isinstance(request_or_query, SetupRequest):
        request = request_or_query
    else:
        request = parse_setup_request(request_or_query, history=history)
    if request is None:
        return None

    plan = SetupPlan(request=request)
    if request.needs_more_info:
        plan.needs_more_info = True
        return plan

    valid_items = [
        it for it in (items or [])
        if isinstance(it, dict) and str(it.get("product") or "").strip()
    ]
    if not valid_items:
        plan.inventory_unavailable = True
        return plan

    try:
        import catalog_scope
        profile_getter = catalog_scope.get_item_profile
    except Exception:
        return None

    candidates, extras_raw = _build_role_candidates(valid_items, profile_getter)
    rule = FISH_RULES_BY_KEY.get(request.fish_key or "")
    plan.fish_suggestions = _find_fish_suggestions(
        valid_items, request, profile_getter
    )

    required_roles = ["tank", "filter"]
    if rule is not None and rule.tropical:
        required_roles.append("heater")
    required_roles.extend(["substrate", "conditioner", "food"])

    present_roles = [
        role for role in _REQUIRED_ROLE_ORDER
        if role in required_roles and candidates.get(role)
    ]
    plan.missing_roles = [
        role for role in _REQUIRED_ROLE_ORDER
        if role in required_roles and not candidates.get(role)
    ]
    plan.missing_role_unavailable = {
        role: _find_unavailable_role_items(role, valid_items, profile_getter)
        for role in plan.missing_roles
    }

    min_price_by_role: Dict[str, float] = {}
    for role in present_roles:
        priced = [
            _item_price(it) for it in candidates[role]
            if _item_price(it) > 0
        ]
        min_price_by_role[role] = min(priced) if priced else 0.0

    min_sum = sum(min_price_by_role.get(role, 0.0) for role in present_roles)
    budget = request.budget
    over_budget = budget is not None and min_sum > budget + 1e-9

    selected: Dict[str, dict] = {}
    if over_budget:
        for role in present_roles:
            item = _cheapest_item(candidates[role])
            if item is not None:
                selected[role] = item
        plan.over_budget_by = max(0.0, min_sum - float(budget))
    else:
        remaining: Optional[float] = float(budget) if budget is not None else None
        if "tank" in present_roles:
            tank_cands = list(candidates["tank"])
            if budget is not None:
                reserve_others = sum(
                    min_price_by_role.get(r, 0.0)
                    for r in present_roles if r != "tank"
                )
                allowed = max(0.0, float(budget) - reserve_others)
                affordable = [
                    it for it in tank_cands
                    if _item_price(it) > 0 and _item_price(it) <= allowed + 1e-9
                ]
                if affordable:
                    tank_cands = affordable
                else:
                    priced = [it for it in tank_cands if _item_price(it) > 0]
                    if priced:
                        min_p = min(_item_price(it) for it in priced)
                        tank_cands = [
                            it for it in priced if abs(_item_price(it) - min_p) <= 1e-9
                        ]
            tank = min(
                tank_cands,
                key=lambda it: _tank_rank(it, request, rule),
            )
            selected["tank"] = tank
            if remaining is not None:
                remaining -= _item_price(tank)

        other_roles = [r for r in _REQUIRED_ROLE_ORDER if r in present_roles and r != "tank"]
        chosen_tank = selected.get("tank")
        for idx, role in enumerate(other_roles):
            role_cands = list(candidates[role])
            if budget is not None and remaining is not None:
                later_roles = other_roles[idx + 1:]
                reserve_later = sum(
                    min_price_by_role.get(r, 0.0) for r in later_roles
                )
                allowed = remaining - reserve_later
                affordable = [
                    it for it in role_cands
                    if _item_price(it) > 0 and _item_price(it) <= allowed + 1e-9
                ]
                if affordable:
                    role_cands = affordable
                else:
                    priced = [it for it in role_cands if _item_price(it) > 0]
                    if priced:
                        min_p = min(_item_price(it) for it in priced)
                        role_cands = [
                            it for it in priced if abs(_item_price(it) - min_p) <= 1e-9
                        ]
            item = _best_role_item(role, role_cands, request, rule, chosen_tank)
            if item is not None:
                selected[role] = item
                if remaining is not None:
                    remaining -= _item_price(item)

    # إضافات اختيارية فقط عند وجود ميزانية ومتاح ضمن المتبقي.
    extras: List[dict] = []
    extra_roles: List[str] = []
    if not over_budget and budget is not None and extras_raw:
        remaining = float(budget) - sum(
            _item_price(it) for it in selected.values()
        )
        chosen_ids = {id(it) for it in selected.values()}
        ranked_extras = []
        priority = {
            "decor": 0, "pump": 1, "lighting": 2,
            "equipment": 3, "supplies": 4, "plant": 5,
        }
        for kind, it, profile in extras_raw:
            if id(it) in chosen_ids:
                continue
            price = _item_price(it)
            if price <= 0:
                continue
            ranked_extras.append((
                priority.get(kind, 9),
                price,
                normalize_arabic(it.get("product", "")),
                kind,
                it,
            ))
        ranked_extras.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
        for _prio, price, _name, kind, it in ranked_extras:
            if len(extras) >= 2:
                break
            if price <= remaining + 1e-9:
                extras.append(it)
                extra_roles.append(kind)
                remaining -= price
                chosen_ids.add(id(it))
        plan.budget_remaining = max(0.0, remaining)

    plan.selected = selected
    plan.extras = extras
    plan.extra_roles = extra_roles
    plan.total = sum(
        _item_price(it) for it in list(selected.values()) + extras
    )
    plan.has_unknown_price = any(
        _item_price(it) <= 0 for it in list(selected.values()) + extras
    )

    if budget is not None and not over_budget:
        plan.budget_remaining = max(0.0, float(budget) - plan.total)

    # ملاحظات وحدود المقاس.
    if request.fish_key is None:
        plan.notes.append(
            "لم تحدد نوع السمك؛ التجهيزة عامة، ولو هتختار سمكاً استوائياً "
            "(مثل الجوبي أو الفيتا) فسيحتاج سخاناً مناسباً."
        )
    elif request.fish_key == "general":
        plan.notes.append(
            "نوع السمك غير محدد بدقة؛ لو السمك استوائي أضف سخاناً مناسباً."
        )
    if rule is not None and rule.note:
        plan.notes.append(rule.note)
    if request.fish_key is None and rule is None:
        plan.notes.append(
            "الأسماك الحية تُختار حسب التوافق والتوفر، ويمكن طلبها منفصلة."
        )

    chosen_tank = selected.get("tank")
    if chosen_tank is not None:
        length, _liters = _parse_tank_metrics(chosen_tank)
        target_len = request.tank_length_cm or (rule.min_length_cm if rule else None)
        if length and target_len and length < target_len:
            if request.tank_length_cm:
                plan.notes.append(
                    f"المقاس المتاح حالياً {length} سم أقل من المطلوب "
                    f"{request.tank_length_cm} سم؛ راجع الإدارة قبل الشراء."
                )
            else:
                plan.notes.append(
                    f"أقل مقاس متاح حالياً {length} سم، وهو أصغر من المقاس "
                    f"المناسب المبدئي لنوع السمك ({target_len} سم)."
                )

    return plan


# ==========================================
# صياغة الرد ورابط واتساب
# ==========================================

def _shop_link(shop_url: Any = DEFAULT_SHOP_WHATSAPP) -> str:
    value = str(shop_url or DEFAULT_SHOP_WHATSAPP).strip()
    if value.startswith(("http://", "https://")):
        base = value.split("?", 1)[0]
        return base
    digits = normalize_msisdn(value) or DEFAULT_SHOP_WHATSAPP
    return f"https://wa.me/{digits}"


def _welcome_prefix(history: Any) -> str:
    if has_prior_user_history(history):
        return ""
    return "أهلاً بك في محل «سوق الزينة» 🐠\n"


def _role_label(role: str) -> str:
    return ROLE_LABELS.get(role, "صنف")


def _extra_label(kind: str, item: dict) -> str:
    return _EXTRA_KIND_LABELS.get(kind, "إضافة مقترحة")


def _setup_title(request: SetupRequest) -> str:
    parts = ["تجهيزة مقترحة"]
    if request.fish_label and request.fish_key not in (None, "general"):
        parts.append(f"لحوض {request.fish_label}")
    else:
        parts.append("لحوض سمك")
    if request.tank_length_cm:
        parts.append(f"(المقاس المستهدف {request.tank_length_cm} سم تقريباً)")
    elif request.tank_liters:
        parts.append(f"(السعة المستهدفة {request.tank_liters} لتر تقريباً)")
    if request.budget is not None:
        parts.append(f"في حدود {format_price(request.budget)} جنيه")
    else:
        parts.append("حسب المتوفر حالياً")
    return " ".join(parts) + ":"


def build_setup_whatsapp_message(plan: SetupPlan) -> str:
    lines = [
        "السلام عليكم ورحمة الله وبركاته، محل سوق الزينة 🐠",
        "أرغب في طلب التجهيزة التالية:",
    ]
    if plan.request.fish_label:
        lines.append(f"- نوع السمك: {plan.request.fish_label}")
    if plan.request.tank_length_cm:
        lines.append(f"- المقاس المستهدف: {plan.request.tank_length_cm} سم تقريباً")
    elif plan.request.tank_liters:
        lines.append(f"- السعة المستهدفة: {plan.request.tank_liters} لتر تقريباً")
    for role, item in plan.selected.items():
        lines.append(
            f"- {_role_label(role)}: {item.get('product', '')} — "
            f"{format_item_price(item)}"
        )
    for kind, item in zip(plan.extra_roles, plan.extras):
        lines.append(
            f"- {_extra_label(kind, item)}: {item.get('product', '')} — "
            f"{format_item_price(item)}"
        )
    if plan.has_unknown_price:
        lines.append(
            f"الإجمالي المعروف: {format_price(plan.total)} جنيه "
            "(بعض الأصناف تحتاج تأكيد السعر)"
        )
    else:
        lines.append(f"الإجمالي التقديري: {format_price(plan.total)} جنيه")
    lines.append("يرجى تأكيد التوفر وموعد الاستلام/التوصيل.")
    return "\n".join(lines)


def build_setup_whatsapp_url(
    plan: SetupPlan,
    shop_url: Any = DEFAULT_SHOP_WHATSAPP,
) -> str:
    link = _shop_link(shop_url)
    message = build_setup_whatsapp_message(plan)
    return f"{link}?text={quote(message)}"


def format_setup_reply(
    plan: SetupPlan,
    shop_url: Any = DEFAULT_SHOP_WHATSAPP,
    history: Any = None,
) -> str:
    prefix = _welcome_prefix(history)
    link = _shop_link(shop_url)
    request = plan.request

    if plan.needs_more_info:
        return (
            f"{prefix}أجهّز لك حوض سمك كامل من المتوفر حالياً، لكن أحتاج معلومتين سريعتين:\n"
            "1) نوع السمك (مثلاً: جوبي، فيتا، جولدن فيش...).\n"
            "2) الميزانية التقريبية أو مقاس الحوض (مثلاً: 60 سم / في حدود 1500 جنيه).\n\n"
            "مثال: «حوض كامل للجوبي في حدود 1500 جنيه».\n"
            f"أو تواصل مع الإدارة مباشرة:\n{link}"
        )

    if plan.inventory_unavailable:
        return (
            f"{prefix}قائمة المخزون والأسعار غير متاحة الآن لتجهيز الحوض.\n"
            f"يمكنك التواصل مع الإدارة مباشرة:\n{link}"
        )

    lines = [f"{prefix}{_setup_title(request)}"]
    for role, item in plan.selected.items():
        lines.append(
            f"▫️ *{_role_label(role)}:* {item.get('product', '')} — "
            f"{format_item_price(item)}"
        )
    for kind, item in zip(plan.extra_roles, plan.extras):
        lines.append(
            f"▫️ *{_extra_label(kind, item)}:* {item.get('product', '')} — "
            f"{format_item_price(item)}"
        )

    if plan.selected or plan.extras:
        lines.append("✅ التوفر: جميع الأصناف المختارة متوفرة حالياً.")

    if plan.missing_roles:
        missing_labels = "، ".join(_role_label(r) for r in plan.missing_roles)
        lines.append(f"⚠️ غير متوفر حالياً من الأساسيات: {missing_labels}.")
        unavailable_map = plan.missing_role_unavailable or {}
        for role in plan.missing_roles:
            unavailable = unavailable_map.get(role) or []
            if not unavailable:
                continue
            names = "، ".join(
                str(it.get("product") or "") for it in unavailable
            )
            lines.append(
                f"   • {_role_label(role)} غير متوفر حالياً "
                f"(الموجود في المخزون وغير متوفر: {names})."
            )

    if plan.selected or plan.extras:
        if plan.has_unknown_price:
            lines.append(
                f"الإجمالي المعروف: *{format_price(plan.total)} جنيه* "
                "(بعض الأصناف تحتاج تأكيد السعر)."
            )
        else:
            lines.append(f"الإجمالي التقديري: *{format_price(plan.total)} جنيه*.")
        if request.budget is not None:
            if plan.over_budget_by and plan.over_budget_by > 0:
                lines.append(
                    f"⚠️ أقل تجهيزة متاحة حالياً إجماليها "
                    f"{format_price(plan.total)} جنيه، وهي أعلى من الميزانية بـ "
                    f"{format_price(plan.over_budget_by)} جنيه."
                )
            elif plan.budget_remaining is not None:
                lines.append(
                    f"المتبقي من الميزانية: {format_price(plan.budget_remaining)} جنيه."
                )
    else:
        lines.append(
            "⚠️ لا توجد أصناف كافية في المخزون حالياً لتكوين تجهيزة أساسية."
        )

    for note in plan.notes:
        lines.append(f"💡 {note}")

    if plan.fish_suggestions:
        lines.append("🐟 سمك مقترح (اختياري حسب التوفر):")
        for fish in plan.fish_suggestions:
            lines.append(
                f"- *{fish.get('product', '')}* — {format_item_price(fish)}"
            )

    if plan.selected or plan.extras:
        wa_url = build_setup_whatsapp_url(plan, shop_url)
        lines.append(f"للطلب أو الاستفسار عبر واتساب:\n{wa_url}")
    else:
        lines.append(f"للتواصل مع الإدارة:\n{link}")

    return "\n".join(lines)


def build_setup_reply(
    items: Sequence[Any],
    shop_url: Any = DEFAULT_SHOP_WHATSAPP,
    query: Any = "",
    history: Any = None,
) -> Optional[str]:
    """واجهة مبسطة: تُرجع None إذا لم تكن الرسالة طلب تجهيزة حوض."""
    plan = build_setup_plan(items, query, history=history)
    if plan is None:
        return None
    return format_setup_reply(plan, shop_url=shop_url, history=history)


# ==========================================
# تقرير أصناف قسم الأسماك غير المعروفة النوع
# ==========================================

def find_unclassified_aquarium_items(items: Sequence[Any]) -> List[str]:
    """أصناف داخل قسم لوازم الأسماك لم يُتعرف على نوعها الدقيق.

    تُستخدم في تقرير الفحص للمدير حتى يعرف متى تحتاج كلمة نوع جديدة كلياً
    إلى إضافتها للمعجم دون أن تختفي الأصناف من البوت.
    """
    try:
        import catalog_scope
        profile_getter = catalog_scope.get_item_profile
    except Exception:
        return []
    found: List[str] = []
    seen = set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        product = str(it.get("product") or "").strip()
        if not product:
            continue
        profile = profile_getter(it)
        if getattr(profile, "section", "") != "aquarium_supplies":
            continue
        specific = set(getattr(profile, "kinds", ())) - {
            "aquarium_supplies", "supplies",
        }
        if specific:
            continue
        if product not in seen:
            seen.add(product)
            found.append(product)
    return found


def format_unclassified_aquarium_report(
    items: Sequence[Any],
    limit: int = 6,
) -> str:
    names = find_unclassified_aquarium_items(items)
    if not names:
        return ""
    shown = names[:limit]
    suffix = f" (و{len(names) - len(shown)} غيرهم)" if len(names) > len(shown) else ""
    return (
        "ℹ️ *أصناف لوازم أسماك تحتاج تعريف نوع (تظهر كخيارات إضافية تلقائياً):* "
        + "، ".join(shown)
        + suffix
    )


__all__ = [
    "FishRule",
    "SetupPlan",
    "SetupRequest",
    "FISH_RULES",
    "ROLE_LABELS",
    "build_setup_plan",
    "build_setup_reply",
    "build_setup_whatsapp_message",
    "build_setup_whatsapp_url",
    "find_unclassified_aquarium_items",
    "format_setup_reply",
    "format_unclassified_aquarium_report",
    "parse_setup_request",
]
