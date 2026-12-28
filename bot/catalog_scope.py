"""فهم نطاق طلبات المخزون: القسم + نوع المنتج + نوع الحيوان.

الهدف من هذا الملف هو منع الاعتماد على تطابق الكلمة وحدها عند البحث في المخزون:
- «دراي للقطط» تعني طعاماً جافاً للقطط، وليس «دراي شامبو».
- «أحواض للسمك» تعني الأحواض نفسها، وليس «ديكور للحوض» أو «جرش أحواض».
- «ديكور للحوض» تعني الديكور، و«جرش أحواض» تعني الجرش.

الملف يعتمد على مكتبة بايثون القياسية وعلى دوال التطبيع الموجودة في shared_core،
ويُستورد من shared_core وقت التشغيل (وليس في أعلى الملف) لتجنب الاستيراد الدائري.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable, Optional, Sequence, Tuple

from shared_core import (
    detect_animal_types,
    is_food_category,
    is_live_bird_category,
    is_live_fish_category,
    normalize_arabic,
    token_forms,
)


# ==========================================
# أنواع المنتجات والأقسام
# ==========================================

ANIMAL_LABELS_AR = {
    "fish": "الأسماك",
    "cat": "القطط",
    "dog": "الكلاب",
    "bird": "الطيور",
    "turtle": "السلاحف",
    "rabbit": "الأرانب",
    "rodent": "القوارض",
}

_ANIMAL_PREP_AR = {
    "fish": "للأسماك",
    "cat": "للقطط",
    "dog": "للكلاب",
    "bird": "للطيور",
    "turtle": "للسلاحف",
    "rabbit": "للأرانب",
    "rodent": "للقوارض",
}

KIND_LABELS_AR = {
    "dry_food": "طعام جاف",
    "food": "طعام",
    "shampoo": "شامبو",
    "care": "عناية ونظافة",
    "tank": "أحواض",
    "tank_decor": "ديكور أحواض",
    "decor": "ديكور",
    "substrate": "جرش/حصى أحواض",
    "litter": "رمل",
    "filter": "فلاتر",
    "pump": "مضخات",
    "heater": "سخانات",
    "lighting": "إضاءة",
    "aerator": "أكسجين وتهوية",
    "skimmer": "سكيمر",
    "equipment": "معدات",
    "supplies": "مستلزمات",
    "aquarium_supplies": "لوازم أسماك",
    "cage": "أقفاص",
    "bowl": "أطباق/أوعية",
    "toy": "ألعاب",
    "bed": "بيوت/أسرّة",
    "carrier": "حاملات",
    "collar": "أطواق/حواجز",
    "plant": "نباتات",
    "live_fish": "أسماك حية",
    "live_bird": "طيور حية",
}

# أنواع يكون نوع الحيوان فيها قيداً إلزامياً (طعام القطط لا يطابق طعام الكلاب).
_STRICT_ANIMAL_KINDS = frozenset({"food", "dry_food"})

# أنواع/products ترتبط بالأحواض بطبيعتها؛ إن لم يُذكر حيوان تُعامل مع الأسماك.
_AQUARIUM_INHERENT_KINDS = frozenset(
    {
        "tank",
        "tank_decor",
        "substrate",
        "filter",
        "pump",
        "heater",
        "lighting",
        "aerator",
        "skimmer",
        "aquarium_supplies",
    }
)

# أنواع يُستفاد فيها من نوع الحيوان المذكور في سجل المحادثة للمتابعة.
_ANIMAL_SENSITIVE_KINDS = frozenset(
    {
        "dry_food",
        "food",
        "shampoo",
        "care",
        "litter",
        "cage",
        "toy",
        "bed",
        "carrier",
        "collar",
        "supplies",
    }
)


def _terms(raw_terms: Iterable[str]) -> dict:
    normalized = tuple(dict.fromkeys(normalize_arabic(t) for t in raw_terms if normalize_arabic(t)))
    singles = [t for t in normalized if " " not in t]
    phrases = tuple(t for t in normalized if " " in t)
    single_forms = frozenset().union(*(token_forms(t) for t in singles)) if singles else frozenset()
    return {"all": normalized, "single": single_forms, "phrases": phrases}


# ==========================================
# معجم الكلمات الدالة على نوع المنتج
# ==========================================

_HEAD_TERMS = {
    "shampoo": _terms(
        (
            "شامبو", "شامبو جاف", "دراي شامبو", "شامبو دراي", "غسول جاف",
            "شامبو قطط", "شامبو كلاب",
        )
    ),
    "care": _terms(
        (
            "عنايه", "نظافه", "تنظيف", "تجفيف", "بلسم", "فرشاه", "فرش",
            "مشط", "مقص", "اظافر", "منظف", "منظفات", "مطهر", "معطر",
            "مزيل رائحه", "بودره", "اسبراي", "عطر", "قطن", "مناديل",
            "منظف اذن", "غسول", "شاور", "صابون", "مبيض", "ملمع",
            # معالجات مياه الأحواض ومزيلات الكلور عناية وليست أحواضاً.
            "مزيل كلور", "مزيل الكلور", "مضاد كلور", "مضاد الكلور",
            "معالج مياه", "معالج ماء", "كلور", "كلورامين", "بكتيريا",
            "انزيمات", "صيانه",
        )
    ),
    "dry_food": _terms(
        (
            "دراي", "دراي فود", "dry", "dry food", "جاف", "طعام جاف",
            "اكل جاف", "غذاء جاف", "علف جاف", "فود جاف",
        )
    ),
    "food": _terms(
        (
            "طعام", "اطعمة", "غذاء", "علف", "اكل", "معلبات", "معلب",
            "وجبه", "وجبات", "كنز", "تريتس", "مكافات", "سناك", "لحم",
            "food", "snack", "treats",
        )
    ),
    "tank": _terms(
        (
            "حوض", "احواض", "تانك", "اكواريوم", "اكوابريوم", "aquarium", "tank",
        )
    ),
    "decor": _terms(
        (
            "ديكور", "ديكورات", "صخور", "صخره", "جذور", "خشب", "خلفيه",
            "خلفيات", "مغاره", "كهف", "قلعه", "سفينه", "تحفه", "زينه الحوض",
            "نبات صناعي", "نباتات صناعيه", "ديكور حوض", "ديكور احواض", "decor",
        )
    ),
    "substrate": _terms(
        (
            "جرش", "حصي", "حصوه", "حصباء", "زلط", "كورال", "اكواسويل", "aquasoil",
            "رمل اسماك", "رمل للاسماك", "رمل بحري", "رمل احواض",
            "رمل اسود", "بلاك ساند", "سن دولار", "سمسمه",
        )
    ),
    "sand": _terms(("رمل", "sand")),
    "soil": _terms(("تربه", "تراب", "بيتموس", "كوكوبيت")),
    "litter": _terms(
        (
            "ليتر", "ليتر بوكس", "لتر بوكس", "لتربوكس", "litter",
            "رمل قطط", "رمل للقطط", "رمل كلاب", "رمل للكلاب", "صندوق رمل",
        )
    ),
    "filter": _terms(
        (
            "فلتر", "فلاتر", "كانستر", "ميديا", "filter", "فوم", "اسفنج",
            "وسائط", "فيتر", "floss",
        )
    ),
    "pump": _terms(
        (
            "مضخه", "مضخات", "pump", "ايرليفت", "باور هيد", "راس مياه",
            "ماتور", "موتور", "يامب",
        )
    ),
    "heater": _terms(
        ("سخان", "سخانات", "هيتر", "heater", "ثرموستات", "ترموستات")
    ),
    "lighting": _terms(
        ("اضاءه", "اضاءات", "كشاف", "لمبه", "لمبات", "led", "light", "سبوت", "اناره")
    ),
    "aerator": _terms(
        ("اكسجين", "ايرستون", "موزع هواء", "مضخه هواء", "air pump")
    ),
    "skimmer": _terms(("سكيمر", "skimmer")),
    "equipment": _terms(
        (
            "معدات", "ادوات", "سيفون", "خرطوم", "خراطيم", "انابيب",
            "شبكه", "نت", "غطاء", "اغطيه", "حامل", "ستاند", "طاوله",
            "رف", "رفوف", "وصلات", "محبس", "صنابير", "ميزان",
        )
    ),
    "supplies": _terms(
        ("مستلزمات", "لوازم", "اكسسوارات", "اكسسوار", "حاجات", "تجهيزات")
    ),
    # أواني وأطباق الطعام مستلزمات وليست طعاماً (مثل «أطباق طعام بلاستيك»).
    "bowl": _terms(("طبق", "اطباق", "صحن", "صحون", "اوعيه", "اواني")),
    "cage": _terms(("قفص", "اقفاص", "cage")),
    "toy": _terms(("لعبه", "العاب", "toy", "toys")),
    "bed": _terms(("سرير", "بيت", "بيوت", "عش", "اعشاش", "bed")),
    "carrier": _terms(("حامله", "شنطه", "صندوق سفر", "carrier", "بوكس سفر")),
    "collar": _terms(("طوق", "سلسله", "حبل", "رباط", "collar", "leash", "حزام")),
    "plant": _terms(
        (
            "نبات", "نباتات", "شتله", "شتلات", "بذور", "بذره", "صبار",
            "كاكتوس", "بوتس", "مونستيرا", "plant", "plants", "زهور", "ورد",
        )
    ),
}

# مجموعات عامة: إذا جاء بعدها نوع محدد في نفس الجملة نعتمد النوع المحدد.
_GENERIC_GROUPS = frozenset({"supplies", "equipment"})

# أولوية عند تساوي موضع البداية (الأخص أولاً).
_HEAD_PRIORITY = {
    "shampoo": 0,
    "dry_food": 0,
    "tank": 1,
    "decor": 1,
    "substrate": 1,
    "litter": 1,
    "filter": 1,
    "pump": 1,
    "heater": 1,
    "lighting": 1,
    "aerator": 1,
    "skimmer": 1,
    "cage": 1,
    "bowl": 1,
    "toy": 1,
    "bed": 1,
    "carrier": 1,
    "collar": 1,
    "plant": 1,
    "care": 2,
    "food": 2,
    "equipment": 3,
    "supplies": 4,
    "sand": 5,
    "soil": 5,
}

_CARE_COMPOUND_PHRASES = frozenset(
    normalize_arabic(p)
    for p in (
        "دراي شامبو", "شامبو دراي", "شامبو جاف", "جاف شامبو",
        "غسول جاف", "دراي شامبو قطط", "دراي شامبو كلاب",
    )
)

_AQUARIUM_CONTEXT_TERMS = _terms(
    (
        "حوض", "احواض", "اكواريوم", "اكوابريوم", "تانك", "aquarium", "tank",
        "مائي", "مائيه", "aquatic", "اسماك", "سمك", "fish",
    )
)

_PREPOSITION_TOKENS = frozenset(
    normalize_arabic(w)
    for w in ("في", "ب", "ل", "على", "مع", "عن", "من", "داخل", "خارج", "عند", "لـ")
)

_PACKAGE_WORDS = frozenset(
    normalize_arabic(w)
    for w in (
        "كيس", "كيسين", "عبوه", "علبه", "شوال", "كرتونه", "برطمان",
        "باكو", "لفه", "زجاجه", "ازازه", "كيلو", "نص", "ربع", "قطعه", "حبه",
    )
)

_CONJUNCTION_REMAINDERS = frozenset(
    normalize_arabic(w) for w in ("كمان", "برضه", "ايضا", "تاني", "بس")
)

# عبارات عامة تعني طلب الكتالوج كله وليس منتجاً محدداً.
GENERAL_CATALOG_CUES = tuple(
    normalize_arabic(cue)
    for cue in (
        "عروض", "عرض", "المتاح", "قائمه", "قائمة", "كل المتوفر",
        "كل حاجه", "انواع", "اصناف", "منتجات", "اليوم", "الموجود",
        "متوفر اليوم",
    )
)

# عبارات استشارة/رعاية: لا تُعامل كسؤال كتالوج مباشر.
_ADVICE_CUES = tuple(
    normalize_arabic(cue)
    for cue in (
        "علاج", "مرض", "مريض", "مريضه", "اعراض", "تشخيص", "كيف", "ازاي",
        "طريقه", "خطوات", "افضل", "انسب", "ينفع", "مناسب", "يعيش", "تعيش",
        "توافق", "يتعايش", "مشكله", "عطل", "تسريب", "بيصوت", "بتنقط",
        "مبيفتحش", "امونيا", "نيتريت", "نترات", "درجه الحراره",
        "درجه حراره", "نتروجين", "دوره", "تفريخ", "تغذيه", "سعرات",
        "مفيد", "فوائد", "مكونات", "مسموح", "ممنوع", "حساسيه", "جرعه",
        "جرعات", "عايز انضف", "ازاي انضف", "طريقه التنظيف",
    )
)

_FOLLOWUP_CUES = frozenset(
    normalize_arabic(cue)
    for cue in (
        "بكام", "بكم", "كام", "سعر", "اسعار", "ثمن", "متوفر", "متوفره",
        "موجود", "متاح", "توفر", "عندكم", "عندك", "فيه", "يوجد", "منه",
        "منها", "تاني", "تانى", "برضه", "كمان", "وكم", "سعره", "سعرها",
    )
)


def _strip_flavor_terms(norm_text: str) -> str:
    text = re.sub(r"(?:بنكهه|بطعم|نكهه|طعم)\s+\S+", " ", norm_text or "")
    return re.sub(r"\s+", " ", text.replace("بالسمك", " ")).strip()


def _token_forms_with_conjunction(tok: str) -> set:
    """صور الكلمة مع دعم واو/فاء العطف الملتصقة مثل «وعناية» و«ورمل»."""
    forms = set(token_forms(tok))
    if len(tok) > 3 and tok[0] in ("و", "ف"):
        forms.update(token_forms(tok[1:]))
    return forms


def _has_term(norm_text: str, terms: dict) -> bool:
    if not norm_text:
        return False
    tokens = norm_text.split()
    single = terms["single"]
    for tok in tokens:
        if _token_forms_with_conjunction(tok) & single:
            return True
    for phrase in terms["phrases"]:
        if f" {phrase} " in f" {norm_text} ":
            return True
    return False


def _is_aquarium_context(norm_text: str) -> bool:
    return _has_term(_strip_flavor_terms(norm_text), _AQUARIUM_CONTEXT_TERMS)


_TANK_PRODUCT_PREFIXES = frozenset(
    normalize_arabic(w)
    for w in ("طقم", "كيت", "سيت", "مجموعه", "باكدج")
)


def _is_tank_context(
    raw_tokens: Sequence[str],
    index: int,
    *,
    product_name: bool = False,
) -> bool:
    """هل ذكر «الحوض» هنا سياق (للحوض/في الحوض/لحوض) وليس المنتج المطلوب؟"""
    raw = raw_tokens[index]
    if raw.startswith(("لل", "بال", "كال")) and len(raw) > 3:
        return True
    if len(raw) > 2 and raw[0] in ("ل", "ب", "ك"):
        rest = raw[1:]
        for phrase in _HEAD_TERMS["tank"]["all"]:
            if " " not in phrase and token_forms(rest) & token_forms(phrase):
                return True
    if index > 0:
        # في أسماء الأصناف: «الحوض/أحواض السمك» بعد كلمة منتج أخرى
        # (مثل «حصوة لزراعة الحوض» أو «مزيل كلور مياه أحواض السمك»)
        # سياق للمنتج وليس المنتج نفسه، إلا إذا كان الاسم «طقم/كيت حوض».
        if product_name and not all(
            tok in _TANK_PRODUCT_PREFIXES for tok in raw_tokens[:index]
        ):
            return True
        prev = raw_tokens[index - 1]
        if prev in _PREPOSITION_TOKENS:
            # «من أحواض» طلب للأحواض نفسها، بخلاف «من الحوض» الذي سياق.
            if prev == "من" and token_forms(raw) & _HEAD_TERMS["tank"]["single"]:
                if token_forms(raw) & token_forms("احواض"):
                    return False
            return True
        # «لوازم الحوض»/«مستلزمات أحواض» = لوازم للأسماك وليست أحواضاً.
        if _token_forms_with_conjunction(prev) & (
            _HEAD_TERMS["supplies"]["single"] | _HEAD_TERMS["equipment"]["single"]
        ):
            return True
    return False


def _first_group_match(
    work_tokens: Sequence[str],
    raw_tokens: Sequence[str],
    group: str,
    terms: dict,
    *,
    product_name: bool = False,
) -> Optional[int]:
    single = terms["single"]
    phrases = terms["phrases"]
    phrase_lengths = sorted({len(p.split()) for p in phrases}) if phrases else []
    for i, tok in enumerate(work_tokens):
        if tok == "__compound__":
            continue
        if group == "tank" and _is_tank_context(
            raw_tokens, i, product_name=product_name
        ):
            continue
        if token_forms(tok) & single:
            return i
        for length in phrase_lengths:
            if i + length <= len(work_tokens):
                segment = work_tokens[i : i + length]
                if any(part == "__compound__" for part in segment):
                    continue
                if " ".join(segment) in phrases:
                    return i
    return None


def _find_head_kind(
    norm_text: str,
    *,
    animals: Iterable[str] = (),
    aquarium_ctx: bool = False,
    product_name: bool = False,
) -> Optional[str]:
    """استخراج نوع المنتج الرئيسي من نص قصير (سؤال أو اسم منتج)."""
    tokens = normalize_arabic(norm_text).split()
    if not tokens:
        return None

    work = list(tokens)
    candidates = []

    # دمج عبارات العناية المركبة مثل «دراي شامبو» و«دراي الشامبو» قبل البحث
    # عن «دراي» كطعام؛ «دراي شامبو» عناية ونظافة وليس طعاماً.
    dry_forms = _HEAD_TERMS["dry_food"]["single"]
    shampoo_forms = _HEAD_TERMS["shampoo"]["single"]
    i = 0
    while i < len(tokens):
        matched_pair = False
        if i + 1 < len(tokens):
            pair = f"{tokens[i]} {tokens[i + 1]}"
            left_forms = _token_forms_with_conjunction(tokens[i])
            right_forms = _token_forms_with_conjunction(tokens[i + 1])
            is_dry_shampoo = pair in _CARE_COMPOUND_PHRASES or (
                (left_forms & dry_forms and right_forms & shampoo_forms)
                or (left_forms & shampoo_forms and right_forms & dry_forms)
            )
            if is_dry_shampoo:
                candidates.append((i, _HEAD_PRIORITY.get("shampoo", 0), "shampoo"))
                work[i] = "__compound__"
                work[i + 1] = "__compound__"
                i += 2
                matched_pair = True
        if not matched_pair:
            i += 1

    for group, terms in _HEAD_TERMS.items():
        pos = _first_group_match(
            work, tokens, group, terms, product_name=product_name
        )
        if pos is not None:
            candidates.append((pos, _HEAD_PRIORITY.get(group, 9), group))

    if not candidates:
        return None

    candidates.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    best_pos, _best_priority, best_group = candidates[0]

    # إذا كانت البداية كلمة عامة («مستلزمات»، «معدات») وبعدها نوع محدد
    # في نفس الجملة مثل «مستلزمات نظافة» نعتمد النوع المحدد.
    if best_group in _GENERIC_GROUPS:
        specific = [
            entry
            for entry in candidates
            if entry[2] not in _GENERIC_GROUPS and entry[0] >= best_pos
        ]
        if specific:
            specific.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
            best_group = specific[0][2]

    animal_set = set(animals or ())

    if best_group == "sand":
        if aquarium_ctx or "fish" in animal_set:
            return "substrate"
        return "litter"
    if best_group == "soil":
        return "substrate" if aquarium_ctx else "plant"
    if best_group == "decor":
        return "tank_decor" if aquarium_ctx else "decor"
    if best_group == "supplies":
        return "aquarium_supplies" if aquarium_ctx else "supplies"
    return best_group


# ==========================================
# تقسيم السؤال إلى طلبات فرعية (دراي + رمل مثلاً)
# ==========================================

def _all_trigger_forms() -> frozenset:
    forms = set()
    for terms in _HEAD_TERMS.values():
        forms.update(terms["single"])
    # أسماء الحيوانات حتى تُفصل «والكلاب» كطلب مستقل وتُضم لنوع الحيوان.
    for raw in (
        "قط", "قطه", "قطط", "قططي", "قطتي", "بسه", "بسي", "كلب", "كلبه",
        "كلاب", "كلابي", "كلبي", "جرو", "جراء", "سمك", "سمكه", "اسماك",
        "سمكي", "سمكتي", "طير", "طائر", "طيور", "عصفور", "عصافير", "بادجي",
        "كوكتيل", "كناري", "ببغاء", "سلحفاه", "سلاحف", "ارنب", "ارانب",
        "هامستر", "قوارض", "فار", "نبات", "نباتات",
    ):
        forms.update(token_forms(normalize_arabic(raw)))
    return frozenset(forms)


_SPLIT_TRIGGER_FORMS = _all_trigger_forms()


def _split_clauses(norm_text: str) -> list:
    tokens = norm_text.split()
    clauses = []
    current = []
    for i, tok in enumerate(tokens):
        if current and i > 0:
            if tok in ("و", "او"):
                clauses.append(current)
                current = []
                continue
            if tok in ("وكمان", "وبرضه", "وايضا", "ولا", "وتاني"):
                clauses.append(current)
                current = []
                continue
            if tok.startswith("و") and len(tok) > 2:
                rest = tok[1:]
                if rest in _CONJUNCTION_REMAINDERS:
                    clauses.append(current)
                    current = []
                    continue
                if token_forms(rest) & _SPLIT_TRIGGER_FORMS:
                    clauses.append(current)
                    current = [rest]
                    continue
                if (
                    rest in _PACKAGE_WORDS
                    and i + 1 < len(tokens)
                    and token_forms(tokens[i + 1])
                    & (
                        _HEAD_TERMS["substrate"]["single"]
                        | _HEAD_TERMS["sand"]["single"]
                        | _HEAD_TERMS["litter"]["single"]
                    )
                ):
                    clauses.append(current)
                    current = [rest]
                    continue
        current.append(tok)
    if current:
        clauses.append(current)
    return clauses


def _classify_clause(clause_norm: str) -> Tuple[Optional[str], frozenset, bool]:
    animals = set(detect_animal_types(clause_norm))
    aquarium_ctx = _is_aquarium_context(clause_norm)
    kind = _find_head_kind(
        clause_norm,
        animals=animals,
        aquarium_ctx=aquarium_ctx,
    )
    if kind and aquarium_ctx and not animals:
        animals.add("fish")
    return kind, frozenset(animals), aquarium_ctx


# ==========================================
# بناء نطاق السؤال
# ==========================================

@dataclass(frozen=True)
class CatalogFacet:
    kind: str
    animals: frozenset = frozenset()


@dataclass(frozen=True)
class CatalogScope:
    query: str
    facets: Tuple[CatalogFacet, ...] = ()
    animals: frozenset = frozenset()
    is_catalog_question: bool = False
    is_advice: bool = False
    general_catalog: bool = False
    needs_animal_clarification: bool = False
    is_mixed: bool = False
    inherited_from_history: bool = False

    @property
    def kinds(self) -> frozenset:
        return frozenset(f.kind for f in self.facets)

    @property
    def has_product_scope(self) -> bool:
        return bool(self.facets)

    @property
    def food_only(self) -> bool:
        return bool(self.facets) and all(
            f.kind in ("food", "dry_food") for f in self.facets
        )


def _history_user_texts(history: Any, max_messages: int = 24) -> list:
    if not history:
        return []
    try:
        messages = list(history)[-max_messages:]
    except TypeError:
        return []
    texts = []
    for item in messages:
        if isinstance(item, dict):
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "").strip()
        elif isinstance(item, str):
            role, content = "user", item.strip()
        else:
            continue
        if role in ("user", "human") and content and not content.startswith("[صورة"):
            texts.append(content)
    return texts


def _history_animal_types(history: Any) -> set:
    for content in reversed(_history_user_texts(history)):
        types = detect_animal_types(content)
        if types:
            return types
    return set()


def _last_user_scope(history: Any) -> Optional[CatalogScope]:
    for content in reversed(_history_user_texts(history)):
        if _is_general_catalog(content) or _is_advice_query(content):
            continue
        scope = _resolve_scope_core(content, history=None, allow_history=False)
        if scope.facets:
            return scope
    return None


def _is_general_catalog(text: str) -> bool:
    norm = normalize_arabic(text or "")
    return any(cue in norm for cue in GENERAL_CATALOG_CUES)


def _is_advice_query(text: str) -> bool:
    norm = normalize_arabic(text or "")
    if not norm:
        return False
    for cue in _ADVICE_CUES:
        if " " in cue:
            if cue in norm:
                return True
        elif cue in norm.split() or (len(cue) >= 4 and cue in norm):
            return True
    return False


def _is_followup_candidate(norm: str) -> bool:
    tokens = [t for t in norm.split() if len(t) >= 2]
    if not tokens:
        return False
    if any(tok in _FOLLOWUP_CUES for tok in tokens):
        return True
    return len(tokens) <= 2


def _resolve_scope_core(
    query: str,
    *,
    history: Any = None,
    allow_history: bool = True,
) -> CatalogScope:
    raw_norm = normalize_arabic(query or "")
    if not raw_norm:
        return CatalogScope(query="")

    clauses = _split_clauses(raw_norm)
    facet_records = []
    stray_animals = set()

    for clause in clauses:
        clause_norm = " ".join(clause)
        if not clause_norm:
            continue
        kind, animals, _ctx = _classify_clause(clause_norm)
        if kind:
            facet_records.append({"kind": kind, "animals": set(animals)})
        elif animals:
            if facet_records:
                facet_records[-1]["animals"].update(animals)
            else:
                stray_animals.update(animals)

    # لو جاء نوع الحيوان بعد كل الطلبات («دراي ورمل للقطط») يورَّث للطلبات التي لم تحدده.
    if len(facet_records) > 1:
        for idx, record in enumerate(facet_records):
            if record["animals"]:
                continue
            other_animals = set()
            for other_idx, other in enumerate(facet_records):
                if other_idx != idx:
                    other_animals.update(other["animals"])
            if other_animals:
                record["animals"].update(other_animals)

    if stray_animals:
        for record in facet_records:
            if not record["animals"]:
                record["animals"].update(stray_animals)

    if facet_records and allow_history and history:
        hist_animals = _history_animal_types(history)
        if hist_animals:
            for record in facet_records:
                if not record["animals"] and record["kind"] in _ANIMAL_SENSITIVE_KINDS:
                    record["animals"].update(hist_animals)

    inherited = False
    if (
        not facet_records
        and allow_history
        and history
        and not _is_general_catalog(query)
        and not _is_advice_query(query)
        and _is_followup_candidate(raw_norm)
    ):
        prev_scope = _last_user_scope(history)
        if prev_scope and prev_scope.facets:
            current_animals = set(detect_animal_types(raw_norm))
            for facet in prev_scope.facets:
                facet_records.append(
                    {
                        "kind": facet.kind,
                        "animals": set(current_animals or facet.animals),
                    }
                )
            inherited = True

    facets = []
    seen = set()
    for record in facet_records:
        animals = frozenset(record["animals"])
        key = (record["kind"], animals)
        if key in seen:
            continue
        seen.add(key)
        facets.append(CatalogFacet(kind=record["kind"], animals=animals))

    explicit_animals = set(detect_animal_types(raw_norm))
    for facet in facets:
        explicit_animals.update(facet.animals)

    needs_clarification = any(
        facet.kind in _STRICT_ANIMAL_KINDS and not facet.animals
        for facet in facets
    )
    general_catalog = _is_general_catalog(query) and not facets
    advice = _is_advice_query(query)
    catalog_question = bool(facets) and not advice and not general_catalog

    return CatalogScope(
        query=query,
        facets=tuple(facets),
        animals=frozenset(explicit_animals),
        is_catalog_question=catalog_question,
        is_advice=advice,
        general_catalog=general_catalog,
        needs_animal_clarification=needs_clarification,
        is_mixed=len({f.kind for f in facets}) > 1,
        inherited_from_history=inherited,
    )


def resolve_catalog_query(query: str, history: Any = None) -> CatalogScope:
    """فهم نطاق طلب العميل من رسالته الحالية وسجل المحادثة."""
    return _resolve_scope_core(query, history=history, allow_history=True)


def describe_scope_ar(scope: CatalogScope) -> str:
    """وصف عربي مختصر لنطاق الطلب يُعرض للنموذج وفي الردود المباشرة."""
    parts = []
    for facet in scope.facets:
        base = KIND_LABELS_AR.get(facet.kind, facet.kind)
        animals = sorted(a for a in facet.animals if a)
        if animals:
            if (
                facet.kind
                in ("tank", "tank_decor", "substrate", "aquarium_supplies")
                and animals == ["fish"]
            ):
                label = base
            else:
                prep = " و".join(_ANIMAL_PREP_AR.get(a, a) for a in animals)
                label = f"{base} {prep}"
        else:
            label = base
        if label not in parts:
            parts.append(label)
    return " و".join(parts) if parts else "غير محدد"


# ==========================================
# تصنيف أصناف المخزون
# ==========================================

@dataclass(frozen=True)
class ItemProfile:
    kinds: frozenset = frozenset()
    animals: frozenset = frozenset()
    section: str = "general"
    is_food: bool = False
    is_dry_food: bool = False
    is_tank: bool = False


_SECTION_TERMS = {
    "care": _terms(("نظافه", "عنايه", "شامبو", "تجفيف", "صيدليه", "علاج")),
    "litter": _terms(("ليتر", "لتر بوكس", "رمل قطط")),
    "aquarium": _terms(("اسماك", "اكواريوم", "احواض", "معدات", "اسماك الزينه")),
    "supplies_scope": _terms(("لوازم", "مستلزمات", "معدات", "اكسسوارات")),
    "plants": _terms(("نبات", "نباتات", "شتل", "بذور", "زراعه")),
    "accessories": _terms(("مستلزمات", "اكسسوارات", "ادوات")),
}


def _section_for_category(category: str) -> str:
    cat = normalize_arabic(category or "")
    if not cat:
        return "general"
    if is_live_fish_category(category):
        return "live_fish"
    if is_live_bird_category(category):
        return "live_bird"
    if is_food_category(category):
        return "food"
    if _has_term(cat, _SECTION_TERMS["care"]):
        return "care"
    if _has_term(cat, _SECTION_TERMS["litter"]):
        return "litter"
    if _has_term(cat, _SECTION_TERMS["aquarium"]) and _has_term(
        cat, _SECTION_TERMS["supplies_scope"]
    ):
        return "aquarium_supplies"
    if _has_term(cat, _SECTION_TERMS["plants"]):
        return "plants"
    if _has_term(cat, _SECTION_TERMS["accessories"]):
        return "accessories"
    if _has_term(cat, _SECTION_TERMS["aquarium"]):
        return "aquarium_supplies"
    return "general"


def _text_has_explicit_food_noun(name_norm: str) -> bool:
    food_nouns = _terms(
        ("طعام", "اطعمة", "غذاء", "علف", "اكل", "معلبات", "معلب", "وجبه", "وجبات", "كنز", "تريتس")
    )
    return _has_term(name_norm, food_nouns)


@lru_cache(maxsize=4096)
def _classify_fields(
    product: str,
    category: str,
    aliases: str,
    notes: str,
    specs: str,
) -> ItemProfile:
    product_norm = normalize_arabic(product or "")
    category_norm = normalize_arabic(category or "")
    alias_norm = normalize_arabic(aliases or "")
    notes_norm = normalize_arabic(notes or "")
    specs_norm = normalize_arabic(specs or "")
    name_norm = f"{product_norm} {alias_norm}".strip()
    full_norm = " ".join(p for p in (name_norm, notes_norm, specs_norm, category_norm) if p)

    section = _section_for_category(category or "")
    animals = set(detect_animal_types(full_norm))
    flavor_clean_name = _strip_flavor_terms(name_norm)
    flavor_clean_context = _strip_flavor_terms(full_norm)
    aquarium_ctx = (
        section == "aquarium_supplies"
        or _has_term(flavor_clean_name, _AQUARIUM_CONTEXT_TERMS)
        or _has_term(flavor_clean_context, _AQUARIUM_CONTEXT_TERMS)
    )

    head = _find_head_kind(
        flavor_clean_name,
        animals=animals,
        aquarium_ctx=aquarium_ctx,
        product_name=True,
    )
    if head is None and section in ("aquarium_supplies", "accessories"):
        # أسماء تجارية لا تحتوي كلمة نوع: نستخدم القسم كاحتياطي.
        head = None

    # إذا كان القسم «عناية» والاسم مجرد «دراي» بلا اسم طعام صريح فهو عناية وليس طعاماً.
    if (
        head in ("dry_food", "food")
        and section == "care"
        and not _text_has_explicit_food_noun(name_norm)
    ):
        head = "care"

    tags = set()

    def _add(kind: str):
        tags.add(kind)

    if head == "dry_food":
        _add("food")
        _add("dry_food")
    elif head == "food":
        _add("food")
    elif head == "shampoo":
        _add("shampoo")
        _add("care")
        _add("supplies")
    elif head == "care":
        _add("care")
        _add("supplies")
    elif head == "tank":
        _add("tank")
        _add("aquarium_supplies")
        _add("supplies")
    elif head == "tank_decor":
        _add("decor")
        _add("tank_decor")
        _add("aquarium_supplies")
        _add("supplies")
    elif head == "decor":
        _add("decor")
        _add("supplies")
        if not aquarium_ctx:
            _add("accessories")
    elif head == "substrate":
        _add("substrate")
        _add("aquarium_supplies")
        _add("supplies")
    elif head in ("filter", "pump", "heater", "lighting", "aerator", "skimmer"):
        _add(head)
        _add("equipment")
        _add("supplies")
        _add("aquarium_supplies")
    elif head == "equipment":
        _add("equipment")
        _add("supplies")
        if aquarium_ctx:
            _add("aquarium_supplies")
    elif head == "supplies":
        _add("supplies")
        if aquarium_ctx:
            _add("aquarium_supplies")
        else:
            _add("accessories")
    elif head in ("cage", "toy", "bed", "carrier", "collar", "bowl"):
        _add(head)
        _add("supplies")
        _add("accessories")
        if head == "bowl" and aquarium_ctx:
            _add("aquarium_supplies")
    elif head == "litter":
        _add("litter")
        _add("supplies")
        _add("accessories")
    elif head == "plant":
        _add("plant")
        _add("plants")

    # احتياطي القسم عند غياب كلمة نوع واضحة في الاسم.
    if not tags:
        if section == "food":
            _add("food")
        elif section == "care":
            _add("care")
            _add("supplies")
        elif section == "litter":
            _add("litter")
            _add("supplies")
            _add("accessories")
        elif section == "aquarium_supplies":
            _add("aquarium_supplies")
            _add("supplies")
        elif section == "accessories":
            _add("accessories")
            _add("supplies")
        elif section == "plants":
            _add("plant")
            _add("plants")
    else:
        # دعم إضافي من القسم دون تجاوز نوع المنتج المستخرج من الاسم.
        if section == "care":
            _add("care")
            _add("supplies")
        elif section == "aquarium_supplies":
            _add("aquarium_supplies")
            _add("supplies")
        elif section == "accessories" and "litter" not in tags:
            _add("accessories")
            _add("supplies")
        elif section == "litter":
            _add("litter")
            _add("supplies")
        elif section == "plants" and head is None:
            _add("plant")
            _add("plants")

    if section in ("live_fish", "live_bird"):
        _add(section)

    if aquarium_ctx and not animals and tags & (
        _AQUARIUM_INHERENT_KINDS | {"food", "care"}
    ):
        if not (head in ("food", "dry_food", "care", "shampoo") and not _has_term(flavor_clean_name, _AQUARIUM_CONTEXT_TERMS)):
            animals.add("fish")

    if not animals and tags & _AQUARIUM_INHERENT_KINDS:
        animals.add("fish")

    return ItemProfile(
        kinds=frozenset(tags),
        animals=frozenset(animals),
        section=section,
        is_food="food" in tags,
        is_dry_food="dry_food" in tags,
        is_tank="tank" in tags,
    )


def get_item_profile(item: Any) -> ItemProfile:
    """ملف تصنيف الصنف: النوع + نوع الحيوان + القسم."""
    if not isinstance(item, dict):
        return ItemProfile()
    return _classify_fields(
        str(item.get("product") or ""),
        str(item.get("category") or "عام"),
        str(item.get("aliases") or ""),
        str(item.get("notes") or ""),
        str(item.get("specs") or ""),
    )


# ==========================================
# مطابقة الأصناف مع النطاق
# ==========================================

def _profile_matches_facet(profile: ItemProfile, facet: CatalogFacet) -> bool:
    if facet.kind not in profile.kinds:
        return False
    if facet.animals:
        if profile.animals:
            if not (profile.animals & facet.animals):
                return False
        elif facet.kind in _STRICT_ANIMAL_KINDS:
            return False
    return True


def _contains_phrase(haystack: str, needle: str) -> bool:
    if not haystack or not needle:
        return False
    return f" {needle} " in f" {haystack} "


def _contains_phrase_loose(haystack_norm: str, needle_norm: str) -> bool:
    """مطابقة عبارة مع مراعاة أل/لل/واو العطف في كلمات الاستعلام."""
    if not haystack_norm or not needle_norm:
        return False
    if _contains_phrase(haystack_norm, needle_norm):
        return True
    needle_tokens = needle_norm.split()
    haystack_variants = [
        _token_forms_with_conjunction(tok) for tok in haystack_norm.split()
    ]
    size = len(needle_tokens)
    if size == 0 or size > len(haystack_variants):
        return False
    needle_forms = [
        _token_forms_with_conjunction(tok) for tok in needle_tokens
    ]
    for start in range(len(haystack_variants) - size + 1):
        if all(
            haystack_variants[start + i] & needle_forms[i]
            for i in range(size)
        ):
            return True
    return False


def _item_exact_score(item: dict, query_norm: str) -> float:
    product_norm = normalize_arabic(item.get("product", ""))
    if len(product_norm) >= 3 and _contains_phrase_loose(query_norm, product_norm):
        return 3.0
    for alias in re.split(r"[,،;؛/\n]+", str(item.get("aliases") or "")):
        alias_norm = normalize_arabic(alias.strip())
        if len(alias_norm) >= 3 and _contains_phrase_loose(query_norm, alias_norm):
            return 2.5
    return 0.0


def select_items_for_scope(
    items: Sequence[Any],
    scope: CatalogScope,
    query: str = "",
) -> list:
    """إرجاع الأصناف الداخلة في نطاق الطلب فقط، مرتبة بالأكثر ملاءمة."""
    if not scope.facets:
        return []
    q_norm = normalize_arabic(query or scope.query or "")
    scored = []
    for idx, item in enumerate(items or []):
        if not isinstance(item, dict) or not str(item.get("product") or "").strip():
            continue
        profile = get_item_profile(item)
        exact = _item_exact_score(item, q_norm)
        matched = False
        match_score = 0.0
        for facet in scope.facets:
            if _profile_matches_facet(profile, facet):
                matched = True
                animal_bonus = 1.5 if (facet.animals and profile.animals & facet.animals) else 0.0
                match_score = max(match_score, 2.0 + animal_bonus)
        if not matched and exact <= 0:
            continue
        score = match_score
        if exact:
            score += 12.0 + exact * 3.0
        if item.get("available"):
            score += 2.0
        scored.append((score, idx, item))
    scored.sort(key=lambda entry: (-entry[0], entry[1]))
    return [item for _score, _idx, item in scored]


__all__ = [
    "CatalogFacet",
    "CatalogScope",
    "ItemProfile",
    "KIND_LABELS_AR",
    "describe_scope_ar",
    "get_item_profile",
    "resolve_catalog_query",
    "select_items_for_scope",
]
