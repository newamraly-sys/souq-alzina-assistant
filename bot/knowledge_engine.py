"""محرك قاعدة المعرفة لمحل «سوق الزينة».

يعتمد هذا الملف على مكتبة بايثون القياسية فقط ليعمل داخل:
- تطبيق Streamlit.
- بوت واتساب على Vercel Serverless.
- بوت واتساب على Render.

الفكرة:
1. تُقرأ قائمة المراجع المعتمدة من ``knowledge/manifest.json``.
2. يُقسَّم كل مرجع إلى مقاطع موضوعية حسب العناوين (Markdown headings).
3. يُبنى فهرس BM25 خفيف في الذاكرة عند أول استخدام.
4. يُسترجَع أعلى عدد من المقاطع المرتبطة بسؤال العميل مع احترام:
   - تطبيع النص العربي وفهم بعض ألفاظ اللهجة المصرية.
   - مرادفات الأنواع والأسماء العلمية والإنجليزية.
   - توجيه المجال (قطط/كلاب/طيور/أسماك/نباتات...) لمنع الخلط بين التخصصات.
   - ميزانية الأحرف المناسبة لكل قناة.
   - حد أدنى للثقة؛ فلا تُمرَّر معلومات غير موثقة للنموذج.

المراجع التي حالتها في البيان ليست ``approved`` أو ``internal_review`` لا تُستخدم في الإجابة.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


BOT_DIR = Path(__file__).resolve().parent
KNOWLEDGE_DIR = BOT_DIR / "knowledge"
MANIFEST_PATH = KNOWLEDGE_DIR / "manifest.json"

ARABIC_DIGITS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)

# حالات المراجعة المقبولة للاستخدام في الإنتاج.
ALLOWED_REVIEW_STATUSES = {"approved", "internal_review"}

# الحد الأدنى التقريبي لدرجة BM25 لقبول المقطع.
MIN_RELEVANCE_SCORE = 0.6

# الحد الأقصى لطول المقطع قبل تقسيمه إضافياً.
MAX_CHUNK_CHARS = 1100
CHUNK_OVERLAP_CHARS = 120

# ==========================================
# تطبيع النص العربي
# ==========================================

_DIACRITICS_RE = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
# نستخدم \W فقط حتى تُحذف علامات الترقيم العربية (؟ ، ؛) ولا تلتصق بالكلمات.
_NON_WORD_RE = re.compile(r"[\W_]+", re.UNICODE)


def normalize_arabic(text: Any) -> str:
    """تطبيع النص العربي للبحث: إزالة التشكيل وتوحيد الهمزات والتاء المربوطة."""
    if text is None:
        return ""
    t = unicodedata.normalize("NFKC", str(text)).casefold()
    t = t.translate(ARABIC_DIGITS)
    t = t.replace("ـ", "")
    t = _DIACRITICS_RE.sub("", t)
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")
    t = re.sub(r"[أإآٱ]", "ا", t)
    t = t.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    t = _NON_WORD_RE.sub(" ", t)
    return " ".join(t.split())


_STOPWORDS = frozenset(
    normalize_arabic(w)
    for w in (
        "في", "من", "على", "عن", "الى", "إلى", "الى", "ما", "ماذا", "هل",
        "هو", "هي", "هم", "انا", "أنا", "انت", "أنت", "نحن", "هذا", "هذه",
        "ذلك", "تلك", "التي", "الذي", "الذين", "لو", "لولا", "اذا", "إذا",
        "او", "أو", "و", "ثم", "لكن", "بل", "حتى", "مع", "عند", "عندي",
        "عندك", "عندكم", "فيه", "فيها", "فيهم", "منه", "منها", "به", "بها",
        "كيف", "ازاي", "إزاي", "ليه", "لماذا", "متى", "اين", "أين", "كام",
        "بكام", "بكم", "كم", "ايه", "إيه", "اي", "أي", "يا", "من فضلك",
        "لو سمحت", "ممكن", "اريد", "أريد", "عايز", "عايزه", "عاوز",
        "عايزة", "مش", "لا", "غير", "كل", "بعض", "أيضا", "ايضا", "جدا",
        "جداً", "عنده", "عندها", "عندهم", "عندنا", "معاه", "معاها",
        "معاهم", "معايا", "ده", "دي", "كده", "كدا", "بس", "عشان",
        "علشان", "برضه", "دلوقتي", "النهارده", "بعد", "قبل", "the", "a", "an", "is", "are", "to", "of", "for", "and",
        "or", "in", "on", "with", "how", "what", "why", "can", "do", "does",
        "i", "my", "me", "please",
    )
    if normalize_arabic(w)
)


def _tokenize(text: Any, drop_stopwords: bool = True) -> List[str]:
    norm = normalize_arabic(text)
    if not norm:
        return []
    tokens: List[str] = []
    for raw in norm.split():
        forms = _token_variants(raw)
        if drop_stopwords:
            forms = [f for f in forms if f not in _STOPWORDS and len(f) > 1]
        tokens.extend(forms or [raw])
    return tokens


def _token_variants(token: str) -> List[str]:
    """إرجاع صور خفيفة للكلمة: أصلها، وبدون أل/لل وبعض صيغ اللهجة المصرية."""
    variants = [token]
    current = token

    # حروف عطف/جر ملتصقة شائعة (و/ف/ب/ل/ك) مع أل التعريف فقط:
    # «والحوض» <- «الحوض» <- «حوض»، «بالفلتر» <- «الفلتر» <- «فلتر».
    # لا نقص حرفاً من كلمة مجردة مثل «فايتر» أو «فلتر» (تجنب «ايتر»/«لتر»).
    if len(current) > 3 and current.startswith(("و", "ف", "ب", "ل", "ك")):
        stripped = current[1:]
        if stripped.startswith("ال") and len(stripped) > 3:
            variants.append(stripped)
            current = stripped

    if len(current) > 3 and current.startswith("ال"):
        variants.append(current[2:])
        current = current[2:]

    # «للبيع» -> «بيع»، «للانوبياس» -> «انوبياس».
    if len(current) > 4 and current.startswith("لل"):
        variants.append(current[2:])

    # أفعال مضارع مصرية مسبوقة بباء: بيتبول -> يتبول -> تبول، بياكل -> ياكل -> اكل.
    # نستثني الصفات مثل «بيضاء» (ب + يضاء) حتى لا تُختصر إلى «ضاء».
    if (
        len(token) >= 5
        and token.startswith("ب")
        and token[1] in "يتنأ"
        and not token.endswith("اء")
    ):
        rest = token[1:]
        variants.append(rest)
        if len(rest) >= 4:
            variants.append(rest[1:])

    # لواحق ضمائر/جمع شائعة: عينيها -> عيني -> عين، بطنها -> بطن، نباتات -> نبات.
    for suffix in ("ها", "هم", "هن", "كم", "كن", "نا"):
        if len(current) > len(suffix) + 2 and current.endswith(suffix):
            base = current[: -len(suffix)]
            variants.append(base)
            if base.endswith(("ي", "ت")) and len(base) > 3:
                variants.append(base[:-1])
            break
    # هاء الضمير/التاء المربوطة: أنفه -> أنف، سمكة -> سمك، حيوية -> حيوي.
    # نستثني «المياه/الوجوه» وما شابه حتى لا تُختصر إلى «الميا/الوجو».
    if (
        len(current) > 3
        and current.endswith("ه")
        and not current.endswith(("اه", "وه"))
    ):
        base = current[:-1]
        if len(base) >= 3 and not base.endswith(("ا", "و", "ى")):
            variants.append(base)
    for suffix in ("ات", "ين", "ون"):
        if len(current) >= 6 and current.endswith(suffix):
            variants.append(current[: -len(suffix)])
            break

    return list(dict.fromkeys(variants))


# ==========================================
# مرادفات الأنواع والمصطلحات الشائعة
# ==========================================

# كل مجموعة: أي لفظ منها في السؤال يوسّع البحث ببقية الألفاظ.
# تُطبَّع الألفاظ تلقائياً عند التحميل.
_RAW_SYNONYM_GROUPS: Sequence[Sequence[str]] = (
    ("جولدن فيش", "جولد فيش", "جولدفيش", "سمك ذهبي", "goldfish", "carassius auratus"),
    ("فايتر", "بيتا", "betta", "siamese fighting fish"),
    ("جوبي", "guppy", "poecilia reticulata"),
    ("مولي", "molly", "poecilia"),
    ("بلاتي", "platy", "xiphophorus maculatus"),
    ("سوردتيل", "ابو سيف", "swordtail"),
    ("انجل فيش", "انجل", "ملاك", "angelfish", "pterophyllum"),
    ("اوسكار", "oscar", "astronotus"),
    ("ديسكس", "discus", "symphysodon"),
    ("نيون تترا", "نيون", "neon tetra", "paracheirodon"),
    ("تترا", "tetra"),
    ("كوريدوراس", "كوري", "corydoras", "cory catfish"),
    ("بليكو", "pleco", "plecostomus", "بريستلنوز"),
    ("اوتوسينكلس", "otocinclus", "otto"),
    ("كوي", "koi", " Cyprinus carpio"),
    ("سيكلد", "سيكليد", "cichlid", "cichlids"),
    ("جادج", "pleco", "بليكو"),
    ("جمبري", "شريمب", "روبيان", "shrimp", "neocaridina", "caridina"),
    ("حلزون", "قواقع", "قوقعة", "snail", "snails", "نيرايت", "نيريت"),
    ("بادجي", "ببغاء استرالي", "درة", "budgie", "budgerigar", "parakeet", "melopsittacus"),
    ("كوكتيل", "cockatiel", "nymphicus"),
    ("كناري", "canary", "serinus"),
    ("روز", "فيشر", "lovebird", "agapornis"),
    ("ببغاء", "بغبغان", "parrot", "parrots"),
    ("عصفور", "عصافير", "طيور", "طير", "bird", "birds"),
    ("قط", "قطه", "قطط", "بسه", "بسي", "cat", "cats", "kitten", "kittens"),
    ("كلب", "كلاب", "جرو", "جراء", "dog", "dogs", "puppy", "puppies"),
    ("سلحفاه", "سلحفاة", "سلاحف", "ترتل", "turtle", "turtles", "tortoise"),
    ("ارنب", "ارانب", "rabbit", "rabbits", "bunny"),
    ("هامستر", "قوارض", "فار", "hamster", "hamsters", "rodent", "rodents"),
    ("نبات مائي", "نباتات مائية", "aquatic plant", "aquatic plants"),
    ("نبات منزلي", "نباتات منزلية", "نبات زينة", "نباتات زينة", "houseplant", "houseplants", "indoor plants"),
    ("طحالب", "طحلب", "algae", "alga"),
    ("تسميد", "سماد", "fertilizer", "fertiliser"),
    ("تطعيم", "تطعيمات", "vaccine", "vaccination", "vaccinations"),
    ("تسمم", "سميه", "سموم", "poisoning", "toxic", "poison"),
    ("نقط بيضاء", "بقع بيضاء", "ايك", "ich", "white spot"),
    ("تعفن زعانف", "fin rot"),
    ("استسقاء", "dropsy"),
    ("انتفاخ المثانه", "مثانه هوائيه", "swim bladder"),
    ("دوره نتروجينيه", "دوره المياه", "cycling", "nitrogen cycle", "تاسيس الحوض"),
    ("فلتر", "فلاتر", "filter", "filtration"),
    ("سخان", "heater"),
    ("تبني", "تبنى", "للتبني", "adoption", "adopt"),
    ("بيع", "للبيع", "نبيع", "تبيع", "تبيعوا", "تبيعون", "شراء", "اشتري", "أشتري", "buy", "sale", "sell"),
    ("سام", "سامة", "سمية", "سموم", "toxic", "poison", "poisonous"),
    ("ضربة شمس", "ضربة حرارة", "ضربة الحرارة", "heat stroke", "ضربة حرارية"),
    ("مقفول", "مقفولة", "مغلقة", "مغمضة", "closed"),
    ("تبول", "بيتبول", "يبول", "التبول", "بول"),
    ("بوتس", "pothos", "epipremnum"),
    ("مونستيرا", "monstera"),
    ("زاميا", "zz plant", "zamioculcas"),
    ("سانسيفيريا", "snake plant"),
    ("مش بياكل", "لا ياكل", "توقف عن الاكل", "رفض الاكل", "فقدان الشهية", "امتناع عن الاكل", "not eating"),
    ("استبدال", "استرجاع", "تبديل", "exchange", "return"),
    ("توصيل", "دليفري", "شحن", "delivery", "shipping"),
    ("مواعيد", "مواعيد العمل", "ساعات العمل", "hours", "opening hours"),
    ("ماء", "مياه", "شرب", "water"),
    ("دواء", "أدوية", "دوا", "علاج", "جرعة", "جرعات", "بروتوكول", "وصفة", "روشتة", "medication", "dose", "dosage"),
    ("مضاد حيوي", "مضادات حيوية", "مضاد حيوى", "antibiotic", "antibiotics"),
    ("بنادول", "باراسيتامول", "سيتال", "paracetamol", "acetaminophen"),
    ("ايبوبروفين", "بروفين", "brufen", "ibuprofen"),
    ("ميثيلين أزرق", "ميثيلين ازرق", "برمنجنات", "methylene blue"),
    ("كلور", "كلورامين", "chlorine", "chloramine"),
    ("خرم انفه", "ثقب في الراس", "ثقوب في الراس", "hole in the head", "hexamita"),
)

_SYNONYM_GROUPS: List[Tuple[str, ...]] = [
    tuple(normalize_arabic(x) for x in group if normalize_arabic(x))
    for group in _RAW_SYNONYM_GROUPS
]


def _expand_query_tokens(tokens: Sequence[str], normalized_query: str) -> List[str]:
    """إضافة مرادفات المجموعات المطابقة لعبارات السؤال."""
    extra: List[str] = []
    for group in _SYNONYM_GROUPS:
        matched = False
        for alias in group:
            if len(alias) >= 3 and alias in normalized_query:
                matched = True
                break
        if not matched:
            continue
        for alias in group:
            extra.extend(_token_variants(alias))
    # إزالة التكرار مع الحفاظ على الترتيب.
    return list(dict.fromkeys(list(tokens) + extra))


# ==========================================
# كشف المجال لتوجيه البحث
# ==========================================

_RAW_DOMAIN_TERMS: Dict[str, Sequence[str]] = {
    "fish": (
        "سمك", "سمكه", "اسماك", "حوض", "احواض", "فلتر", "فلاتر", "سخان",
        "مضخه", "امونيا", "نيتريت", "نترات", "ph", "دوره", "نتروجين",
        "تترا", "جوبي", "فايتر", "بيتا", "مولي", "بلاتي", "سوردتيل",
        "انجل", "اوسكار", "ديسكس", "كوريدوراس", "بليكو", "جولدن", "جولد",
        "كوي", "سيكلد", "سيكليد", "جورامي", "بارب", "دانويو", "راسبورا",
        "نيون", "كاردينال", "زريعه", "تفريخ", "تفريخ", "حوض سمك", "fish",
        "aquarium", "goldfish", "guppy", "betta", "tetra", "cichlid",
        "نقط بيضاء", "نقط بيضا", "ايك", "تعفن الزعانف", "تعفن زعانف",
        "استسقاء", "مثانه هوائيه", "خياشيم", "زعانف", "قشور", "عائمه",
        "مقلوبه", "ثقب في الراس", "ثقوب في الراس", "خرم انفه",
    ),
    "aquatic": (
        "نبات مائي", "نباتات مائية", "طحالب", "طحلب", "جمبري", "شريمب",
        "روبيان", "حلزون", "قواقع", "قوقعه", "نيرايت", "نيريت", "انوبياس",
        "جافا فيرن", "جافا موس", "فاليسنيريا", "سيوارد", "co2", "aquasoil",
        "حوض مزروع", "حوض نبات", "مياه مالحه", "مالح", "بحري", "شعاب",
        "مرجان", "نيمو", "مهرج", "سكيمر", "ريف", "reef", "marine",
        "shrimp", "snail", "snails", "algae", "aquatic plant",
    ),
    "birds": (
        "طير", "طائر", "طيور", "عصفور", "عصافير", "بادجي", "بدجي", "كوكتيل",
        "كناري", "روز", "فيشر", "ببغاء", "بغبغان", "قفص", "عظمة حبار",
        "سيبيا", "bird", "birds", "budgie", "cockatiel", "canary", "parrot",
        "lovebird", "finch",
    ),
    "cats": (
        "قط", "قطه", "قطط", "قطتي", "بسه", "بسي", "ليتر بوكس", "رمل قطط",
        "دراي قطط", "cat", "cats", "kitten", "kittens", "litter",
    ),
    "dogs": (
        "كلب", "كلبه", "كلاب", "كلبي", "جرو", "جراء", "دراي كلاب",
        "dog", "dogs", "puppy", "puppies",
    ),
    "turtles": (
        "سلحفاه", "سلحفاة", "سلاحف", "سلحفتي", "ترتل", "تيرتل", "تيرتلز",
        "turtle", "turtles", "tortoise",
    ),
    "other_pets": (
        "ارنب", "ارانب", "ارنبه", "هامستر", "هامسترات", "قوارض", "جربوع",
        "خنزير غينيا", "كابيبارا", "نيوت", "فار", "فئران", "rabbit",
        "rabbits", "hamster", "hamsters", "rodent", "rodents", "guinea pig",
    ),
    "plants": (
        "نبات", "نباتات", "نبات زينه", "نباتات زينه", "نبات منزلي",
        "نباتات منزليه", "زراعه منزليه", "اصيص", "اصص", "تربه", "ري",
        "سماد", "تسميد", "اضاءه النبات", "تعفن الجذور", "افات", "باودر",
        "بوتس", "مونستيرا", "زاميا", "سانسيفيريا", "صبار", "عصاريات",
        "كروتون", "دراسينا", "سرخس", "كالاثيا", "اوركيد",
        "plant", "plants", "houseplant", "houseplants", "indoor plants",
    ),
    "shop": (
        "المحل", "سوق الزينه", "سوق الزينة", "العنوان", "المواعيد", "مواعيد العمل",
        "فتح", "يقفل", "توصيل", "دليفري", "شحن", "استبدال", "استرجاع", "تبني",
        "للتبني", "قطط للبيع", "كلاب للبيع", "سلاحف للبيع", "الجمعه", "السبت",
        "الخميس", "شتاء", "صيف", "عنوانكم", "عنوان المحل", "سياسه", "ضمان",
        "بيع", "شراء", "اشتري", "تبني", "للبيع", "للتبني",
        "delivery", "exchange", "adoption",
    ),
}

_DOMAIN_TERMS: Dict[str, Tuple[str, ...]] = {
    domain: tuple(dict.fromkeys(normalize_arabic(x) for x in terms if normalize_arabic(x)))
    for domain, terms in _RAW_DOMAIN_TERMS.items()
}

_PRIMARY_DOMAINS = {"fish", "aquatic", "birds", "cats", "dogs", "turtles", "other_pets", "plants"}
_ALWAYS_ALLOWED_DOMAINS = {"shared", "shop", "policy"}


def detect_domains(query: Any) -> set:
    """كشف المجالات المحتملة للسؤال مع معالجة التداخل بين النبات المائي والمنزلي."""
    norm = normalize_arabic(query)
    if not norm:
        return set()

    tokens = set(_tokenize(norm, drop_stopwords=False))
    domains = set()

    for domain, terms in _DOMAIN_TERMS.items():
        for term in terms:
            if " " in term:
                if term in norm:
                    domains.add(domain)
                    break
            elif term in tokens or (len(term) >= 4 and term in norm):
                domains.add(domain)
                break

    # كلمة «نبات/نباتات/أوراق» وحدها أو مع سياق منزلي = نباتات زينة داخلية،
    # وليس نباتات مائية إلا عند وجود دليل على الحوض/الطحالب/CO2.
    has_plant_word = any(t in norm for t in ("نبات", "زرع", "اصيص", "اصص", "اوراق"))
    aquatic_cues = any(
        t in norm
        for t in (
            "حوض", "مائي", "مائيه", "طحالب", "طحلب", "co2", "aquasoil",
            "انوبياس", "جافا", "فاليسنيريا", "سمكه", "اسماك", "جمبري",
        )
    )
    if has_plant_word:
        if aquatic_cues:
            domains.add("aquatic")
            domains.add("fish")
            domains.discard("plants")
        else:
            domains.add("plants")
            domains.discard("aquatic")

    # «سماد» في سياق الحوض مائي وليس نباتات منزلية.
    if "سماد" in norm and aquatic_cues:
        domains.add("aquatic")
        domains.discard("plants")

    # «حوض» وحده لا يكفي لتصنيف نباتات منزلية.
    if "plants" in domains and any(t in norm for t in ("حوض", "aquarium")):
        if not any(t in norm for t in ("شقه", "غرفه", "بلكونه", "منزلي", "اصيص", "تربه")):
            domains.discard("plants")

    return domains


# ==========================================
# هياكل البيانات
# ==========================================

@dataclass
class SourceRef:
    title: str
    org: str = ""
    url: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {"title": self.title, "org": self.org, "url": self.url}

    def label(self) -> str:
        if self.org:
            return f"{self.title} — {self.org}"
        return self.title


@dataclass
class KnowledgeChunk:
    chunk_id: str
    doc_id: str
    title: str
    domain: str
    heading: str
    body: str
    order: int
    tags: Tuple[str, ...]
    sources: Tuple[SourceRef, ...]
    tokens: List[str] = field(default_factory=list)
    length: int = 0
    tf: Dict[str, int] = field(default_factory=dict)
    heading_tf: Dict[str, int] = field(default_factory=dict)
    search_text: str = ""


@dataclass
class RetrievalResult:
    text: str = ""
    chunks: List[Dict[str, Any]] = field(default_factory=list)
    sources: List[Dict[str, str]] = field(default_factory=list)
    domains: List[str] = field(default_factory=list)
    found: bool = False
    top_score: float = 0.0
    notice: str = ""

    def source_labels(self) -> List[str]:
        labels: List[str] = []
        for src in self.sources:
            label = src.get("label") or src.get("title") or ""
            if label and label not in labels:
                labels.append(label)
        return labels

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "chunks": self.chunks,
            "sources": self.sources,
            "domains": self.domains,
            "found": self.found,
            "top_score": self.top_score,
            "notice": self.notice,
        }


@dataclass
class KnowledgeIndex:
    chunks: List[KnowledgeChunk]
    doc_meta: Dict[str, Dict[str, Any]]
    avg_len: float
    df: Dict[str, int]

    @property
    def size(self) -> int:
        return len(self.chunks)


# ==========================================
# تحميل البيان والمراجع والتقطيع
# ==========================================

_INDEX_LOCK = threading.RLock()
_INDEX_CACHE: Optional[KnowledgeIndex] = None
_INDEX_CACHE_KEY: Optional[Tuple[float, int]] = None


def _read_manifest(path: Path = MANIFEST_PATH) -> Dict[str, Any]:
    if not path.is_file():
        return {"version": 1, "docs": []}
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {"version": 1, "docs": []}
    except (OSError, ValueError):
        return {"version": 1, "docs": []}


def _manifest_cache_key(path: Path = MANIFEST_PATH) -> Tuple[float, int]:
    try:
        st = path.stat()
        return (st.st_mtime, st.st_size)
    except OSError:
        return (0.0, 0)


def _normalize_review_status(value: Any) -> str:
    return str(value or "").strip().lower()


def _read_text_file(path: Path) -> str:
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return fh.read().strip()
    except UnicodeDecodeError:
        try:
            with open(path, "r", encoding="cp1256") as fh:
                return fh.read().strip()
        except OSError:
            return ""
    except OSError:
        return ""


def _split_long_text(text: str, max_chars: int = MAX_CHUNK_CHARS, overlap: int = CHUNK_OVERLAP_CHARS) -> List[str]:
    """تقسيم نص طويل إلى أجزاء متقاربة مع تداخل بسيط عند حدود الفقرات/الأسطر."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    parts: List[str] = []
    start = 0
    total = len(text)
    while start < total:
        end = min(total, start + max_chars)
        if end < total:
            window = text[start:end]
            cut = max(window.rfind("\n\n"), window.rfind("\n"), window.rfind("."), window.rfind("؛"))
            if cut >= int(max_chars * 0.55):
                end = start + cut + 1
        piece = text[start:end].strip()
        if piece:
            parts.append(piece)
        if end >= total:
            break
        next_start = max(end - overlap, start + 1)
        # لا نبدأ الجزء التالي في منتصف كلمة إن أمكن.
        if next_start < total and next_start > 0 and not text[next_start - 1].isspace():
            space = text.find(" ", next_start)
            if 0 < space < end:
                next_start = space + 1
        start = next_start
    return parts


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def chunk_markdown(text: str, doc_meta: Dict[str, Any]) -> List[KnowledgeChunk]:
    """تقطيع مرجع Markdown حسب العناوين مع الحفاظ على سياق العنوان."""
    doc_id = str(doc_meta.get("id") or "")
    title = str(doc_meta.get("title") or doc_id)
    domain = str(doc_meta.get("domain") or "shared")
    tags = tuple(str(t) for t in (doc_meta.get("tags") or []) if str(t).strip())
    sources = tuple(
        SourceRef(
            title=str(src.get("title") or "").strip(),
            org=str(src.get("org") or "").strip(),
            url=str(src.get("url") or "").strip(),
        )
        for src in (doc_meta.get("sources") or [])
        if isinstance(src, dict) and str(src.get("title") or "").strip()
    )

    sections: List[Tuple[str, str]] = []
    current_heading = title
    current_lines: List[str] = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        m = _HEADING_RE.match(line.strip())
        if m:
            heading_text = m.group(2).strip()
            level = len(m.group(1))
            # العنوان الرئيسي (H1) يمثل عنوان المرجع نفسه.
            if level == 1 and not current_lines and normalize_arabic(heading_text) == normalize_arabic(title):
                continue
            if current_lines:
                body = "\n".join(current_lines).strip()
                if body:
                    sections.append((current_heading, body))
                current_lines = []
            current_heading = heading_text
            continue
        current_lines.append(line)

    if current_lines:
        body = "\n".join(current_lines).strip()
        if body:
            sections.append((current_heading, body))

    if not sections and text.strip():
        sections = [(title, text.strip())]

    chunks: List[KnowledgeChunk] = []
    order = 0
    for heading, body in sections:
        for piece in _split_long_text(body):
            chunk = KnowledgeChunk(
                chunk_id=f"{doc_id}#{order}",
                doc_id=doc_id,
                title=title,
                domain=domain,
                heading=heading,
                body=piece,
                order=order,
                tags=tags,
                sources=sources,
            )
            chunks.append(chunk)
            order += 1
    return chunks


def _build_index() -> KnowledgeIndex:
    manifest = _read_manifest()
    docs = manifest.get("docs") if isinstance(manifest.get("docs"), list) else []
    all_chunks: List[KnowledgeChunk] = []
    doc_meta: Dict[str, Dict[str, Any]] = {}

    for raw_meta in docs:
        if not isinstance(raw_meta, dict):
            continue
        doc_id = str(raw_meta.get("id") or "").strip()
        rel_file = str(raw_meta.get("file") or "").strip()
        if not doc_id or not rel_file:
            continue
        status = _normalize_review_status(raw_meta.get("review_status"))
        if status not in ALLOWED_REVIEW_STATUSES:
            continue

        path = (KNOWLEDGE_DIR / rel_file).resolve()
        # منع الخروج خارج مجلد المعرفة.
        try:
            path.relative_to(KNOWLEDGE_DIR.resolve())
        except ValueError:
            continue
        if not path.is_file():
            continue
        text = _read_text_file(path)
        if not text:
            continue

        meta = dict(raw_meta)
        meta["review_status"] = status
        meta["file"] = rel_file
        meta["path"] = str(path)
        doc_meta[doc_id] = meta
        all_chunks.extend(chunk_markdown(text, meta))

    # تجهيز حقول الفهرسة.
    df: Dict[str, int] = {}
    total_len = 0
    for chunk in all_chunks:
        # العنوان مرة واحدة، والعنوان الفرعي والجسم بوزن أعلى. الوسوم لا تدخل
        # الفهرسة لأنها مشتركة بين كل مقاطع المرجع فتطمس تمايز الأقسام.
        search_text = "\n".join(
            [
                chunk.title,
                chunk.heading,
                chunk.heading,
                chunk.heading,
                chunk.body,
                chunk.body,
            ]
        )
        tokens = _tokenize(search_text, drop_stopwords=True)
        tf: Dict[str, int] = {}
        for tok in tokens:
            tf[tok] = tf.get(tok, 0) + 1
        chunk.search_text = search_text
        chunk.tokens = tokens
        chunk.length = len(tokens)
        chunk.tf = tf
        heading_tf: Dict[str, int] = {}
        for tok in _tokenize(chunk.heading, drop_stopwords=True):
            heading_tf[tok] = heading_tf.get(tok, 0) + 1
        chunk.heading_tf = heading_tf
        total_len += chunk.length
        for tok in tf:
            df[tok] = df.get(tok, 0) + 1

    avg_len = (total_len / len(all_chunks)) if all_chunks else 0.0
    return KnowledgeIndex(
        chunks=all_chunks,
        doc_meta=doc_meta,
        avg_len=avg_len,
        df=df,
    )


def get_index(force_reload: bool = False) -> KnowledgeIndex:
    """إرجاع الفهرس الجاهز (مع إعادة البناء عند تغيّر البيان أو طلب ذلك)."""
    global _INDEX_CACHE, _INDEX_CACHE_KEY
    key = _manifest_cache_key()
    with _INDEX_LOCK:
        if (
            not force_reload
            and _INDEX_CACHE is not None
            and _INDEX_CACHE_KEY == key
        ):
            return _INDEX_CACHE
        _INDEX_CACHE = _build_index()
        _INDEX_CACHE_KEY = key
        return _INDEX_CACHE


def clear_cache() -> None:
    """مسح الفهرس المخزن في الذاكرة (للاستخدام في الاختبارات)."""
    global _INDEX_CACHE, _INDEX_CACHE_KEY
    with _INDEX_LOCK:
        _INDEX_CACHE = None
        _INDEX_CACHE_KEY = None


# ==========================================
# البحث BM25
# ==========================================

# كلمات وعبارات متابعة شائعة في اللهجة المصرية تدل على أن السؤال الحالي
# يعتمد على سياق الرسائل السابقة حتى لو كان طويلاً.
_FOLLOWUP_CUES = frozenset(
    normalize_arabic(term)
    for term in (
        "طيب", "طب", "تمام", "ماشي", "كمان", "وكمان", "برضه", "بردو",
        "وهل", "وكم", "وبكام", "وايه", "وإيه", "وازاي", "وبعدين", "بعدين",
        "ده", "دي", "دا", "دول", "ديه", "كده", "كدا", "تاني",
        "منه", "منها", "منهم", "فيه", "فيها", "فيهم", "عليه", "عليها",
        "ليه", "ليها", "معاه", "معاها", "بتاع", "بتاعه", "بتاعتها",
        "اللي", "الي", "ينفع",
        "اعمل", "أعمل", "انضف", "أنضف", "نضف", "نظف", "نظفه", "اغسل",
        "اغير", "أغير", "غيره", "اظبط", "أظبط", "ظبط",
        "احط", "أحط", "اخلي", "أخلي", "اخليه", "أخليه",
        "اجيبه", "أجيبه", "اجيب", "أجيب", "اشتري", "أشتري",
        "اطعمي", "أطعمي", "اطعميه", "أطعميه", "اسقي", "أسقي",
        "اديله", "أديله", "اده", "أده", "اعالج", "أعالج", "اعزل", "أعزل",
        "انقله", "أنقله", "ازود", "أزود", "اقلل", "أقلل", "زود", "قلل",
    )
    if normalize_arabic(term)
)

_FOLLOWUP_PHRASES = tuple(
    normalize_arabic(phrase)
    for phrase in (
        "اعمل ايه", "أعمل إيه", "أعمل ايه", "اعمل إيه",
        "ايه تاني", "إيه تاني", "ايه تانى", "إيه تانى",
        "اعمل ايه تاني", "أعمل إيه تاني",
    )
)


def _has_followup_cue(norm_base: str) -> bool:
    """هل تحتوي الرسالة على كلمة/عبارة متابعة صريحة تشير لسياق سابق؟"""
    if not norm_base:
        return False
    for phrase in _FOLLOWUP_PHRASES:
        if phrase and phrase in norm_base:
            return True
    for token in norm_base.split():
        for variant in _token_variants(token):
            if variant in _FOLLOWUP_CUES:
                return True
    return False


def _is_followup_query(norm_base: str) -> bool:
    """هل السؤال الحالي متابعة قصيرة أو يحتوي على إشارة ربط بالسياق السابق؟"""
    if not norm_base:
        return False
    tokens = [t for t in norm_base.split() if t not in _STOPWORDS]
    if len(tokens) <= 4 or len(norm_base) <= 30:
        return True
    return _has_followup_cue(norm_base)


def _compose_query(query: Any, history: Optional[Sequence[Dict[str, Any]]] = None) -> str:
    """دمج آخر رسائل المستخدم لفهم الأسئلة المتابعة (حتى الطويلة منها)."""
    base = str(query or "").strip()
    if not base or not history:
        return base
    norm_base = normalize_arabic(base)
    explicit_cue = _has_followup_cue(norm_base)
    if not explicit_cue and not _is_followup_query(norm_base):
        return base
    if not explicit_cue:
        # سؤال قصير مكتمل بذاته ويذكر مجالاً/نوعاً صريحاً: لا نخلطه بسياق
        # قديم قد يكون عن مجال مختلف (مثل سؤال جديد عن الكلب بعد حديث عن السمك).
        base_domains = detect_domains(base) & _PRIMARY_DOMAINS
        if base_domains:
            return base

    prior_user: List[str] = []
    for msg in reversed(list(history)):
        if not isinstance(msg, dict):
            continue
        if str(msg.get("role") or "").lower() not in ("user", "human"):
            continue
        content = str(msg.get("content") or "").strip()
        if not content or content.startswith("[صورة"):
            continue
        if normalize_arabic(content) == norm_base:
            continue
        prior_user.append(content[:500])
        if len(prior_user) >= 3:
            break
    if prior_user:
        return base + "\n" + "\n".join(reversed(prior_user))
    return base


# أسماء الأنواع العامة: يُخفَّض وزنها (وليس حذفه) إذا وُجدت كلمات أخرى في
# السؤال (مثل «قط مش بيتبول» أو «كلب عنده ضربة شمس») حتى تتقدم الأعراض/الموضوع
# المحدد. لا نُخفّض الأنواع الأضيق داخل مجالها (الهامستر/الأرنب/الفأر داخل
# السؤال عن اسم نوع محدد داخل مجال «أرانب وقوارض» يميّز القسم المطلوب.
_GENERIC_ANIMAL_TOKENS = frozenset(
    normalize_arabic(t)
    for t in (
        "قط", "قطة", "قطط", "بسة", "بسي", "cat", "cats", "kitten", "kittens",
        "كلب", "كلبة", "كلاب", "جرو", "جراء", "dog", "dogs", "puppy", "puppies",
        "طير", "طائر", "طيور", "عصفور", "عصافير", "bird", "birds",
        "سمك", "سمكة", "أسماك", "فيش", "fish", "fishes",
        "سلحفاة", "سلاحف", "ترتل", "turtle", "turtles", "tortoise",
        "أرنب", "أرانب", "rabbit", "rabbits",
        "هامستر", "قوارض", "hamster", "hamsters", "rodent", "rodents",
    )
)

_GENERIC_ANIMAL_WEIGHT = 0.2


def _is_generic_animal_token(token: str) -> bool:
    return any(v in _GENERIC_ANIMAL_TOKENS for v in _token_variants(token))


def _token_weight_scale(token: str) -> float:
    """تقليل وزن الأرقام ووحدات القياس القصيرة حتى لا تهيمن على موضوع السؤال."""
    if token.isdigit():
        return 0.5
    if token in ("سم", "مم", "م"):
        return 0.5
    return 1.0


def _query_token_weights(norm_query: str) -> Dict[str, float]:
    """أوزان كلمات السؤال: أصل الكلمة وصورها بوزن كامل، والمرادفات بوزن مخفّض.

    خفض وزن المرادفات والأنواع العامة يمنع هيمنة مفهوم عام (مثل «كلب/كلاب/جرو/dog»)
    على كلمة محددة في السؤال مثل «UVB» أو «ضربة شمس» أو «الهامستر».
    """
    weights: Dict[str, float] = {}
    for token in (norm_query or "").split():
        variants = [
            v for v in _token_variants(token)
            if v not in _STOPWORDS and len(v) > 1
        ]
        if not variants:
            continue
        w = _token_weight_scale(token) / len(variants)
        for v in variants:
            weights[v] = max(weights.get(v, 0.0), w)

    norm_tokens = set((norm_query or "").split())
    for group in _SYNONYM_GROUPS:
        if not any(
            (len(alias) >= 3 and alias in norm_query)
            or (len(alias) == 2 and alias in norm_tokens)
            for alias in group
        ):
            continue
        group_variants: List[str] = []
        for alias in group:
            for t in alias.split():
                group_variants.extend(
                    v for v in _token_variants(t)
                    if v not in _STOPWORDS and len(v) > 1
                )
        group_variants = list(dict.fromkeys(group_variants))
        if not group_variants:
            continue
        w = 0.25 / len(group_variants)
        for v in group_variants:
            if v not in weights:
                weights[v] = w

    has_specific = any(
        not _is_generic_animal_token(t) for t in weights
    )
    if has_specific:
        for t in list(weights):
            if _is_generic_animal_token(t):
                weights[t] *= _GENERIC_ANIMAL_WEIGHT
    return weights


def _expand_weights_with_vocab(
    weights: Dict[str, float], index: KnowledgeIndex
) -> Dict[str, float]:
    """توسيع الكلمات المسبوقة بحرف جر ملتصق (ل/ب/ك/و/ف) إذا كان الأصل موجوداً في المعجم.

    مثال: «لحوض» -> «حوض»، «بحوض» -> «حوض»، «بسعر» -> «سعر»، «كلب» لا تُختصر لأن
    «لب» ليست في معجم قاعدة المعرفة. التحقق من المعجم يمنع الاختزالات الخاطئة.
    """
    expanded = dict(weights)
    df = index.df
    for token, weight in list(weights.items()):
        if len(token) < 4 or token in _STOPWORDS:
            continue
        if token[0] not in ("و", "ف", "ب", "ل", "ك"):
            continue
        stripped = token[1:]
        if len(stripped) >= 2 and stripped in df and stripped not in expanded:
            expanded[stripped] = max(expanded.get(stripped, 0.0), weight * 0.8)
        if stripped.startswith("ال") and len(stripped) > 3:
            second = stripped[2:]
            if len(second) >= 2 and second in df and second not in expanded:
                expanded[second] = max(expanded.get(second, 0.0), weight * 0.8)
    return expanded


def _bm25_scores(index: KnowledgeIndex, query_terms: Any) -> Dict[str, float]:
    if not index.chunks or not query_terms:
        return {}
    if isinstance(query_terms, dict):
        weights: Dict[str, float] = {
            str(k): float(v) for k, v in query_terms.items() if float(v) > 0
        }
    else:
        weights = {str(t): 1.0 for t in dict.fromkeys(query_terms)}
    if not weights:
        return {}
    n_docs = len(index.chunks)
    avg_len = index.avg_len or 1.0
    k1 = 1.5
    b = 0.75

    scores: Dict[str, float] = {}
    for chunk in index.chunks:
        score = 0.0
        for term, weight in weights.items():
            tf = chunk.tf.get(term, 0)
            if not tf:
                continue
            df = index.df.get(term, 0)
            if df <= 0:
                continue
            idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
            denom = tf + k1 * (1.0 - b + b * (chunk.length / avg_len))
            score += weight * idf * (tf * (k1 + 1.0) / denom)
        if score > 0:
            scores[chunk.chunk_id] = score
    return scores


def _allowed_domains(query_domains: set) -> Optional[set]:
    primary = {d for d in query_domains if d in _PRIMARY_DOMAINS}
    # لا نقيّد البحث إذا لم يُكتشف مجال واضح (حتى لا نفقد أسئلة عامة).
    if not primary:
        # وجود كلمات المحل وحدها لا يمنع البحث العام، لكنه يفضّل مراجع المحل.
        return None
    return primary | _ALWAYS_ALLOWED_DOMAINS


# أنواع الحيوانات المذكورة صراحة في عناوين أقسام المراجع المشتركة.
_HEADING_SPECIES_DOMAINS: Dict[str, set] = {
    "سمك": {"fish", "aquatic"}, "سمكه": {"fish", "aquatic"}, "اسماك": {"fish", "aquatic"},
    "fish": {"fish", "aquatic"}, "aquarium": {"fish", "aquatic"},
    "طير": {"birds"}, "طائر": {"birds"}, "طيور": {"birds"},
    "bird": {"birds"}, "birds": {"birds"},
    "قط": {"cats"}, "قطه": {"cats"}, "قطط": {"cats"}, "بسه": {"cats"},
    "cat": {"cats"}, "cats": {"cats"},
    "كلب": {"dogs"}, "كلاب": {"dogs"}, "dog": {"dogs"}, "dogs": {"dogs"},
    "سلحفاه": {"turtles"}, "سلاحف": {"turtles"}, "turtle": {"turtles"}, "turtles": {"turtles"},
    "ارنب": {"other_pets"}, "ارانب": {"other_pets"}, "قوارض": {"other_pets"},
    "هامستر": {"other_pets"}, "rabbit": {"other_pets"}, "rabbits": {"other_pets"},
    "rodent": {"other_pets"}, "rodents": {"other_pets"},
}


# كلمات تدل على سؤال دوائي/جرعة: تُعطى مراجع حدود الأدوية والإسعاف الأولوية.
_MEDICATION_CUES = (
    "دواء", "ادويه", "دوا", "علاج", "جرعه", "جرعات", "مضاد حيوي",
    "مضادات حيويه", "مضاد طفيليات", "مضاد فطريات", "بروتوكول", "وصفه",
    "روشته", "حقن", "حقنه", "اقراص", "كبسولات", "قطره", "قطرات", "مبيد",
    "مطهر", "برمنجنات", "ميثيلين", "باراسيتامول", "بنادول", "بندول",
    "ايبوبروفين", "بروفين", "اسبرين", "سيتال", "فولتارين", "كتافلام",
    "ملح الانجليزي", "زيت الخروع", "مضاد حيوى", "المضاد الحيوي",
)


def _looks_like_medication_query(norm_query: str) -> bool:
    text = str(norm_query or "")
    return any(cue in text for cue in _MEDICATION_CUES)


def _heading_species_domains(heading: Any) -> set:
    """استخراج أنواع الحيوانات التي يخصّها عنوان القسم (فارغة للعناوين العامة)."""
    norm = normalize_arabic(heading)
    if not norm:
        return set()
    found: set = set()
    for raw_token in norm.split():
        for variant in _token_variants(raw_token):
            mapped = _HEADING_SPECIES_DOMAINS.get(variant)
            if mapped:
                found |= mapped
    return found


def retrieve_knowledge(
    query: Any,
    *,
    max_chars: int = 7500,
    max_chunks: int = 6,
    history: Optional[Sequence[Dict[str, Any]]] = None,
    domain_hint: Optional[Iterable[str]] = None,
    max_per_doc: int = 2,
    min_score: float = MIN_RELEVANCE_SCORE,
) -> RetrievalResult:
    """استرجاع المقاطع الأكثر ارتباطاً بالسؤال ضمن ميزانية أحرف محددة."""
    index = get_index()
    if not index.chunks:
        return RetrievalResult(
            text="",
            found=False,
            notice="قاعدة المعرفة غير متاحة حالياً.",
        )

    try:
        max_chars = max(300, int(max_chars))
    except (TypeError, ValueError):
        max_chars = 7500
    try:
        max_chunks = max(1, int(max_chunks))
    except (TypeError, ValueError):
        max_chunks = 6

    composed = _compose_query(query, history)
    norm_query = normalize_arabic(composed)
    query_weights = _expand_weights_with_vocab(
        _query_token_weights(norm_query), index
    )

    query_domains = detect_domains(composed)
    if domain_hint:
        for d in domain_hint:
            ds = str(d or "").strip().lower()
            if ds:
                query_domains.add(ds)
    allowed = _allowed_domains(query_domains)
    primary_domains = set(query_domains) & _PRIMARY_DOMAINS
    medication_query = _looks_like_medication_query(norm_query)

    raw_scores = _bm25_scores(index, query_weights)
    chunk_by_id = {c.chunk_id: c for c in index.chunks}

    scored: List[Tuple[float, KnowledgeChunk]] = []
    for cid, score in raw_scores.items():
        chunk = chunk_by_id[cid]
        if allowed is not None and chunk.domain not in allowed:
            continue
        # في المراجع المشتركة: لا نجلب قسماً مخصصاً لنوع آخر (مثل «القطط» لسؤال عن طيور).
        if chunk.domain == "shared" and primary_domains:
            species = _heading_species_domains(chunk.heading)
            if species and not (species & query_domains):
                continue
        boosted = score
        if chunk.domain in primary_domains:
            boosted *= 1.35
        elif chunk.domain == "shop" and "shop" in query_domains:
            boosted *= 1.25
        # مكافأة تطابق عنوان القسم مع كلمة موضوعية في السؤال (مثل «الفايتر»).
        heading_match = sum(
            w for term, w in query_weights.items() if term in chunk.heading_tf
        )
        if heading_match > 0:
            boosted *= 1.0 + min(0.45, 0.6 * heading_match)
        # أي سؤال دوائي/جرعة يجب أن يستند إلى مرجع حدود الأدوية أولاً.
        if medication_query:
            if chunk.doc_id == "shared_medication_boundaries":
                boosted *= 1.6
            elif chunk.doc_id == "shared_emergency_red_flags":
                boosted *= 1.15
        scored.append((boosted, chunk))

    scored.sort(key=lambda pair: (-pair[0], pair[1].doc_id, pair[1].order))

    if not scored:
        return RetrievalResult(
            text="",
            domains=sorted(query_domains),
            found=False,
            top_score=0.0,
            notice="لم يُعثر على مرجع مناسب في قاعدة المعرفة لهذا السؤال.",
        )

    top_score = scored[0][0]
    if top_score < float(min_score):
        return RetrievalResult(
            text="",
            domains=sorted(query_domains),
            found=False,
            top_score=round(top_score, 4),
            notice="أقرب المراجع أقل من حد الثقة المطلوب؛ لا تُقدَّم معلومة فنية غير موثقة.",
        )

    # اختيار متنوع: حد أقصى لكل مرجع، ثم إضافة مرجع واحد على الأقل من مجال آخر
    # إن وجد ضمن العتبة لخدمة الأسئلة المشتركة (مثل سمية النباتات للقطط).
    selected: List[Tuple[float, KnowledgeChunk]] = []
    per_doc: Dict[str, int] = {}
    seen_domains = set()
    threshold = max(float(min_score), top_score * 0.42)

    def _try_add(pair: Tuple[float, KnowledgeChunk], enforce_diversity: bool = False) -> bool:
        score, chunk = pair
        if score < threshold:
            return False
        if chunk.chunk_id in {c.chunk_id for _, c in selected}:
            return False
        if per_doc.get(chunk.doc_id, 0) >= max_per_doc:
            return False
        if enforce_diversity and chunk.domain in seen_domains:
            return False
        selected.append(pair)
        per_doc[chunk.doc_id] = per_doc.get(chunk.doc_id, 0) + 1
        seen_domains.add(chunk.domain)
        return True

    # أولاً: أفضل المقاطع مع حد كل مرجع.
    for pair in scored:
        if len(selected) >= max_chunks:
            break
        _try_add(pair)

    # ثانياً: تنويع المجالات إن كانت هناك مراجع أخرى قريبة الصلة.
    if len(primary_domains) > 1 or "shared" in {c.domain for _, c in selected}:
        for pair in scored:
            if len(selected) >= max_chunks:
                break
            if pair[1].domain not in seen_domains:
                _try_add(pair, enforce_diversity=True)

    # ثالثاً: أي سؤال دوائي/جرعة يجب أن يتضمن مرجع حدود الأدوية حتى لو جاء
    # سؤاله عن مرض محدد؛ نُدرج أفضل مقطع من المرجع ونستبدل أدنى المقاطع وزناً
    # عند امتلاء العدد الأقصى.
    if medication_query and not any(
        c.doc_id == "shared_medication_boundaries" for _, c in selected
    ):
        med_candidates = [
            pair
            for pair in scored
            if pair[1].doc_id == "shared_medication_boundaries"
            and (allowed is None or pair[1].domain in allowed)
        ]
        if med_candidates:
            if len(selected) >= max_chunks:
                selected.sort(key=lambda pair: (-pair[0], pair[1].doc_id, pair[1].order))
                selected = selected[:-1]
            selected.append(med_candidates[0])

    selected.sort(key=lambda pair: (-pair[0], pair[1].doc_id, pair[1].order))

    # بناء النص مع ميزانية الأحرف.
    selected_chunks: List[Dict[str, Any]] = []
    blocks: List[str] = []
    used_chars = 0
    omitted = False
    notice_text = "\n[تنبيه: لم تُدرج كل المقاطع المطابقة بسبب حد حجم النص.]"

    for score, chunk in selected:
        label = chunk.title if not chunk.heading or normalize_arabic(chunk.heading) == normalize_arabic(chunk.title) else f"{chunk.title} — {chunk.heading}"
        prefix = f"[مرجع: {label}]\n"
        block = prefix + chunk.body
        separator = 2 if blocks else 0
        available = max_chars - used_chars - separator
        if available <= 0:
            omitted = True
            break
        if len(block) > available:
            marker = "\n[مقتطع من المرجع]"
            if available > 260:
                cut = block.rfind("\n", 0, max(0, available - len(marker)))
                if cut < int(available * 0.55):
                    cut = max(0, available - len(marker))
                excerpt = block[:cut].rstrip() + marker
                blocks.append(excerpt)
                used_chars += len(excerpt) + separator
                selected_chunks.append(_chunk_to_dict(chunk, score, excerpt))
            omitted = True
            break
        blocks.append(block)
        used_chars += len(block) + separator
        selected_chunks.append(_chunk_to_dict(chunk, score, block))

    if not blocks:
        return RetrievalResult(
            text="",
            domains=sorted(query_domains),
            found=False,
            top_score=round(top_score, 4),
            notice="تعذر إدراج مرجع ضمن حد الأحرف المتاح.",
        )

    text = "\n\n".join(blocks)
    if omitted:
        text += notice_text

    # تجميع بطاقات المصادر الفريدة من المقاطع المختارة.
    sources: List[Dict[str, str]] = []
    seen_source_keys = set()
    for _, chunk in selected:
        for src in chunk.sources:
            key = (src.title, src.org, src.url)
            if key in seen_source_keys:
                continue
            seen_source_keys.add(key)
            item = src.to_dict()
            item["label"] = src.label()
            item["doc_title"] = chunk.title
            sources.append(item)

    return RetrievalResult(
        text=text,
        chunks=selected_chunks,
        sources=sources,
        domains=sorted(query_domains),
        found=True,
        top_score=round(top_score, 4),
        notice="",
    )


def _chunk_to_dict(chunk: KnowledgeChunk, score: float, included_text: str) -> Dict[str, Any]:
    return {
        "chunk_id": chunk.chunk_id,
        "doc_id": chunk.doc_id,
        "title": chunk.title,
        "domain": chunk.domain,
        "heading": chunk.heading,
        "score": round(float(score), 4),
        "text": included_text,
    }


def retrieval_as_prompt(text: str, sources: Sequence[Dict[str, Any]]) -> str:
    """إضافة ترويسة توثق أسماء المراجع في نص المعرفة الممرّر للنموذج."""
    body = str(text or "").strip()
    if not body:
        return (
            "لا يوجد مرجع موثوق مطابق لهذا السؤال في قاعدة المعرفة. "
            "لا تخترع معلومات فنية أو طبية أو تجارية؛ وضّح حدود المعرفة واسأل عن التفاصيل أو أحل للاختصاصي."
        )
    labels = []
    for src in sources or []:
        label = str(src.get("label") or "").strip()
        if label and label not in labels:
            labels.append(label)
    header = "المقاطع المسترجعة من قاعدة المعرفة المعتمدة (استخدمها كمصدر أساسي):"
    if labels:
        header += "\nالمصادر: " + " | ".join(labels[:6])
    return f"{header}\n\n{body}"


def build_knowledge_prompt(
    query: Any,
    *,
    max_chars: int = 7500,
    max_chunks: int = 6,
    history: Optional[Sequence[Dict[str, Any]]] = None,
    domain_hint: Optional[Iterable[str]] = None,
) -> Tuple[str, RetrievalResult]:
    """دالة مساعدة تُرجع (نص المعرفة الجاهز للبرومبت، نتيجة الاسترجاع)."""
    result = retrieve_knowledge(
        query,
        max_chars=max_chars,
        max_chunks=max_chunks,
        history=history,
        domain_hint=domain_hint,
    )
    return retrieval_as_prompt(result.text, result.sources), result


def get_shop_profile_text() -> str:
    """إرجاع نص بطاقة المحل المعتمدة من قاعدة المعرفة."""
    index = get_index()
    meta = index.doc_meta.get("shop_profile")
    if not meta:
        return ""
    return _read_text_file(Path(meta["path"]))


def get_knowledge_stats() -> Dict[str, Any]:
    """إحصائيات سريعة عن قاعدة المعرفة (للفحص الذاتي والاختبارات)."""
    index = get_index()
    domains: Dict[str, int] = {}
    for chunk in index.chunks:
        domains[chunk.domain] = domains.get(chunk.domain, 0) + 1
    return {
        "docs": len(index.doc_meta),
        "chunks": len(index.chunks),
        "domains": domains,
        "manifest": str(MANIFEST_PATH),
    }


__all__ = [
    "ALLOWED_REVIEW_STATUSES",
    "KnowledgeChunk",
    "RetrievalResult",
    "build_knowledge_prompt",
    "chunk_markdown",
    "clear_cache",
    "detect_domains",
    "get_index",
    "get_knowledge_stats",
    "get_shop_profile_text",
    "normalize_arabic",
    "retrieval_as_prompt",
    "retrieve_knowledge",
]
