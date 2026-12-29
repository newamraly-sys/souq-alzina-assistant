"""منطق مشترك بين تطبيق Streamlit (app.py) وبوت واتساب (bot/api/index.py و whatsapp_bot.py).

يحتوي هذا الملف على:
- تجهيز التواريخ والأرقام العربية.
- تطبيع النص العربي والبحث بالكلمات المفتاحية.
- تحميل المراجع العلمية (TXT / PDF).
- اختيار المراجع المرتبطة بسؤال العميل.
- تصنيف استفسارات العملاء.
- قراءة مخزون Google Sheets (CSV) وتنسيقه كنص.

الاعتماديات هنا من مكتبة بايثون القياسية فقط (pypdf يُستورد عند الحاجة فقط)
حتى يمكن استخدامه في Streamlit وVercel Serverless وRender معاً.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import logging
import os
import re
import unicodedata
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from pathlib import Path
from urllib.request import Request, urlopen

# ==========================================
# ثوابت عامة
# ==========================================

ARABIC_DIGITS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)

DEFAULT_SHOP_WHATSAPP = "201063512728"

MODULE_DIR = Path(__file__).resolve().parent
REPO_ROOT = MODULE_DIR.parent

try:
    from zoneinfo import ZoneInfo

    EGYPT_TZ = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover - fallback عند غياب tzdata
    EGYPT_TZ = timezone(timedelta(hours=2))


def get_egypt_today():
    """إرجاع تاريخ اليوم وفق التوقيت المحلي لمصر."""
    return datetime.now(EGYPT_TZ).date()


def safe_error_summary(exc, limit=180):
    """ملخص آمن لخطأ النموذج للسجلات: النوع والحالة والرسالة بعد حجب أي مفاتيح."""
    if exc is None:
        return "UnknownError"
    name = type(exc).__name__
    status = getattr(exc, "status_code", None)
    if not status:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    message = " ".join(str(exc or "").split())
    message = re.sub(
        r"(?i)(bearer\s+|api[_-]?key\s*[=:]\s*|authorization\s*[=:]\s*|token\s*[=:]\s*)"
        r"[A-Za-z0-9_\-\.]{6,}",
        r"\1[redacted]",
        message,
    )
    try:
        limit = max(40, int(limit))
    except (TypeError, ValueError):
        limit = 180
    if len(message) > limit:
        message = message[: limit - 1].rstrip() + "…"
    parts = [name]
    if status:
        parts.append(f"HTTP {status}")
    summary = " ".join(parts)
    if message:
        summary += f": {message}"
    return summary


# ==========================================
# التحقق من توقيع واتساب وتطبيع الأرقام
# ==========================================

def verify_meta_signature(raw_body, signature_header, app_secret):
    """التحقق من توقيع Meta Cloud API (X-Hub-Signature-256)."""
    if not app_secret or not signature_header:
        return False

    header = str(signature_header).strip()
    if not header.startswith("sha256="):
        return False

    expected = "sha256=" + hmac.new(
        str(app_secret).encode("utf-8"),
        raw_body or b"",
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, header)


def normalize_msisdn(value):
    """تطبيع رقم الهاتف إلى صيغة دولية بدون + (مثال: 010... -> 2010...)."""
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = "20" + digits[1:]
    return digits


# ==========================================
# الأرقام والتواريخ
# ==========================================

def parse_price(raw_val):
    """تحويل السعر إلى رقم عشري، مع إرجاع 0.0 للقيم غير الصالحة."""
    if raw_val is None or isinstance(raw_val, bool):
        return 0.0

    if isinstance(raw_val, (int, float, Decimal)):
        try:
            value = Decimal(str(raw_val))
            if not value.is_finite() or value < 0:
                return 0.0
            return float(value)
        except (InvalidOperation, ValueError, TypeError):
            return 0.0

    text = str(raw_val).strip()
    if not text:
        return 0.0

    text = text.translate(ARABIC_DIGITS)
    text = text.replace("٫", ".")
    text = text.replace("٬", ",")

    text = re.sub(r"^(السعر|price)\s*[:：]?\s*", "", text, flags=re.IGNORECASE)

    currencies = (
        "جنيه مصري",
        "ريال سعودي",
        "جنيه",
        "ج.م",
        "جم",
        "EGP",
        "L.E",
        "LE",
        "ريال",
        "ر.س",
    )
    for currency in currencies:
        text = re.sub(re.escape(currency), "", text, flags=re.IGNORECASE)

    text = re.sub(r"\s+", "", text)

    if not re.fullmatch(r"\+?\d[\d.,]*", text):
        return 0.0

    text = text.lstrip("+")

    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        parts = text.split(",")
        if len(parts) == 2:
            if len(parts[1]) == 3:
                text = "".join(parts)
            elif len(parts[1]) in (1, 2):
                text = parts[0] + "." + parts[1]
            else:
                return 0.0
        else:
            if parts[0].isdigit() and all(
                part.isdigit() and len(part) == 3 for part in parts[1:]
            ):
                text = "".join(parts)
            else:
                return 0.0
    elif text.count(".") > 1:
        parts = text.split(".")
        if parts[0].isdigit() and all(
            part.isdigit() and len(part) == 3 for part in parts[1:]
        ):
            text = "".join(parts)
        else:
            return 0.0

    try:
        value = Decimal(text)
        if not value.is_finite() or value < 0:
            return 0.0
        return float(value)
    except (InvalidOperation, ValueError, OverflowError):
        return 0.0


def parse_int(raw_val):
    """تحويل قيمة إلى عدد صحيح غير سالب، مع إرجاع 0 للقيم غير الصالحة."""
    if raw_val is None or isinstance(raw_val, bool):
        return 0

    if isinstance(raw_val, (int, float, Decimal)):
        try:
            value = Decimal(str(raw_val))
            if not value.is_finite() or value < 0:
                return 0
            if value != value.to_integral_value():
                return 0
            return int(value)
        except (InvalidOperation, ValueError, TypeError):
            return 0

    text = str(raw_val).strip()
    if not text:
        return 0

    text = (
        text.translate(ARABIC_DIGITS)
        .replace("٬", ",")
        .replace("\u066b", ".")
        .strip()
    )

    text = re.sub(
        r"^(عدد|العدد|كمية|qty|quantity)\s*[:：]?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )

    pattern = r"\+?(\d{1,3}(?:,\d{3})+|\d+)(?:\.0+)?(?:\s*[^\d]*)?"
    match = re.fullmatch(pattern, text)
    if not match:
        return 0

    try:
        return int(match.group(1).replace(",", ""))
    except (ValueError, OverflowError):
        return 0


def format_price(num):
    """تنسيق السعر: أعداد صحيحة دون كسور، وعشرية بمنزلتين."""
    if num is None or isinstance(num, bool):
        return "غير محدد"

    try:
        value = Decimal(str(num).strip())
        if not value.is_finite():
            return "غير محدد"

        rounded = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if rounded == rounded.to_integral_value():
            return str(int(rounded))
        return format(rounded, ".2f")
    except (InvalidOperation, ValueError, TypeError):
        return "غير محدد"


def parse_expiry_date(raw_val):
    """تحويل تاريخ انتهاء الصلاحية إلى date.

    - قيمة فارغة: None
    - تاريخ صحيح: date
    - تاريخ غير صحيح: ValueError
    """
    if raw_val is None:
        return None

    if isinstance(raw_val, datetime):
        return raw_val.date()

    if isinstance(raw_val, date):
        return raw_val

    cleaned = str(raw_val).strip()
    if not cleaned:
        return None

    cleaned = (
        cleaned.translate(ARABIC_DIGITS)
        .replace("\ufeff", "")
        .replace("\u200f", "")
        .strip()
    )

    try:
        return datetime.fromisoformat(cleaned.replace("Z", "+00:00")).date()
    except ValueError:
        pass

    formats = (
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d/%m/%Y %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
    )
    for fmt in formats:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue

    raise ValueError(f"Invalid expiry date: {cleaned!r}")


# ==========================================
# تطبيع النص العربي ومطابقة الكلمات
# ==========================================

def normalize_arabic(text):
    """توحيد النص العربي للبحث والمطابقة."""
    if text is None:
        return ""

    t = unicodedata.normalize("NFKC", str(text)).casefold()
    t = t.translate(ARABIC_DIGITS)
    t = t.replace("ـ", "")
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")
    t = re.sub(r"[أإآٱ]", "ا", t)
    t = t.replace("ة", "ه").replace("ى", "ي")
    t = re.sub(r"[\W_]+", " ", t)
    return " ".join(t.split())


_TOKEN_EXCEPTIONS = {"كالسيوم", "بالون", "بالوعة"}


def token_forms(token):
    """إنشاء صور للكلمة العربية (بدون أل التعريف وحروف العطف والجر)."""
    token = normalize_arabic(token)
    if not token:
        return set()

    forms = {token}
    pending = [token]

    while pending:
        current = pending.pop()
        if current in _TOKEN_EXCEPTIONS:
            continue

        if current.startswith(("و", "ف")) and len(current) > 3:
            rest = current[1:]
            if rest.startswith(("ال", "بال", "كال", "لل")) and rest not in forms:
                forms.add(rest)
                pending.append(rest)

        if current.startswith(("بال", "كال")) and len(current) > 4:
            shortened = current[3:]
            if shortened not in forms:
                forms.add(shortened)
                pending.append(shortened)

        if current.startswith("لل") and len(current) > 3:
            shortened = current[2:]
            if shortened not in forms:
                forms.add(shortened)
                pending.append(shortened)

        if current.startswith("ال") and len(current) > 3:
            shortened = current[2:]
            if shortened not in forms:
                forms.add(shortened)
                pending.append(shortened)

    return forms


def _matches_precomputed(q_norm, q_forms, keyword):
    """مطابقة كلمة/عبارة مفتاحية مع سؤال بعد تطبيع النص مسبقاً."""
    kw_norm = normalize_arabic(keyword)
    if not kw_norm:
        return False

    keyword_tokens = kw_norm.split()
    keyword_forms = [token_forms(token) for token in keyword_tokens]
    size = len(keyword_forms)

    if size <= len(q_forms):
        for start in range(len(q_forms) - size + 1):
            if all(
                q_forms[start + i] & keyword_forms[i] for i in range(size)
            ):
                return True

    if len(kw_norm) >= 3 and kw_norm in q_norm:
        return True

    return False


def matches_keyword(query, keyword):
    """التحقق من وجود كلمة مفتاحية داخل نص السؤال."""
    q_norm = normalize_arabic(query)
    if not q_norm:
        return False
    q_forms = [token_forms(token) for token in q_norm.split()]
    return _matches_precomputed(q_norm, q_forms, keyword)


# ==========================================
# تصنيف الاستفسارات
# ==========================================

QUESTION_CATEGORIES = [
    (
        "الأسعار والعروض",
        [
            "سعر", "أسعار", "بكام", "بكم",
            "عرض", "عروض", "متوفر", "متوفرة",
            "توصيل", "شراء", "موجود", "ثمن",
        ],
    ),
    (
        "أمراض وعلاج",
        [
            "مرض", "أمراض", "علاج", "نقط",
            "تعفن", "فطريات", "استسقاء",
            "مثانة", "مات", "نفوق",
            "خمول", "تعبان", "تشخيص",
            "قرح", "جرح", "انتفاخ",
            "لا تاكل", "لا يأكل",
            "مش بتاكل", "مش بياكل",
            "فقدان الشهية",
        ],
    ),
    (
        "توافق الأسماك",
        [
            "توافق", "ينفع مع",
            "يعيش مع", "مع بعض",
            "في نفس الحوض",
            "يأكل", "يضرب", "شراسة",
            "يتعايش", "احط مع",
        ],
    ),
    (
        "تأسيس وفلترة ومياه",
        [
            "فلتر", "ميديا", "نيتروجين",
            "أمونيا", "كلور", "تغيير",
            "تغيير مياه", "مياه عكرة",
            "ماء عكر", "سخان", "حوض جديد",
            "تأسيس", "كهرباء", "انقطاع",
            "نيتريت", "نترات", "دورة المياه",
        ],
    ),
    (
        "نباتات وطحالب",
        [
            "نبات", "مزروع", "طحالب",
            "طحلب", "إضاءة", "سماد",
            "تربة", "أخضر", "خضراء",
            "مياه خضراء",
        ],
    ),
    (
        "تغذية وتفريخ",
        [
            "أكل", "طعام", "تغذية",
            "تفريخ", "تزاوج", "بيض",
            "ولادة", "حامل", "زريعة",
            "بتاكل", "بياكل",
        ],
    ),
    (
        "جمبري وقواقع",
        [
            "جمبري", "روبيان",
            "شريمب", "قواقع", "حلزون",
        ],
    ),
    (
        "مياه مالحة",
        [
            "مالح", "بحري", "شعاب",
            "مرجان", "نيمو",
            "ملوحة", "سكيمر",
        ],
    ),
    (
        "قطط وطيور وسلاحف",
        [
            "قط", "قطة", "كلب",
            "طائر", "طيور",
            "بادجي", "كوكتيل",
            "كناري", "سلحفاة",
            "سلاحف", "تطعيم",
        ],
    ),
]


def classify_question(q_text):
    """تصنيف استفسار العميل إلى قسم واحد."""
    q_norm = normalize_arabic(q_text)
    if not q_norm:
        return "استفسار عام"

    q_forms = [token_forms(token) for token in q_norm.split()]

    for category, keywords in QUESTION_CATEGORIES:
        if any(_matches_precomputed(q_norm, q_forms, kw) for kw in keywords):
            return category

    return "استفسار عام"


# ==========================================
# تحميل المراجع العلمية
# ==========================================

def load_reference_docs(search_dirs=None):
    """تحميل مراجع المعرفة (TXT / PDF) وإرجاع قاموس {اسم الملف: النص}.

    يبحث افتراضياً في مجلد الحزمة، وجذر المشروع، ومجلد العمل الحالي،
    بالإضافة إلى مجلد references داخل كل منها.
    """
    docs = {}
    ignored_files = {"requirements.txt", "readme.md"}
    seen_paths = set()
    seen_names = set()

    if search_dirs is None:
        base_dirs = []
        for directory in (str(MODULE_DIR), str(REPO_ROOT), os.getcwd()):
            real = os.path.realpath(directory)
            if real not in base_dirs:
                base_dirs.append(real)

        candidate_dirs = []
        for directory in base_dirs:
            candidate_dirs.append(directory)
            candidate_dirs.append(os.path.join(directory, "references"))
            candidate_dirs.append(os.path.join(directory, "knowledge"))
    else:
        candidate_dirs = [os.path.abspath(d) for d in search_dirs]

    for folder in candidate_dirs:
        if not os.path.isdir(folder):
            continue

        try:
            filenames = sorted(os.listdir(folder), key=str.lower)
        except OSError:
            continue

        for fname in filenames:
            lower = fname.lower()
            if lower in ignored_files or fname.startswith("."):
                continue

            extension = os.path.splitext(fname)[1].lower()
            if extension not in (".txt", ".pdf"):
                continue

            fpath = os.path.join(folder, fname)
            if not os.path.isfile(fpath):
                continue

            real_path = os.path.realpath(fpath)
            if real_path in seen_paths or fname in seen_names:
                continue
            seen_paths.add(real_path)

            try:
                if extension == ".txt":
                    try:
                        with open(fpath, "r", encoding="utf-8-sig") as file:
                            text = file.read().strip()
                    except UnicodeDecodeError:
                        with open(fpath, "r", encoding="cp1256") as file:
                            text = file.read().strip()
                    if not text:
                        continue
                    content = f"=== مرجع: {fname} ===\n{text}"
                else:
                    from pypdf import PdfReader

                    reader = PdfReader(fpath)
                    if getattr(reader, "is_encrypted", False):
                        continue
                    pages_text = []
                    for page in reader.pages:
                        page_text = page.extract_text() or ""
                        if page_text.strip():
                            pages_text.append(page_text)
                    text = "\n".join(pages_text).strip()
                    if not text:
                        continue
                    content = f"=== مرجع PDF: {fname} ===\n{text}"
            except Exception:
                continue

            docs[fname] = content
            seen_names.add(fname)

    return docs


# ==========================================
# اختيار المراجع المرتبطة بالسؤال
# ==========================================

KNOWLEDGE_ROUTES = [
    (
        [
            "قط", "قطة", "قطط", "كلب",
            "طائر", "طيور", "بادجي",
            "كوكتيل", "كناري", "روز",
            "سلحفاة", "سلحفاتي", "سلاحف",
            "تطعيم", "ديدان", "سام", "أطعمة",
        ],
        ["pet", "cat", "bird", "03_", "06_"],
    ),
    (
        [
            "مرض", "أمراض", "علاج", "نقط",
            "بيضاء", "تعفن", "زعانف",
            "فطريات", "استسقاء", "مثانة",
            "تأقلم", "مات", "خمول", "تشخيص",
        ],
        ["disease", "05_", "02_"],
    ),
    (
        [
            "فلتر", "فلاتر", "ميديا",
            "سيراميك", "فحم", "دورة",
            "نيتروجين", "أمونيا", "نيتريت",
            "نيترات", "كلور", "حموضة", "ph",
            "عسر", "تغيير", "كيمياء",
        ],
        ["water", "filtration", "07_", "02_"],
    ),
    (
        [
            "نبات", "نباتات", "مزروع",
            "طحالب", "طحلب", "إضاءة",
            "انارة", "تربة", "سماد",
            "تسميد", "co2", "أنوبياس",
            "جافا", "عكر", "أخضر",
        ],
        ["planted", "algae", "08_"],
    ),
    (
        [
            "أكل", "طعام", "تغذية",
            "إطعام", "صيام", "أرتيميا",
            "تفريخ", "تزاوج", "بيض",
            "ولادة", "حامل", "زريعة",
            "صغار", "ذكر", "أنثى",
        ],
        ["nutrition", "breeding", "09_"],
    ),
    (
        [
            "حساب", "سعة", "لتر",
            "سخان", "واط", "حجر",
            "ملح", "كهرباء", "انقطاع",
            "صيف", "حر", "تبريد",
            "مروحة", "شتاء", "ثلج",
        ],
        ["equipment", "emergencies", "10_"],
    ),
    (
        [
            "جمبري", "روبيان", "شريمب",
            "شرمب", "قواقع", "قوقعة",
            "حلزون", "نيرايت", "أمانو",
            "تشيري", "انسلاخ", "نحاس",
            "لافقاريات",
        ],
        ["shrimp", "snails", "11_"],
    ),
    (
        [
            "مالح", "مالحة", "بحري",
            "بحرية", "شعاب", "مرجان",
            "مرجانية", "نيمو", "مهرج",
            "تانج", "ملوحة", "سكيمر",
            "سامب", "ريف", "reef", "ro",
        ],
        ["marine", "reef", "12_"],
    ),
    (
        [
            "سمك", "أسماك", "حوض",
            "أحواض", "جولدن", "جوبي",
            "فايتر", "بيتا", "مولي",
            "بلاتي", "أنجل", "أوسكار",
            "بليكو", "نيون", "تايجر",
            "سيكليد", "توافق",
        ],
        ["fish", "compat", "02_", "04_"],
    ),
]


def select_knowledge(docs_dict, user_query, max_chars=9000):
    """اختيار المراجع المرتبطة بسؤال العميل ضمن حد أقصى للأحرف."""
    if not isinstance(docs_dict, dict) or not docs_dict:
        return ""

    try:
        max_chars = int(max_chars)
    except (ValueError, TypeError):
        max_chars = 9000
    if max_chars <= 0:
        return ""

    q_norm = normalize_arabic(user_query)
    q_forms = [token_forms(token) for token in q_norm.split()]

    relevant_keys = []
    used_keys = set()

    for keywords, file_tags in KNOWLEDGE_ROUTES:
        matched = any(
            _matches_precomputed(q_norm, q_forms, keyword)
            for keyword in keywords
        )
        if not matched:
            continue

        for key in docs_dict:
            key_lower = str(key).lower()
            if key in used_keys:
                continue
            if any(tag.lower() in key_lower for tag in file_tags):
                relevant_keys.append(key)
                used_keys.add(key)

    shop_keys = [
        key
        for key in docs_dict
        if ("shop" in str(key).lower() or "01_" in str(key).lower())
        and key not in used_keys
    ]

    selected_keys = relevant_keys + shop_keys
    if not selected_keys:
        return (
            "لم يتم العثور على مرجع مناسب في قاعدة المعرفة. "
            "لا تخترع معلومات فنية أو تشخيصات غير موثقة."
        )

    selected = []
    used_chars = 0
    omitted = False
    notice = (
        "\n\n[تنبيه: لم يتم تضمين جميع المراجع المطابقة "
        "بسبب الحد المسموح لحجم النص.]"
    )
    content_limit = max_chars - len(notice)

    for key in selected_keys:
        content = str(docs_dict.get(key) or "").strip()
        if not content:
            continue

        block = f"[اسم المرجع: {key}]\n{content}"
        separator_length = 2 if selected else 0
        available = content_limit - used_chars - separator_length

        if available <= 0:
            omitted = True
            break

        if len(block) <= available:
            selected.append(block)
            used_chars += len(block) + separator_length
        else:
            if not selected and available > 300:
                marker = "\n[مقتطف جزئي من المرجع]"
                excerpt_limit = available - len(marker)
                excerpt = block[:excerpt_limit]
                boundaries = [
                    excerpt.rfind("\n\n"),
                    excerpt.rfind("\n"),
                    excerpt.rfind("؟"),
                    excerpt.rfind("۔"),
                    excerpt.rfind("."),
                    excerpt.rfind("!"),
                    excerpt.rfind("؛"),
                ]
                boundary = max(boundaries)
                if boundary >= excerpt_limit * 0.60:
                    excerpt = excerpt[:boundary + 1]
                selected.append(excerpt.rstrip() + marker)
                omitted = True
                break
            omitted = True
            continue

    if not selected:
        return (
            "تعذر إدراج مرجع مناسب ضمن الحد المحدد. "
            "لا تقدم معلومة فنية غير موثقة."
        )

    combined = "\n\n".join(selected)
    if omitted:
        combined += notice
    return combined


# ==========================================
# المخزون (Google Sheets CSV)
# ==========================================

_AVAILABLE_TERMS = tuple(
    normalize_arabic(term)
    for term in (
        "متوفر",
        "متاحة",
        "متاح",
        "موجود",
        "متواجدة",
    )
)

_UNAVAILABLE_TERMS = tuple(
    normalize_arabic(term)
    for term in (
        "غير متوفر",
        "غير متاح",
        "غير موجود",
        "نفد",
        "نفذ المخزون",
        "منتهي",
        "لا يوجد",
        "لا تتوفر",
    )
)


def _norm_header_key(key):
    return re.sub(r"[أإآٱ]", "ا", (key or "").strip())


# === تصنيف الأصناف من جدول المخزون ===

# مصطلحات تصنف الأصناف كأطعمة (وليست أسماك حية)
FOOD_CATEGORY_TERMS = ("طعام", "غذاء", "علف", "اكل", "أكل")


def is_food_category(category):
    """هل هذا القسم هو قسم الأطعمة (طعام/غذاء/علف/أكل) وليس أسماك حية؟"""
    c = normalize_arabic(str(category or "")).strip()
    return any(t in c for t in FOOD_CATEGORY_TERMS)


def is_live_fish_category(category):
    """هل هذا القسم يعني أسماك زينة حية (مثل: أسماك زينة، أسماك وكائنات حية)؟"""
    c = normalize_arabic(str(category or "")).strip()
    if not c or is_food_category(category):
        return False
    # مستلزمات ومعدات الأسماك تحتوي على كلمة «أسماك» لكنها ليست أسماكاً حية.
    non_live_terms = (
        "لوازم", "معدات", "ادوات", "مستلزمات", "اكسسوارات",
        "نظافه", "عنايه", "علاج", "رمل", "نبات",
    )
    if any(term in c for term in non_live_terms):
        return False
    return "اسماك" in c or "كائنات حيه" in c


def is_live_fish_item(item):
    """هل هذا السجل هو صنف أسماك زينة حية متوفر في المخزون؟"""
    if not isinstance(item, dict):
        return False
    if not item.get("available"):
        return False
    return is_live_fish_category(item.get("category", ""))


def collect_live_fish(items):
    """استخراج الأسماك الحية المتوفرة من قائمة المخزون."""
    return [it for it in (items or []) if is_live_fish_item(it)]


def _catalog_scope_module():
    """استيراد وحدة فهم نطاق الكتالوج محلياً لتفادي الاستيراد الدائري."""
    import catalog_scope
    return catalog_scope


def resolve_catalog_scope(query, history=None):
    """فهم نطاق طلب العميل (نوع المنتج + نوع الحيوان + نوع الطلب)."""
    try:
        return _catalog_scope_module().resolve_catalog_query(
            query, history=history
        )
    except Exception:
        return None


def describe_catalog_scope(scope):
    """وصف عربي مختصر لنطاق الطلب."""
    if scope is None:
        return "غير محدد"
    try:
        return _catalog_scope_module().describe_scope_ar(scope)
    except Exception:
        return "غير محدد"


def select_items_for_scope(items, scope, query=""):
    """اختيار الأصناف الداخلة في النطاق المحدد فقط."""
    if scope is None or not getattr(scope, "facets", None):
        return []
    try:
        return _catalog_scope_module().select_items_for_scope(
            items, scope, query
        )
    except Exception:
        return []


def is_food_item(item):
    """هل السجل صنف طعام حسب تصنيف نوع المنتج (وليس تشابه الكلمة فقط)؟"""
    if not isinstance(item, dict):
        return False
    try:
        profile = _catalog_scope_module().get_item_profile(item)
        return bool(profile.is_food)
    except Exception:
        if is_food_category(item.get("category", "")):
            return True
        text = " ".join(
            str(item.get(key) or "")
            for key in ("product", "aliases", "notes")
        )
        return bool(_food_text_terms(text))


def collect_food_items(items):
    """استخراج أصناف الطعام المتوفرة من قائمة المخزون."""
    return [
        it
        for it in (items or [])
        if isinstance(it, dict)
        and it.get("available")
        and is_food_item(it)
    ]


def prioritize_live_fish(items):
    """إعادة ترتيب الأصناف بحيث تظهر أسماك الزينة الحية أولاً داخل نص البرومبت.

    مهم جداً لأن نص القائمة يُقص عند حد أقصى للأحرف، فلو كانت الأسماك
    في أسفل الشيت قد تُقص ولا يراها النموذج فيظن أن المحل لا يبيع أسماكاً.
    """
    live, others = [], []
    for it in items or []:
        if isinstance(it, dict) and is_live_fish_category(it.get("category", "")):
            live.append(it)
        else:
            others.append(it)
    return live + others


# ==========================================
# حارس الأسماك الحية (كشف النية + الرد الحاسم)
# ==========================================

# أسماء أنواع أسماك الزينة الشائعة (تُطبع بعد normalize_arabic)
LIVE_FISH_SPECIES_TERMS = tuple(
    normalize_arabic(term)
    for term in (
        # عربية
        "جوبي", "فايتر", "بيتا", "مولي", "بلاتي", "انجل", "انجل فيش",
        "تترا", "نيون", "كاردينال", "كوريدوراس", "جولدن", "ديسكس",
        "اوسكار", "جورامي", "جرامي", "سوردتيل", "راميريزي", "بارب",
        "دانويو", "راسبورا", "بليكو", "بليكوستوموس", "لوتش", "كلون",
        "فيش", "جولد فيش", "كوي", "اروانا", "سيكلد", "سكلد",
        "فرونتوسا", "باكو", "بافر", "شيكلاد",
        # إنجليزية
        "guppy", "betta", "fighter", "molly", "platy", "angel",
        "tetra", "neon", "cardinal", "corydoras", "cory", "discus",
        "oscar", "goldfish", "gourami", "swordtail", "danio", "barb",
        "rasbora", "loach", "pleco", "koi", "arowana", "killifish",
    )
    if normalize_arabic(term)
)

# ألفاظ تدل على أن السؤال عن رعاية/مرض/توافق/تغذية/معدات وليس عن توفر أسماك حية للبيع.
LIVE_FISH_NON_SALE_TERMS = tuple(
    normalize_arabic(term)
    for term in (
        # أمراض ورعاية وعلاج
        "مرض", "امراض", "مريض", "مريضه", "علاج", "نقط", "بيضاء",
        "تعفن", "فطريات", "فطر", "استسقاء", "مثانه", "مات", "ماتت",
        "نفوق", "خمول", "تعبان", "تعبانه", "تشخيص", "قرح", "قرحه",
        "جرح", "جروح", "انتفاخ", "فقدان الشهيه", "مش بياكل", "مش بتاكل",
        "لا ياكل", "لا تاكل", "ما ياكل", "ما بتاكل", "بتاكل", "بياكل",
        "ياكل", "تاكل", "بتتغذى", "بتغذي", "زعانف", "حرش",
        "بياض", "بقع", "بقعه", "عين", "عيون", "غشاوه", "غيمه", "خياشيم",
        "افرازات", "اختناق", "عائمه", "مقلوبه", "سباحه", "رائحه", "تورم",
        "احمرار", "جلد", "قشور", "منتفخ", "حكه", "هرش", "مخاط", "براز",
        "فضلات", "ديدان", "قمل", "حلم", "خامل", "كسول", "امساك", "اسهال",
        "دواء", "علاجات", "مضاد حيوي", "جرعه", "اعراض", "رعايه",
        "اعتن", "اهتم", "كيف", "ازاي", "طريقه", "خطوات", "مبتدئ",
        "مبتدئين", "اختيار", "اختار",
        # أعراض ظاهرة في الجسم (خرم الرأس/الأنف، إلخ)
        "خرم", "ثقب", "ثقوب", "انف", "راس", "عيان", "عيانه",
        # توافق
        "توافق", "يتعايش", "يعيش", "تعيش", "بتعيش", "مع بعض", "في نفس الحوض",
        "يضرب", "شراسه", "ينفع مع", "بتموت", "تموت",
        # حوض ومعدات ومياه
        "حوض", "احواض", "فلتر", "فلاتر", "ميديا", "نترات", "نيتريت",
        "امونيا", "كلور", "مياه", "ماء", "سخان", "حراره", "درجه",
        "دوره", "تاسيس", "اكسجين", "مضخه", "اضاءه", "اضاء", "نبات",
        "نباتات", "طحالب", "طحلب", "تفريخ", "تزاوج", "بيض", "ولاده",
        "زريعه", "تكاثر", "حجم", "سعه", "لتر", "تنظيف", "تغيير",
        "صيانه", "سماد", "تربه", "سيكلر", "لمبه", "لمبات", "كهرباء",
        # أغذية ومعلبات ومنتجات غير حية
        "طعام", "اطعمة", "اكل", "غذاء", "علف", "تغذيه", "دراي", "كنز", "معلبات", "food",
        "ارتيميا", "زيت", "مجمد", "مشوي", "مقلي", "فيليه",
        # حيوانات أخرى
        "قط", "قطط", "قطه", "كلب", "كلاب", "طيور", "طير", "بادجي",
        "كوكتيل", "كناري", "سلحفاه", "سلاحف", "ريتريفر",
    )
    if normalize_arabic(term)
)

# كلمات عامة لا تُستخدم في مطابقة اسم السمكة المطلوبة داخل أسماء الأصناف.
_FISH_QUERY_STOPWORDS = frozenset(
    normalize_arabic(word)
    for word in (
        "سمك", "سمكه", "اسماك", "فيش", "fish", "الزينه", "زينه",
        "حي", "حيه", "طيور", "طير", "طائر", "عصفور", "عصافير",
        "كائنات", "كائن", "عندكم", "عندك", "هل", "فيه", "في", "من", "ايه",
        "ما", "ماذا", "بكام", "بكم", "سعر", "اسعار", "متوفر", "متوفره",
        "موجود", "متاح", "توفر", "للبيع", "بيع", "تبيع", "بتبيع",
        "بتجيبوا", "تجيبوا", "اشتري", "عايز", "عايزه", "اريد", "ممكن",
        "لو", "سمحت", "عن", "او", "و", "ال", "هو", "هي", "دي", "ده",
        "تاني", "تانى", "Available", "price", "buy",
    )
    if normalize_arabic(word)
)


def has_prior_user_history(history):
    """هل يوجد سجل محادثة سابق يحتوي على رسالة عميل حقيقية؟"""
    if not history:
        return False
    try:
        items = list(history)
    except TypeError:
        return False
    for item in items:
        if isinstance(item, dict):
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "").strip()
            if role in ("user", "human") and content and not content.startswith("[صورة"):
                return True
        elif isinstance(item, str) and item.strip():
            return True
    return False


def _welcome_prefix(history, emoji="🐠"):
    """ترحيب في بداية المحادثة فقط، دون تكراره في المتابعات."""
    if has_prior_user_history(history):
        return ""
    return f"أهلاً بك في محل «سوق الزينة» {emoji}\n"


def _history_specific_query_forms(history, intent_check=None, max_messages=24):
    """استخراج كلمات طلب سابق من نفس النوع (سمك/طير) لفلترة المتابعة."""
    if not history:
        return set()
    try:
        messages = list(history)[-max_messages:]
    except TypeError:
        return set()
    for item in reversed(messages):
        if isinstance(item, dict):
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "")
        elif isinstance(item, str):
            role, content = "user", item
        else:
            continue
        if role not in ("user", "human"):
            continue
        content = content.strip()
        if not content or content.startswith("[صورة"):
            continue
        if intent_check is not None and not intent_check(content):
            continue
        forms = _fish_query_forms(content)
        if forms:
            return forms
    return set()


def _arabic_token_forms(text):
    """إرجاع صيغ كل كلمات النص بعد التطبيع (بدون أل التعريف وحروف العطف)."""
    forms = set()
    for token in normalize_arabic(text).split():
        forms.update(token_forms(token))
    return forms


def _norm_text_has_term(norm_text, norm_terms):
    """هل يحتوي النص المطبع على أي مصطلح من القائمة (مع مراعاة اللواحق البسيطة)؟"""
    if not norm_text or not norm_terms:
        return False
    token_forms_set = _arabic_token_forms(norm_text)
    for term in norm_terms:
        if " " in term:
            if term in norm_text:
                return True
            continue
        if term in token_forms_set:
            return True
        if len(term) >= 3 and term in norm_text:
            return True
        for form in token_forms_set:
            if len(form) > len(term) and form.startswith(term):
                return True
    return False


def is_live_fish_intent(text):
    """كشف ما إذا كان السؤال يستفسر عن توفر/بيع أسماك الزينة الحية بأي لفظ.

    يشمل الأسئلة المباشرة (سمك/أسماك) وأسئلة أسماء الأنواع (عندك جوبي؟)،
    ويستثني أسئلة الرعاية والأمراض والتوافق والتغذية والمعدات والأحياء الأخرى.
    """
    norm = normalize_arabic(text)
    if not norm:
        return False

    fish_signal = any(term in norm for term in ("سمك", "اسماك", "fish"))
    if not fish_signal:
        token_forms_set = _arabic_token_forms(norm)
        fish_signal = bool(token_forms_set & set(LIVE_FISH_SPECIES_TERMS))
    if not fish_signal:
        return False

    if _norm_text_has_term(norm, LIVE_FISH_NON_SALE_TERMS):
        return False
    return True


def format_item_price(item):
    """تنسيق سعر صنف للعرض في ردود العملاء."""
    if not isinstance(item, dict):
        return "تواصل للسعر"
    raw = str(item.get("raw_price") or "").strip()
    if raw:
        if any(ch.isdigit() for ch in raw):
            return raw if ("ج" in raw or "جنيه" in raw) else f"{raw} ج"
        return raw
    try:
        numeric = float(item.get("price") or 0)
    except (ValueError, TypeError):
        numeric = 0.0
    if numeric > 0:
        return f"{format_price(numeric)} ج"
    return "تواصل للسعر"


def _shop_whatsapp_link(shop_url):
    value = str(shop_url or DEFAULT_SHOP_WHATSAPP).strip()
    if value.startswith(("http://", "https://")):
        return value
    digits = normalize_msisdn(value) or DEFAULT_SHOP_WHATSAPP
    return f"https://wa.me/{digits}"


def _fish_query_forms(query):
    forms = set()
    for token in normalize_arabic(query).split():
        if token in _FISH_QUERY_STOPWORDS or len(token) < 2:
            continue
        forms.update(token_forms(token))
    return forms


def _fish_item_match_forms(item):
    text = " ".join(
        str(item.get(key) or "")
        for key in ("product", "aliases")
    )
    forms = set()
    for token in normalize_arabic(text).split():
        if len(token) < 2:
            continue
        forms.update(token_forms(token))
    return forms


def build_live_fish_reply(items, shop_url=DEFAULT_SHOP_WHATSAPP, query="", history=None):
    """بناء رد حاسم عن الأسماك الحية من المخزون دون أي نفي للبيع.

    - إذا توجد أسماك حية متوفرة: يعرضها بالأسعار (ويرشح المطابق للسؤال إن وُجد،
      ويستعين بسياق المحادثة إذا كانت الرسالة الحالية عامة).
    - إذا لم توجد: يوضح أن المحل متخصص في أسماك الزينة الحية وأن التوفر
      يتغير يومياً ويُؤكد من الإدارة، ولا ينفي البيع أبداً.
    """
    items = items or []
    link = _shop_whatsapp_link(shop_url)
    live = collect_live_fish(items)
    prefix = _welcome_prefix(history, "🐠")

    if not live:
        if not items:
            return (
                f"{prefix}"
                "المحل متخصص في بيع أسماك الزينة الحية، لكن قائمة المخزون والأسعار "
                "غير متاحة الآن للتأكد من المتوفر اليوم.\n"
                "يمكنك التأكد فوراً من التوفر الحالي عبر الإدارة:\n"
                f"{link}"
            )
        return (
            f"{prefix}"
            "المحل متخصص في بيع أسماك الزينة الحية، ولا توجد حالياً أصناف أسماك حية "
            "مسجلة بحالة «متوفر» في جدول المخزون.\n"
            "توقف الجدول لا يعني عدم بيع الأسماك، والتوفر يتغير يومياً؛ "
            "يمكنك تأكيد المتاح الآن عبر الإدارة:\n"
            f"{link}"
        )

    query_forms = _fish_query_forms(query)
    if not query_forms and history:
        query_forms = _history_specific_query_forms(
            history, intent_check=is_live_fish_intent
        )
    matched = []
    if query_forms:
        for it in live:
            if query_forms & _fish_item_match_forms(it):
                matched.append(it)

    if matched:
        header = "أسماك الزينة الحية المتوفرة المطابقة لطلبك:"
        shown = matched
    elif query_forms:
        header = (
            "لم أجد صنفاً مطابقاً تماماً لطلبك ضمن الأسماك الحية المتوفرة حالياً، "
            "وهذه الأسماك الحية المتوفرة الآن:"
        )
        shown = live
    else:
        header = "أسماك الزينة الحية المتوفرة حالياً:"
        shown = live

    lines = [f"{prefix}{header}"]
    for item in shown[:50]:
        product = str(item.get("product") or "").strip() or "سمكة زينة"
        lines.append(
            f"▫️ *{product}* — السعر: *{format_item_price(item)}* — متوفر"
        )
    lines.append(f"\nللحجز والاستفسار المباشر:\n{link}")
    return "\n".join(lines)


# ==========================================
# حارس أسئلة الطعام (حصر النتائج في نوع الحيوان)
# ==========================================

_FOOD_QUERY_TERM_FORMS = frozenset(
    normalize_arabic(term)
    for term in (
        "طعام", "اطعمة", "غذاء", "علف", "اكل", "دراي", "دراى", "food",
        "كنز", "معلبات", "معلبه", "وجبه", "وجبات",
    )
)

_FOOD_AVAILABILITY_TERMS = tuple(
    normalize_arabic(term)
    for term in (
        "عندكم", "عندك", "فيه", "يوجد", "هل يوجد", "بكام", "بكم", "سعر",
        "اسعار", "متوفر", "متوفرين", "متاحة", "متاح", "موجود", "موجوده",
        "عايز", "عايزه", "اريد", "اشتري", "للبيع", "تبيع", "انواع",
        "قائمه", "قائمة", "نوع", "اصناف", "منتجات",
    )
)

_FOOD_CARE_PHRASES = tuple(
    normalize_arabic(term)
    for term in (
        "مش بياكل", "مش بتاكل", "مش ياكل", "مش تاكل",
        "لا ياكل", "لا تاكل", "ما ياكل", "ما بتاكل", "ما تاكل",
        "رفض الاكل", "رفض الطعام", "امتنع عن الاكل",
        "اعراض", "مريض", "مريضه", "مرض", "علاج", "اسهال", "امساك",
        "قيء", "ترجيع", "تسمم", "حساسيه", "جرعه", "جرعات",
        "مفيد", "يفيد", "فوائد", "مكونات", "سعرات", "ينفع",
        "مسموح", "ممنوع", "وصفه", "طريقه", "كيف", "ازاي",
        "لماذا", "ليه", "افضل",
    )
)

# ألفاظ تدل على منتجات غير غذائية؛ إذا اجتمعت مع كلمة طعام فالسؤال مختلط
# ويُترك للنموذج ليجيب عن كل الأصناف من قائمة المخزون بدل حارس الطعام.
_NON_FOOD_PRODUCT_TERMS = tuple(
    normalize_arabic(term)
    for term in (
        "رمل", "ليتر بوكس", "لتر بوكس", "litter",
        "مستلزمات", "اكسسوارات", "اكسسوار",
        "لعبه", "العاب", "حبل", "طوق", "سلسله",
        "قفص", "اقفاص", "بيت", "عش", "اعشاش",
        "شامبو", "فرشاه", "مشط", "مقص", "منظف", "مطهر", "معطر",
        "فلتر", "حوض", "احواض", "مضخه", "سخان", "كشاف", "اضاءه",
        "هيتر", "ثرموستات", "ديكور", "صخور", "جرش", "خشب",
        "نبات", "نباتات", "بذور", "سماد", "تربه", "صبار", "كاكتوس",
        "شتله", "شتلات", "اصيص",
    )
)

ANIMAL_TYPE_TERMS = {
    "fish": (
        "سمك", "سمكه", "سمكي", "سمكتي", "اسماك", "fish", "fishes",
    ),
    "cat": (
        "قط", "قطه", "قطط", "قططي", "قطتي", "بسه", "بسي", "بستي",
        "cat", "cats", "kitten", "كات", "كاتس",
    ),
    "dog": (
        "كلب", "كلبه", "كلاب", "كلابي", "كلبي", "جرو", "جراء",
        "dog", "dogs", "puppy",
    ),
    "bird": (
        "طير", "طائر", "طيور", "عصفور", "عصافير", "بادجي", "بدجي",
        "كوكتيل", "كناري", "ببغاء", "bird", "birds",
    ),
    "turtle": ("سلحفاه", "سلحفه", "سلاحف", "turtle", "turtles"),
    "rabbit": ("ارنب", "ارنبه", "ارانب", "rabbit", "rabbits"),
    "rodent": ("هامستر", "قوارض", "جرذ", "فار", "hamster", "rodents"),
}

_ANIMAL_TYPE_FORMS = {
    key: frozenset(normalize_arabic(term) for term in terms)
    for key, terms in ANIMAL_TYPE_TERMS.items()
}

_FISH_SPECIES_TOKENS = frozenset(
    token
    for term in LIVE_FISH_SPECIES_TERMS
    for token in normalize_arabic(term).split()
    if len(token) >= 3
)

ANIMAL_TYPE_LABELS = {
    "fish": "الأسماك",
    "cat": "القطط",
    "dog": "الكلاب",
    "bird": "الطيور",
    "turtle": "السلاحف",
    "rabbit": "الأرانب",
    "rodent": "القوارض",
}

_ANIMAL_TYPE_ORDER = ("fish", "cat", "dog", "bird", "turtle", "rabbit", "rodent")


def _query_token_forms(text):
    forms = set()
    for token in normalize_arabic(text or "").split():
        if token:
            forms.update(token_forms(token))
    return forms


def _animal_query_token_forms(text):
    """صور الكلمات لاستنتاج نوع الحيوان، مع دعم «بـ» الجر الملتصقة مثل «بقط»."""
    forms = set()
    for token in normalize_arabic(text or "").split():
        if not token:
            continue
        forms.update(token_forms(token))
        if token.startswith("ب") and len(token) > 2:
            forms.update(token_forms(token[1:]))
    return forms


def _food_text_terms(text):
    """هل يحتوي النص على كلمة تدل على الطعام/العلف؟"""
    return _query_token_forms(text) & _FOOD_QUERY_TERM_FORMS


def _has_non_food_product_term(norm_text):
    """هل يذكر النص منتجاً غير غذائي (رمل، مستلزمات، نبات...)? """
    forms = set()
    for token in (norm_text or "").split():
        forms.update(token_forms(token))
        # token_forms لا يحذف واو/فاء العطف المجردة قبل كلمة بدون «ال»
        # مثل «ورمل»، فنضيف الصورة المجردة محلياً لهذا الفحص.
        if token.startswith(("و", "ف")) and len(token) > 3:
            forms.add(token[1:])
    for term in _NON_FOOD_PRODUCT_TERMS:
        if " " in term:
            if term in norm_text:
                return True
        elif term in forms:
            return True
    return False


def _strip_flavor_terms(norm_text):
    """إزالة عبارات النكهة (مثل «بطعم السمك») حتى لا تُحسب نوع الحيوان."""
    text = re.sub(r"(?:بنكهه|بطعم|نكهه|طعم)\s+\S+", " ", norm_text or "")
    return re.sub(r"\s+", " ", text.replace("بالسمك", " ")).strip()


def detect_animal_types(text):
    """استخراج أنواع الحيوانات المذكورة في نص (سمك/قطط/كلاب/طيور...)."""
    norm = _strip_flavor_terms(normalize_arabic(text or ""))
    if not norm:
        return set()
    forms = _animal_query_token_forms(norm)
    found = {
        key
        for key, type_forms in _ANIMAL_TYPE_FORMS.items()
        if forms & type_forms
    }
    if forms & _FISH_SPECIES_TOKENS:
        found.add("fish")
    return found


def _history_animal_types(history, max_messages=24):
    """استنتاج نوع الحيوان من أحدث رسائل العميل في سجل المحادثة.

    نعتمد على رسائل العميل فقط لأن ردود المساعد العامة (مثل سؤال «لأي حيوان؟»
    الذي يسرد كل الأنواع) قد تُضلل الاستنتاج.
    """
    if not history:
        return set()
    try:
        messages = list(history)[-max_messages:]
    except TypeError:
        return set()
    for item in reversed(messages):
        if isinstance(item, dict):
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "")
        elif isinstance(item, str):
            role, content = "user", item
        else:
            continue
        if role not in ("user", "human"):
            continue
        types = detect_animal_types(content)
        if types:
            return types
    return set()


def item_animal_types(item):
    """أنواع الحيوانات التي يخدمها صنف الطعام حسب اسمه وملاحظاته وأسمائه البديلة."""
    if not isinstance(item, dict):
        return set()
    text = " ".join(
        str(item.get(key) or "")
        for key in ("product", "aliases", "notes", "specs", "category")
    )
    return detect_animal_types(text)


def is_food_query_intent(text):
    """هل الرسالة استفسار عن توفر/سعر طعام (وليس رعاية أو منتج عناية)؟"""
    norm = normalize_arabic(text or "")
    if not norm:
        return False

    scope = resolve_catalog_scope(text)
    if scope is not None:
        if scope.is_advice:
            return False
        if scope.facets:
            # الطلبات المختلطة (مثل طعام + رمل) تُترك للنموذج/الرد المنسق.
            if scope.is_mixed:
                return False
            # «دراي شامبو» = عناية ونظافة وليس طعاماً، و«دراي» وحدها = طعام جاف.
            return bool(scope.food_only)
    if not _food_text_terms(norm):
        return False

    # الطلبات المختلطة (مثل طعام + رمل) تُترك للنموذج ليجيب عن كل الأصناف.
    if _has_non_food_product_term(norm):
        return False

    forms = _query_token_forms(norm)
    has_availability = False
    for term in _FOOD_AVAILABILITY_TERMS:
        if " " in term:
            if term in norm:
                has_availability = True
                break
        elif term in forms:
            has_availability = True
            break

    has_care = False
    for term in _FOOD_CARE_PHRASES:
        if " " in term:
            if term in norm:
                has_care = True
                break
        elif term in forms or (len(term) >= 4 and term in norm):
            has_care = True
            break

    if has_care and not has_availability:
        return False
    return True


def _food_item_direct_match(item, query_norm):
    """هل يذكر السؤال اسم الصنف أو أحد أسمائه البديلة صراحة؟"""
    product_norm = normalize_arabic(item.get("product", ""))
    if product_norm and len(product_norm) >= 3 and product_norm in query_norm:
        return True
    aliases_raw = str(item.get("aliases") or "")
    for alias in re.split(r"[,،;؛/\n]+", aliases_raw):
        alias_norm = normalize_arabic(alias.strip())
        if alias_norm and len(alias_norm) >= 3 and alias_norm in query_norm:
            return True
    return False


def select_food_items_for_query(items, query, history=None):
    """اختيار أصناف الطعام التي تطابق النطاق ونوع الحيوان المذكور فقط.

    يعتمد على تصنيف الصنف الصحيح (طعام/جاف) لا على اشتراك كلمة «دراي»،
    ويستنتج نوع الحيوان من سجل المحادثة في المتابعة مثل «بكام الدراي؟».
    """
    available_food = collect_food_items(items)
    query_norm = normalize_arabic(query or "")
    targets = detect_animal_types(query)
    if not targets:
        targets = _history_animal_types(history)

    scope = resolve_catalog_scope(query, history=history)
    if scope is not None and scope.facets:
        if scope.animals:
            targets = set(scope.animals)
        food_facets = [
            facet
            for facet in scope.facets
            if facet.kind in ("food", "dry_food")
        ]
        if not targets:
            direct = [
                it
                for it in available_food
                if _food_item_direct_match(it, query_norm)
            ]
            return direct, set()
        if not food_facets:
            return [], set(targets)
        try:
            cs = _catalog_scope_module()
            facets = tuple(
                cs.CatalogFacet(
                    kind=facet.kind,
                    animals=facet.animals or frozenset(targets),
                )
                for facet in food_facets
            )
            scoped = cs.CatalogScope(
                query=scope.query,
                facets=facets,
                animals=frozenset(targets),
            )
            matches = cs.select_items_for_scope(
                available_food, scoped, query
            )
            return matches, set(targets)
        except Exception:
            pass

    if not targets:
        direct = [
            it
            for it in available_food
            if _food_item_direct_match(it, query_norm)
        ]
        return direct, targets

    matches = []
    for it in available_food:
        tags = item_animal_types(it)
        if tags & targets:
            matches.append(it)
        elif not tags and _food_item_direct_match(it, query_norm):
            matches.append(it)
    return matches, targets


def build_food_reply(items, shop_url=DEFAULT_SHOP_WHATSAPP, query="", history=None):
    """بناء رد من المخزون لسؤال الطعام مقصوراً على نوع الحيوان المسؤول عنه."""
    items = items or []
    link = _shop_whatsapp_link(shop_url)
    prefix = _welcome_prefix(history, "🐠")

    if not items:
        return (
            f"{prefix}"
            "قائمة المخزون والأسعار غير متاحة الآن لمعرفة المتوفر من الطعام.\n"
            "يمكنك التواصل مع الإدارة مباشرة:\n"
            f"{link}"
        )

    matches, targets = select_food_items_for_query(items, query, history=history)

    if not targets:
        if matches:
            lines = [
                f"{prefix}الأصناف المطابقة لطلبك:",
            ]
            for it in matches[:10]:
                lines.append(
                    f"▫️ *{it.get('product', '')}* — السعر: *{format_item_price(it)}* "
                    f"— الحالة: *{it.get('status') or 'غير محدد'}*"
                )
            lines.append(f"\nللحجز والاستفسار المباشر:\n{link}")
            return "\n".join(lines)
        return (
            f"{prefix}"
            "لأي حيوان تبحث عن طعام؟ (الأسماك، القطط، الكلاب، الطيور...)\n"
            "اكتب نوع الحيوان وسأعرض لك الطعام المخصص له فقط."
        )

    labels = [
        ANIMAL_TYPE_LABELS[key]
        for key in _ANIMAL_TYPE_ORDER
        if key in targets
    ]
    label_text = " و".join(labels)

    if not matches:
        return (
            f"{prefix}"
            f"لا يوجد حالياً طعام متوفر مخصص لـ«{label_text}» في قائمة المخزون.\n"
            "يمكنك التواصل مع الإدارة للتأكد من المتوفر أو طلب الصنف:\n"
            f"{link}"
        )

    lines = [
        f"{prefix}أطعمة {label_text} المتوفرة حالياً:",
    ]
    for it in matches[:15]:
        lines.append(
            f"▫️ *{it.get('product', '')}* — السعر: *{format_item_price(it)}* "
            f"— الحالة: *{it.get('status') or 'متوفر'}*"
        )
    lines.append(f"\nللحجز والاستفسار المباشر:\n{link}")
    return "\n".join(lines)


def build_scoped_catalog_reply(
    items,
    shop_url=DEFAULT_SHOP_WHATSAPP,
    query="",
    history=None,
):
    """رد مباشر موثق من الشيت لسؤال توفر/سعر/قائمة محدد النطاق.

    يعيد None للأسئلة الاستشارية أو العامة أو التي لا تحمل نطاق منتج واضحاً
    حتى تذهب للنموذج مع نسخة المخزون المقيّدة بالنطاق.
    """
    if not query:
        return None
    scope = resolve_catalog_scope(query, history=history)
    if scope is None:
        return None
    if (
        not scope.facets
        or scope.is_advice
        or scope.general_catalog
        or not scope.is_catalog_question
    ):
        return None

    items = items or []
    link = _shop_whatsapp_link(shop_url)
    prefix = _welcome_prefix(history, "🐠")
    scope_label = describe_catalog_scope(scope)

    if scope.needs_animal_clarification:
        return (
            f"{prefix}لأي حيوان تبحث عن {scope_label}؟ "
            "(الأسماك، القطط، الكلاب، الطيور...)\n"
            "اكتب نوع الحيوان وسأعرض لك الأصناف المخصصة له فقط."
        )

    if not items:
        return (
            f"{prefix}قائمة المخزون والأسعار غير متاحة الآن للتأكد من "
            f"«{scope_label}».\n"
            "يمكنك التواصل مع الإدارة مباشرة:\n"
            f"{link}"
        )

    selected = select_items_for_scope(items, scope, query)
    if not selected:
        return (
            f"{prefix}لا توجد أصناف مسجلة مطابقة لطلبك ({scope_label}) "
            "في قائمة المخزون الحالية.\n"
            "يمكنك التواصل مع الإدارة للتأكد من المتوفر أو طلب الصنف:\n"
            f"{link}"
        )

    available = [it for it in selected if it.get("available")]
    if available:
        lines = [
            f"{prefix}الأصناف المطابقة لطلبك ({scope_label}) من قائمة المخزون:"
        ]
    else:
        lines = [
            f"{prefix}الأصناف المسجلة لطلبك ({scope_label}) غير متوفرة حالياً:"
        ]

    shown = selected[:15]
    for it in shown:
        status = str(
            it.get("status")
            or ("متوفر" if it.get("available") else "غير متوفر")
        ).strip()
        line = (
            f"▫️ *{it.get('product', '')}* — السعر: *{format_item_price(it)}* "
            f"— الحالة: *{status}*"
        )
        # كتالوج بصري: إرفاق رابط صورة الصنف إن وُجد (قابلة للنقر في واتساب وستريملت)
        img_value = (
            it.get("product_image_url")
            or it.get("image_url")
            or it.get("رابط الصورة")
            or ""
        )
        image_urls = extract_product_image_urls(img_value) if img_value else []
        if image_urls:
            line += f"\n   🖼️ صورة المنتج: {image_urls[0]}"
        # مميزات وفوائد ومواصفات موثقة من الشيت (بدون اختراع)
        desc = format_product_info_inline(it, max_len=240)
        if desc:
            line += f"\n   ℹ️ {desc}"
        lines.append(line)
    if len(selected) > len(shown):
        lines.append(
            f"… و{len(selected) - len(shown)} صنف آخر داخل نفس النطاق "
            "(تواصل مع الإدارة للتفاصيل)."
        )
    lines.append(f"\nللحجز والاستفسار المباشر:\n{link}")
    return "\n".join(lines)


# ==========================================
# معلومات المنتجات الموثقة (المميزات/الفوائد/الحدود) — معتمدة فقط
# ==========================================

_PRODUCT_INFO_REVIEW_NEGATIVE = (
    "غير معتمد",
    "غير معتمده",
    "مرفوض",
    "rejected",
    "internal review",
    "internal_review",
    "pending",
    "draft",
    "مسوده",
    "قيد المراجعه",
)

_PRODUCT_INFO_REVIEW_POSITIVE = (
    "معتمد",
    "معتمده",
    "approved",
)


def is_product_info_approved(item):
    """هل معلومات المنتج الإضافية معتمدة للعرض للعميل؟ (فارغ = معتمد للتوافق القديم)."""
    if not isinstance(item, dict):
        return False
    raw_status = str(item.get("review_status") or "").strip()
    if not raw_status:
        return True
    status = normalize_arabic(raw_status)
    if any(marker in status for marker in _PRODUCT_INFO_REVIEW_NEGATIVE):
        return False
    return any(marker in status for marker in _PRODUCT_INFO_REVIEW_POSITIVE)


def get_product_info(item):
    """إرجاع حقول معلومات المنتج الجديدة بعد فحص حالة المراجعة (بدون اختراع)."""
    if not isinstance(item, dict) or not is_product_info_approved(item):
        return {}
    info = {}
    for key in ("features", "benefits", "suitable_for", "limits", "info_source"):
        value = " ".join(str(item.get(key) or "").split())
        if value:
            info[key] = value
    return info


def format_product_info_inline(item, max_len=240):
    """نص مختصر لمميزات ومواصفات الصنف من الشيت (بدون اختراع)."""
    if not isinstance(item, dict):
        return ""
    info = get_product_info(item)
    specs = " ".join(str(item.get("specs") or "").split())
    notes = " ".join(str(item.get("notes") or "").split())
    parts = []
    if specs:
        parts.append(f"مواصفات: {specs}")
    if info.get("features"):
        parts.append(f"مميزات: {info['features']}")
    if info.get("benefits"):
        parts.append(f"فوائد: {info['benefits']}")
    if info.get("suitable_for"):
        parts.append(f"يناسب: {info['suitable_for']}")
    if info.get("limits"):
        parts.append(f"تنبيهات: {info['limits']}")
    if notes:
        parts.append(f"ملاحظات: {notes}")
    text = " | ".join(parts)
    if max_len and len(text) > max_len:
        text = text[:max_len].rstrip() + "…"
    return text


# ==========================================
# حارس «مميزات/فوائد/مواصفات المنتج» (حتمي من الشيت الموثق)
# ==========================================

_PRODUCT_FEATURE_SINGLE_CUES = (
    "مميزات", "مميزاته", "مميزاتها", "ميزات", "ميزه", "ميزته", "ميزتها",
    "فوائد", "فوائده", "فوائدها", "فوايد", "فائده", "فايدته", "فايدتها",
    "مواصفات", "مواصفته", "مواصفاتها", "عيوب", "عيوبه", "عيوبها", "عيب", "عيبه",
    "مقارنه", "specs", "features", "benefits",
)

_PRODUCT_FEATURE_PHRASE_CUES = tuple(
    normalize_arabic(phrase)
    for phrase in (
        "ايه الفرق", "الفرق بين", "قارن بين", "قارن", "ايه مميزات",
        "ايه فوائد", "ايه عيوب", "ايه مواصفات",
        "يناسب ايه", "يناسب ايش", "يناسب لمين", "مناسب لايه", "مناسب لاي",
        "مناسب لمين", "ينفع لايه", "ينفع لاي",
        "بيستخدم في ايه", "بيستعمل في ايه", "استخدامه ايه", "استعماله ايه",
        "ازاي بيشتغل", "كيف بيشتغل", "بيشتغل ازاي", "بيوفر ايه",
        "فايدته ايه", "فايدتها ايه", "مكوناته ايه",
    )
)

_PRODUCT_FEATURE_CUE_TOKENS = frozenset().union(
    *(token_forms(word) for word in _PRODUCT_FEATURE_SINGLE_CUES)
)

# صيغ الشكوى التشخيصية التي لا يجب أن يختطفها حارس المميزات (مثل «عندي عيب في الفلتر»).
_PRODUCT_FEATURE_COMPLAINT_PATTERNS = tuple(
    normalize_arabic(phrase)
    for phrase in (
        "عندي عيب", "عندي عيوب", "فيه عيب", "فيها عيب", "حصل عيب",
        "ظهر عيب", "عيب في", "عيوب في", "عندي مشكله", "فيه مشكله",
    )
)

# إشارات صريحة لا تُلغى حتى لو وُجدت صيغة شكوى.
_PRODUCT_FEATURE_STRONG_CUES = tuple(
    normalize_arabic(phrase)
    for phrase in (
        "مميزات", "ميزات", "فوائد", "فوايد", "مواصفات", "مقارنه", "الفرق بين", "قارن",
    )
)


def _product_feature_token_is_cue(token):
    forms = token_forms(token)
    if token.startswith(("و", "ف")) and len(token) > 2:
        forms |= token_forms(token[1:])
    return bool(forms & _PRODUCT_FEATURE_CUE_TOKENS)


def is_product_features_intent(query):
    """هل السؤال صراحةً عن مميزات/فوائد/مواصفات/مقارنة منتج؟"""
    norm = normalize_arabic(query or "")
    if not norm:
        return False
    if any(cue in norm for cue in _PRODUCT_FEATURE_STRONG_CUES):
        return True
    if any(pattern in norm for pattern in _PRODUCT_FEATURE_COMPLAINT_PATTERNS):
        return False
    if any(phrase in norm for phrase in _PRODUCT_FEATURE_PHRASE_CUES):
        return True
    return any(
        _product_feature_token_is_cue(token) for token in norm.split()
    )


def _strip_product_feature_cues(text):
    norm = normalize_arabic(text or "")
    if not norm:
        return ""
    tokens = [
        token
        for token in norm.split()
        if not _product_feature_token_is_cue(token)
    ]
    return " ".join(tokens)


def _score_product_info_match(cleaned_query, item):
    if not cleaned_query or not isinstance(item, dict):
        return 0.0
    product = str(item.get("product") or "").strip()
    if not product:
        return 0.0
    aliases = str(item.get("aliases") or "")
    q_norm = normalize_arabic(cleaned_query)
    hay_norm = normalize_arabic(product + " " + aliases)
    if not q_norm or not hay_norm:
        return 0.0
    score = 0.0
    if len(q_norm) >= 3 and q_norm in hay_norm:
        score += 30.0
    else:
        for part in re.split(r"[,،;؛/\n]+", product + "\n" + aliases):
            part_norm = normalize_arabic(part)
            if len(part_norm) >= 3 and part_norm in q_norm:
                score += 18.0
                break
    q_distinct, q_weak = _image_match_token_sets(cleaned_query)
    item_distinct, item_weak = _image_match_token_sets(product + " " + aliases)
    if q_distinct and item_distinct:
        overlap = q_distinct & item_distinct
        if overlap:
            score += min(len(overlap), 4) * 6.0
    if q_weak and item_weak:
        weak_overlap = q_weak & item_weak
        if weak_overlap:
            score += min(len(weak_overlap), 3) * 2.0
    return score


def _find_product_info_matches(items, query, history=None, limit=3):
    if not items or not query:
        return []
    cleaned = _strip_product_feature_cues(query)
    distinct, weak = _image_match_token_sets(cleaned)
    candidate_queries = [cleaned] if (distinct or weak) else []
    if not candidate_queries and history:
        for content in _history_texts(history, ("user", "human"), max_messages=12):
            hist_cleaned = _strip_product_feature_cues(content)
            h_distinct, h_weak = _image_match_token_sets(hist_cleaned)
            if hist_cleaned and (h_distinct or h_weak):
                candidate_queries.append(hist_cleaned)
                if len(candidate_queries) >= 4:
                    break

    for candidate in candidate_queries:
        scored = []
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            score = _score_product_info_match(candidate, item)
            if score >= 4.0:
                scored.append((score, 1 if item.get("available") else 0, -idx, item))
        if scored:
            scored.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)
            return [row[3] for row in scored[: max(1, int(limit or 3))]]
    return []


def build_product_features_reply(
    items,
    shop_url=DEFAULT_SHOP_WHATSAPP,
    query="",
    history=None,
):
    """رد مباشر من حقول الشيت الموثقة (مميزات/فوائد/مواصفات/حدود) بدون اختراع.

    يعيد None إن لم يكن السؤال عن مميزات منتج أو لم يطابق صنفاً محدداً،
    حتى لا يختطف الأسئلة العادية أو أسئلة التوفر/السعر/الرعاية.
    """
    if not query or not items:
        return None
    if not is_product_features_intent(query):
        return None
    matches = _find_product_info_matches(items, query, history=history, limit=3)
    if not matches:
        return None

    link = _shop_whatsapp_link(shop_url)
    prefix = _welcome_prefix(history, "🐠")
    lines = [f"{prefix}معلومات الأصناف الموثقة من قائمة المخزون:"]
    for it in matches:
        status = str(
            it.get("status")
            or ("متوفر" if it.get("available") else "غير متوفر")
        ).strip()
        lines.append(
            f"▫️ *{it.get('product', '')}* — السعر: *{format_item_price(it)}* "
            f"— الحالة: *{status}*"
        )
        info = get_product_info(it)
        specs = " ".join(str(it.get("specs") or "").split())
        notes = " ".join(str(it.get("notes") or "").split())
        detail_lines = []
        if specs:
            detail_lines.append(f"   ℹ️ المواصفات: {specs[:220]}")
        if info.get("features"):
            detail_lines.append(f"   ✨ المميزات: {info['features'][:300]}")
        if info.get("benefits"):
            detail_lines.append(f"   ✅ الفوائد: {info['benefits'][:300]}")
        if info.get("suitable_for"):
            detail_lines.append(f"   🎯 يناسب: {info['suitable_for'][:200]}")
        if info.get("limits"):
            detail_lines.append(
                f"   ⚠️ حدود وتنبيهات: {info['limits'][:250]}"
            )
        if notes:
            detail_lines.append(f"   📝 ملاحظات: {notes[:220]}")
        image_urls = get_item_image_urls(it)
        if image_urls:
            detail_lines.append(f"   🖼️ صورة المنتج: {image_urls[0]}")
        if detail_lines:
            lines.extend(detail_lines)
        else:
            lines.append(
                "   ℹ️ لا توجد مواصفات أو مميزات موثقة إضافية مسجلة لهذا الصنف "
                "حالياً (المتاح: الاسم والسعر والحالة)."
            )
    lines.append(f"\nللحجز والاستفسار المباشر:\n{link}")
    return "\n".join(lines)


# ==========================================
# حارس «جهّز لي الحوض» (بناء تجهيزة من المخزون الفعلي)
# ==========================================

def _setup_builder_module():
    """استيراد وحدة بناء التجهيزة محلياً لتفادي الاستيراد الدائري."""
    import setup_builder
    return setup_builder


def build_setup_guard(items, shop_url=DEFAULT_SHOP_WHATSAPP, query="", history=None):
    """إرجاع (الرد، خطة التجهيزة) إن كانت الرسالة طلب تجهيزة حوض، وإلا (None, None)."""
    if not query:
        return None, None
    try:
        sb = _setup_builder_module()
        plan = sb.build_setup_plan(items, query, history=history)
        if plan is None:
            return None, None
        reply = sb.format_setup_reply(
            plan, shop_url=shop_url, history=history
        )
        return reply, plan
    except Exception as exc:
        logging.warning("Setup guard skipped: %s", type(exc).__name__)
        return None, None


def build_setup_guard_reply(items, shop_url=DEFAULT_SHOP_WHATSAPP, query="", history=None):
    """رد مباشر موثق من الشيت لطلب «جهّز لي الحوض»."""
    reply, _plan = build_setup_guard(
        items, shop_url=shop_url, query=query, history=history
    )
    return reply


def get_unclassified_aquarium_report(items, limit=6):
    """تقرير أصناف قسم لوازم الأسماك التي لم يُتعرف على نوعها الدقيق."""
    try:
        return _setup_builder_module().format_unclassified_aquarium_report(
            items, limit=limit
        )
    except Exception:
        return ""


def _care_companion_module():
    """استيراد وحدة رفيق الرعاية محلياً (كما في بناء التجهيزة)."""
    import care_companion
    return care_companion


def build_care_guard(items, shop_url=DEFAULT_SHOP_WHATSAPP, query="", history=None):
    """إرجاع (الرد، خطة رفيق الرعاية) إن كانت الرسالة عن رعاية بعد الشراء، وإلا (None, None)."""
    try:
        cc = _care_companion_module()
        return cc.build_care_reply(items, query=query, history=history, shop_url=shop_url)
    except Exception as exc:
        logging.warning("Care companion guard skipped: %s", type(exc).__name__)
        return None, None


def build_care_guard_reply(items, shop_url=DEFAULT_SHOP_WHATSAPP, query="", history=None):
    """رد مباشر موثق لطلب «رفيق الرعاية بعد الشراء»."""
    reply, _plan = build_care_guard(
        items, shop_url=shop_url, query=query, history=history
    )
    return reply


# ==========================================
# حارس الطيور الحية (بيع طيور الزينة الحية من الشيت)
# ==========================================

def is_live_bird_category(category):
    """هل هذا القسم يعني طيور زينة حية (مثل: طيور زينة حية)؟"""
    c = normalize_arabic(str(category or "")).strip()
    if not c or is_food_category(category):
        return False
    non_live_terms = (
        "لوازم", "معدات", "ادوات", "مستلزمات", "اكسسوارات", "نظافه", "عنايه",
        "علاج", "رمل", "نبات", "قفص", "اقفاص", "بيض", "اعشاش",
    )
    if any(term in c for term in non_live_terms):
        return False
    return any(term in c for term in ("طيور", "طير"))


def is_live_bird_item(item):
    """هل هذا السجل صنف طيور زينة حية متوفر في المخزون؟"""
    if not isinstance(item, dict):
        return False
    if not item.get("available"):
        return False
    return is_live_bird_category(item.get("category", ""))


def collect_live_birds(items):
    """استخراج طيور الزينة الحية المتوفرة من قائمة المخزون."""
    return [it for it in (items or []) if is_live_bird_item(it)]


LIVE_BIRD_SPECIES_TERMS = tuple(
    normalize_arabic(term)
    for term in (
        "بادجي", "بدجي", "كوكتيل", "كناري", "ببغاء", "بغبغان", "دره",
        "روز", "فيشر", "حب مجنون", "زيبرا", "فينش", "عصفور", "عصافير",
        "حسون", "كروان", "بلبل", "طير", "طائر", "طيور",
        "bird", "birds", "budgie", "budgerigar", "cockatiel", "canary",
        "parrot", "parakeet", "lovebird", "finch",
    )
)

# ألفاظ تدل على أن السؤال عن رعاية/مرض/تفريخ/غذاء/معدات وليس عن توفر طيور حية للبيع.
LIVE_BIRD_NON_SALE_TERMS = tuple(
    normalize_arabic(term)
    for term in (
        "مرض", "امراض", "مريض", "مريضه", "علاج", "دواء", "ادويه", "جرعه",
        "اعراض", "تشخيص", "مش بياكل", "مش بتاكل", "لا ياكل", "لا تاكل",
        "ما ياكل", "ما تاكل", "بياكل", "بتاكل", "ياكل", "تاكل",
        "فقدان الشهيه", "رفض الاكل", "قيء", "ترجيع", "اسهال", "امساك",
        "تساقط", "تساقط الريش", "ريش", "تنفس", "عطس", "عطاس", "كحه",
        "كحة", "برد", "تزاوج", "تفريخ", "بيض", "عش", "اعشاش", "حضانه",
        "قفص", "اقفاص", "نظافه", "تنظيف", "استحمام", "حمام", "ماء",
        "مياه", "ميه", "شرب", "كيف", "ازاي", "طريقه", "رعايه", "اعتني",
        "اعتناء", "تربيه", "مبتدئ", "ينفع", "يوضع", "حراره", "درجه",
        "اضاءه", "اضاء", "ضوء", "شمس", "نوم", "صوت", "كلام", "تعليم",
        "تدريب", "يفهم", "خوف", "وحده", "وحيد", "مساحه", "حجم", "مقاس",
        "خشب", "بلاستيك", "سلك", "اكل", "طعام", "اطعمه", "غذاء", "علف",
        "دراي", "بذور", "فيتامين", "كالسيوم", "حبار", "سيبيا", "وجبه",
        "مطهر", "تطعيم", "تحصين", "خرم", "ثقب", "انف", "منقار", "عيان", "عيانه",
    )
)


def _bird_item_match_forms(item):
    text = " ".join(
        str(item.get(key) or "")
        for key in ("product", "aliases", "specs", "notes")
    )
    forms = set()
    for token in normalize_arabic(text).split():
        if len(token) < 2:
            continue
        forms.update(token_forms(token))
    return forms


def is_live_bird_intent(text):
    """كشف أسئلة توفر/بيع طيور الزينة الحية دون أسئلة الرعاية أو الطعام أو المعدات."""
    norm = normalize_arabic(text or "")
    if not norm:
        return False

    token_forms_set = _arabic_token_forms(norm)
    bird_signal = (
        any(term in norm for term in ("طير", "طيور", "bird", "birds"))
        or bool(token_forms_set & set(LIVE_BIRD_SPECIES_TERMS))
    )
    if not bird_signal:
        return False

    if _norm_text_has_term(norm, LIVE_BIRD_NON_SALE_TERMS):
        return False
    if is_food_query_intent(text):
        return False
    return True


def build_live_bird_reply(items, shop_url=DEFAULT_SHOP_WHATSAPP, query="", history=None):
    """بناء رد حاسم عن طيور الزينة الحية من المخزون دون أي نفي للبيع."""
    items = items or []
    link = _shop_whatsapp_link(shop_url)
    live = collect_live_birds(items)
    prefix = _welcome_prefix(history, "🦜")

    if not live:
        if not items:
            return (
                f"{prefix}"
                "المحل متخصص في بيع طيور الزينة الحية، لكن قائمة المخزون والأسعار "
                "غير متاحة الآن للتأكد من المتوفر اليوم.\n"
                "يمكنك التأكد فوراً من التوفر الحالي عبر الإدارة:\n"
                f"{link}"
            )
        return (
            f"{prefix}"
            "المحل متخصص في بيع طيور الزينة الحية، ولا توجد حالياً أصناف طيور حية "
            "مسجلة بحالة «متوفر» في جدول المخزون.\n"
            "توقف الجدول لا يعني عدم بيع الطيور، والتوفر يتغير يومياً؛ "
            "يمكنك تأكيد المتاح الآن عبر الإدارة:\n"
            f"{link}"
        )

    query_forms = _fish_query_forms(query)
    if not query_forms and history:
        query_forms = _history_specific_query_forms(
            history, intent_check=is_live_bird_intent
        )
    matched = []
    if query_forms:
        for it in live:
            if query_forms & _bird_item_match_forms(it):
                matched.append(it)

    if matched:
        header = "طيور الزينة الحية المتوفرة المطابقة لطلبك:"
        shown = matched
    elif query_forms:
        header = (
            "لم أجد صنفاً مطابقاً تماماً لطلبك ضمن طيور الزينة الحية المتوفرة حالياً، "
            "وهذه الطيور الحية المتوفرة الآن:"
        )
        shown = live
    else:
        header = "طيور الزينة الحية المتوفرة حالياً:"
        shown = live

    lines = [f"{prefix}{header}"]
    for item in shown[:50]:
        product = str(item.get("product") or "").strip() or "طائر زينة"
        lines.append(
            f"▫️ *{product}* — السعر: *{format_item_price(item)}* — متوفر"
        )
    lines.append(f"\nللحجز والاستفسار المباشر:\n{link}")
    return "\n".join(lines)


# ==========================================
# حارس الحيوانات غير المباعة حية (قطط للتبني فقط، والكلاب/السلاحف/الأرانب/القوارض لا تُباع)
# ==========================================

_NO_SALE_ANIMAL_TYPES = frozenset({"cat", "dog", "turtle", "rabbit", "rodent"})

_NO_SALE_ANIMAL_CUE_FORMS = frozenset(
    form
    for term in (
        "للبيع", "بيع", "تبيع", "بتبيع", "تبيعوا", "بتبيعوا",
        "تبيعون", "بتبيعون", "نبيع", "بنبيع", "شراء", "اشتري",
        "سعر", "اسعار", "بكام", "بكم", "ثمن",
        "متوفر", "متوفره", "متاح", "موجود", "توفر",
        "عندكم", "عندك", "للتبني", "لتبني", "التبني", "تبني",
        "adopt", "adoption", "buy", "sale", "sell", "price",
    )
    for form in token_forms(term)
)

_NO_SALE_ANIMAL_EXCLUDE_TERMS = tuple(
    normalize_arabic(term)
    for term in (
        "مش بياكل", "مش بتاكل", "لا ياكل", "لا تاكل", "ما ياكل", "ما تاكل",
        "بياكل", "بتاكل", "ياكل", "تاكل", "فقدان الشهيه", "امتناع",
        "علاج", "مرض", "امراض", "مريض", "اعراض", "تشخيص", "تسمم", "سميه",
        "اسهال", "قيء", "ترجيع", "امساك",
        "طعام", "اطعمه", "غذاء", "علف", "دراي", "رمل", "ليتر بوكس",
        "تطعيم", "تطعيمات", "مطاعيم", "تحصين", "مطهر",
        "رعايه", "اعتني", "اعتناء", "تربيه", "كيف", "ازاي", "طريقه",
        "خطوات", "نصائح", "معلومات", "صور", "صوره",
        "حكه", "براغيث", "قراد", "ديدان", "بول", "تبول", "اسنان",
        "تسوس", "حوامل", "ولاده", "رضاعه", "يسخن", "الشياع",
        "تعيش", "يعيش", "بتعيش", "بيعيش", "بتخاف", "بيخاف",
        "بتحب", "بيحب", "بتشرب", "بيشرب", "بتنام", "بينام", "بتلعب", "بيلعب",
        "درجه", "حراره", "تسريب", "صوت", "عمر", "سنه", "سن", "وزن", "حجم",
    )
)


def is_no_sale_animal_intent(text):
    """كشف أسئلة بيع/تبني القطط أو بيع الكلاب/السلاحف/الأرانب/القوارض."""
    norm = normalize_arabic(text or "")
    if not norm:
        return False
    types = detect_animal_types(norm) & _NO_SALE_ANIMAL_TYPES
    if not types:
        return False
    if is_food_query_intent(text):
        return False
    # سؤال عن منتج محدد (شامبو/قفص/رمل...) ليس سؤال بيع حيوان حي.
    scope = resolve_catalog_scope(text)
    if scope is not None and scope.facets:
        return False
    forms = _arabic_token_forms(norm)
    if not (forms & _NO_SALE_ANIMAL_CUE_FORMS):
        return False
    if _norm_text_has_term(norm, _NO_SALE_ANIMAL_EXCLUDE_TERMS):
        return False
    return True


def build_no_sale_animal_reply(items=None, shop_url=DEFAULT_SHOP_WHATSAPP, query="", history=None):
    """رد موحد يوضح سياسة البيع الحي: القطط للتبني فقط وبقية الأنواع لا تُباع حية."""
    link = _shop_whatsapp_link(shop_url)
    types = detect_animal_types(query or "")
    prefix = _welcome_prefix(history)
    lines = [
        f"{prefix}- البيع الحي في المحل مقتصر على أسماك الزينة وطيور الزينة حسب قائمة المخزون.",
    ]
    if "cat" in types:
        lines.append(
            "- *القطط:* للتبني فقط وليست للبيع؛ التبني يكون مع الرعاية الكاملة "
            "للحيوان، وتوفر القطط للتبني وشروطه تؤكدهما الإدارة."
        )
    others = [t for t in ("dog", "turtle", "rabbit", "rodent") if t in types]
    if others:
        labels = "، ".join(ANIMAL_TYPE_LABELS[t] for t in others)
        lines.append(
            f"- *{labels}:* لا تُباع حية في المحل؛ نوفر معلومات الرعاية الكاملة "
            "مجاناً، ونعرض أطعمة ومستلزمات هذه الأنواع المتوفرة في قائمة المخزون فقط."
        )
    lines.append("للتفاصيل أو الاستفسار المباشر:")
    lines.append(link)
    return "\n".join(lines)


def parse_inventory_csv(csv_text, today=None, skip_invalid_expiry=False):
    """تحويل محتوى CSV الخاص بالمخزون إلى قائمة أصناف منظمة.

    الحقول الأساسية المتوقعة في الشيت:
    المنتج، القسم، السعر، التوفر، ملاحظات، تاريخ الانتهاء، عدد الطلبات،
    رابط الصورة، مواصفات الغلاف، أسماء بديلة.
    """
    if not csv_text:
        return []

    if today is None:
        today = get_egypt_today()

    try:
        reader = csv.DictReader(io.StringIO(csv_text))
    except Exception:
        return []

    items = []

    for idx, row in enumerate(reader):
        if not row:
            continue

        clean = {}
        for k, v in row.items():
            if k is None:
                continue
            clean[_norm_header_key(k)] = (v or "").strip()

        product = clean.get(_norm_header_key("المنتج"), "").strip()
        if not product:
            continue

        expiry_text = clean.get(_norm_header_key("تاريخ الانتهاء"), "")
        exp_date = None
        if expiry_text:
            try:
                exp_date = parse_expiry_date(expiry_text)
            except (ValueError, TypeError):
                if skip_invalid_expiry:
                    continue
                logging.getLogger(__name__).warning(
                    "Invalid expiry date %r for product %r; keeping item without expiry.",
                    expiry_text,
                    product,
                )
                exp_date = None
            if exp_date is not None and exp_date < today:
                continue

        category = clean.get(_norm_header_key("القسم")) or "عام"
        raw_price = clean.get(_norm_header_key("السعر"), "")
        price_num = parse_price(raw_price)

        status = clean.get(_norm_header_key("التوفر"), "").strip() or "غير محدد"
        norm_status = normalize_arabic(status)
        is_unavailable = any(term in norm_status for term in _UNAVAILABLE_TERMS)
        is_available = (
            any(term in norm_status for term in _AVAILABLE_TERMS)
            and not is_unavailable
        )

        url_header_urls = []
        preview_header_urls = []
        for key, value in clean.items():
            if not value:
                continue
            if _INVENTORY_URL_HEADER_RE.match(key):
                url_header_urls.extend(extract_product_image_urls(value))
            elif _INVENTORY_PREVIEW_HEADER_RE.match(key):
                preview_header_urls.extend(extract_product_image_urls(value))
        image_urls = []
        source_urls = url_header_urls or preview_header_urls
        for url in source_urls:
            if url not in image_urls:
                image_urls.append(url)

        items.append(
            {
                "id": f"item_{idx}",
                "product": product,
                "category": category,
                "raw_price": raw_price,
                "price": price_num,
                "status": status,
                "available": is_available,
                "notes": clean.get(_norm_header_key("ملاحظات"), ""),
                "expiry": exp_date.strftime("%Y-%m-%d") if exp_date else "",
                "orders": parse_int(clean.get(_norm_header_key("عدد الطلبات"), "0")),
                "image": image_urls[0] if image_urls else "",
                "images": image_urls,
                "specs": clean.get(_norm_header_key("مواصفات الغلاف"), ""),
                "aliases": clean.get(_norm_header_key("أسماء بديلة"), ""),
                "features": clean.get(_norm_header_key("مميزات"), ""),
                "benefits": clean.get(_norm_header_key("فوائد"), ""),
                "suitable_for": clean.get(_norm_header_key("يناسب"), ""),
                "limits": clean.get(_norm_header_key("حدود وتنبيهات"), ""),
                "info_source": clean.get(_norm_header_key("مصدر المعلومات"), ""),
                "review_status": clean.get(_norm_header_key("حالة المراجعة"), ""),
                "reviewed_at": clean.get(_norm_header_key("تاريخ المراجعة"), ""),
            }
        )

    return items


def normalize_product_image_url(url):
    """إرجاع رابط صورة مباشر صالح للاستخدام، مع تحويل روابط Google Drive إلى رابط مباشر."""
    value = str(url or "").strip()
    if not value:
        return ""
    if value.startswith("="):
        match = (
            re.search(r'IMAGE\s*\(\s*["\']([^"\']+)["\']', value, re.IGNORECASE)
            or re.search(r'HYPERLINK\s*\(\s*["\']([^"\']+)["\']', value, re.IGNORECASE)
        )
        if not match:
            return ""
        value = match.group(1).strip()
    if not re.match(r"^https?://\S+$", value, re.IGNORECASE):
        return ""
    lower = value.lower()
    if (
        "drive.google.com" in lower
        or "drive.usercontent.google.com" in lower
        or "docs.google.com" in lower
        or "googleusercontent.com" in lower
    ):
        drive_id = (
            re.search(r"/file/d/([a-zA-Z0-9_-]{20,})", value)
            or re.search(r"/d/([a-zA-Z0-9_-]{20,})", value)
            or re.search(r"[?&]id=([a-zA-Z0-9_-]{20,})", value)
        )
        if drive_id:
            return f"https://lh3.googleusercontent.com/d/{drive_id.group(1)}"
    return value


# ==========================================
# صور المنتجات المتعددة
# ==========================================

MAX_PRODUCT_IMAGE_COLUMNS = 3
MAX_PRODUCT_IMAGES_PER_SEND = 3
PRODUCT_IMAGE_SEND_BUDGET_SECONDS = 25.0

_PRODUCT_IMAGE_FORMULA_URL_RE = re.compile(
    r"(?:IMAGE|HYPERLINK)\s*\(\s*[\"']([^\"']+)[\"'][^)]*\)",
    re.IGNORECASE,
)
_PRODUCT_IMAGE_SEPARATOR_RE = re.compile(r"[\s,،;؛|]+")


def extract_product_image_urls(value):
    """استخراج روابط الصور الصالحة من قيمة خلية قد تحتوي رابطاً أو عدة روابط/صيغ."""
    if isinstance(value, (list, tuple, set)):
        urls = []
        for entry in value:
            for url in extract_product_image_urls(entry):
                if url not in urls:
                    urls.append(url)
        return urls
    text = str(value or "").strip()
    if not text:
        return []

    urls = []

    def add(raw_url):
        normalized = normalize_product_image_url(raw_url)
        if normalized and normalized not in urls:
            urls.append(normalized)

    position = 0
    for match in _PRODUCT_IMAGE_FORMULA_URL_RE.finditer(text):
        for token in _PRODUCT_IMAGE_SEPARATOR_RE.split(text[position:match.start()]):
            if token:
                add(token)
        add(match.group(1))
        position = match.end()
    for token in _PRODUCT_IMAGE_SEPARATOR_RE.split(text[position:]):
        if token:
            add(token)
    return urls


def get_item_image_urls(item):
    """إرجاع روابط صور المنتج (قائمة) سواء جاءت من حقل images أو image."""
    if not isinstance(item, dict):
        return []
    urls = []
    raw_images = item.get("images")
    if isinstance(raw_images, (list, tuple)):
        for entry in raw_images:
            for url in extract_product_image_urls(entry):
                if url not in urls:
                    urls.append(url)
    if not urls:
        for url in extract_product_image_urls(item.get("image")):
            if url not in urls:
                urls.append(url)
    return urls


_INVENTORY_URL_HEADER_RE = re.compile(r"^رابط\s+(?:ال)?صور[ةه]?(?:\s*\d+)?$")
_INVENTORY_PREVIEW_HEADER_RE = re.compile(r"^صور[ةه]?\s+المنتج(?:\s*\d+)?$")


# كلمات لا تحدد المنتج بمفردها في مطابقة صور المنتجات (أسئلة، طلبات صورة، كلمات عامة).
_IMAGE_MATCH_IGNORED_WORDS = frozenset(
    normalize_arabic(w)
    for w in (
        "في", "من", "على", "عن", "الى", "او", "و", "ف", "ثم", "مع",
        "عند", "عندي", "عندك", "عندكم", "فيه", "فيها", "هل", "ايه",
        "اي", "ما", "ماذا", "بكام", "بكم", "كام", "كم", "سعر", "اسعار",
        "ثمن", "سعرها", "سعره", "متوفر", "متوفره", "موجود", "متاح",
        "توفر", "للبيع", "بيع", "تبيع", "بتبيع", "عايز", "عايزه",
        "اريد", "ممكن", "لو", "سمحت", "فضلك", "ال", "هو", "هي", "ده",
        "دي", "دا", "دول", "كده", "كدا", "اللي", "الي", "ينفع",
        "ازاي", "كيف", "ليه", "لماذا", "امتى", "متى", "اين", "تاني",
        "تانى", "برضه", "بردو", "طيب", "طب", "تمام", "كمان", "بس",
        "عشان", "علشان", "النهارده", "دلوقتي", "the", "a", "an", "is",
        "are", "to", "of", "for", "and", "or", "in", "on", "with",
        "how", "what", "price", "available", "buy", "please",
        "صوره", "صور", "صورتها", "صورته", "ابعت", "ابعتها", "ابعته",
        "ابعتهالي", "ابعتلي", "ارسل", "ارسلها", "وريني", "ورينيها",
        "شكلها", "شكله", "شوفها", "شوفه", "اشوفها", "اشوفه", "اعرضها",
        "هاتها", "هاتيها", "photo", "picture", "image", "img",
    )
)

# كلمات عامة (نوع/قسم/وحدة) تُحتسب بوزن أقل ولا تكفي وحدها لمطابقة منتج.
_IMAGE_MATCH_WEAK_WORDS = frozenset(
    normalize_arabic(w)
    for w in (
        "سمك", "سمكه", "اسماك", "زينه", "فيش", "fish",
        "طعام", "اطعمة", "غذاء", "علف", "اكل", "دراي", "معلبات", "معلبه",
        "وجبه", "وجبات", "قطط", "قطه", "قط", "كلاب", "كلب", "طيور", "طير",
        "عصافير", "نبات", "نباتات", "شتله", "شتلات", "بذور", "صبار", "كاكتوس",
        "مل", "لتر", "سم", "مم", "ك", "كجم", "كيلو", "جرام", "جم",
        "عدد", "حبه", "قطعه", "عبوه", "كيس", "علبه", "كبير", "صغير",
        "وسط", "لون", "الوان",
    )
)
_IMAGE_MATCH_IGNORED_FORMS = frozenset().union(
    *(token_forms(word) for word in _IMAGE_MATCH_IGNORED_WORDS)
)
_IMAGE_MATCH_WEAK_FORMS = frozenset().union(
    *(token_forms(word) for word in _IMAGE_MATCH_WEAK_WORDS)
) - _IMAGE_MATCH_IGNORED_FORMS


def _image_match_token_sets(text):
    """تقسيم كلمات النص إلى كلمات مميزة وكلمات عامة (بصيغ الجذر العربية)."""
    distinctive = set()
    weak = set()
    for token in normalize_arabic(text or "").split():
        if len(token) < 2 or token in _IMAGE_MATCH_IGNORED_WORDS:
            continue
        forms = token_forms(token) - _IMAGE_MATCH_IGNORED_FORMS
        if not forms:
            continue
        if token.isdigit() or (forms & _IMAGE_MATCH_WEAK_FORMS):
            weak.update(forms)
        else:
            distinctive.update(forms)
    return distinctive, weak


def find_matching_inventory_items(query, items, limit=1, only_available=True):
    """إرجاع الأصناف الأكثر تطابقاً مع سؤال العميل (لاستخدام صور المنتجات)."""
    if not query or not items:
        return []
    q_norm = normalize_arabic(query)
    if not q_norm:
        return []
    q_distinct, q_weak = _image_match_token_sets(query)
    if not q_distinct and not q_weak:
        return []
    q_raw_tokens = [
        tok
        for tok in q_norm.split()
        if len(tok) >= 2 and tok not in _IMAGE_MATCH_IGNORED_WORDS
    ]
    scope = resolve_catalog_scope(query)
    scope_allowed_ids = None
    if (
        scope is not None
        and scope.facets
        and not scope.is_advice
        and not scope.general_catalog
    ):
        scope_allowed_ids = {
            id(it) for it in select_items_for_scope(items, scope, query)
        }
    scored = []

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        if scope_allowed_ids is not None and id(item) not in scope_allowed_ids:
            continue
        product = str(item.get("product") or "").strip()
        if not product:
            continue
        if only_available and not item.get("available"):
            continue
        if not get_item_image_urls(item):
            continue

        product_norm = normalize_arabic(product)
        aliases_raw = str(item.get("aliases") or "")
        item_distinct, item_weak = _image_match_token_sets(
            product + " " + aliases_raw
        )
        score = 0.0

        if product_norm and len(product_norm) >= 3 and product_norm in q_norm:
            score += 24.0
        elif (
            product_norm
            and len(q_norm) >= 4
            and q_norm in product_norm
            and (q_distinct or len(q_raw_tokens) >= 2)
        ):
            score += 12.0

        for alias in re.split(r"[,،;؛/\n]+", aliases_raw):
            alias_norm = normalize_arabic(alias.strip())
            if alias_norm and len(alias_norm) >= 3 and alias_norm in q_norm:
                score = max(score, 20.0)

        if q_distinct and item_distinct:
            overlap = q_distinct & item_distinct
            if overlap:
                score += min(len(overlap), 4) * 6.0
        if q_weak and item_weak:
            weak_overlap = q_weak & item_weak
            if weak_overlap:
                score += min(len(weak_overlap), 3) * 3.0

        if score > 0:
            scored.append((score, idx, item))

    if not scored:
        return []
    scored.sort(key=lambda entry: (-entry[0], entry[1]))
    top_score = scored[0][0]
    if top_score < 5.0:
        return []

    results = []
    max_items = max(1, int(limit))
    for score, _, item in scored:
        if len(results) >= max_items:
            break
        if score < max(5.0, top_score * 0.65):
            break
        results.append(item)
    return results


_PRODUCT_IMAGE_REQUEST_CUES = tuple(
    normalize_arabic(cue)
    for cue in (
        "صورة", "صوره", "صور", "صورتها", "صورته", "صوره المنتج",
        "ابعت", "ابعتها", "ابعته", "ابعتهالي", "ابعتلي", "ارسل", "ارسلها",
        "وريني", "ورينيها", "ورينيه", "شكلها", "شكله", "شوفها", "شوفه",
        "اشوفها", "اشوفه", "اعرضها", "هاتها", "هات الصوره", "هات صورة",
        "نفسي اشوف", "عايز اشوف", "عايزه اشوف",
        "photo", "picture", "image",
    )
)

# أفعال/عبارات طلب الصورة الصريحة (بعضها يشير للصورة بدون ذكر كلمة «صورة»).
_PRODUCT_IMAGE_IMPLICIT_PHRASES = tuple(
    normalize_arabic(cue)
    for cue in (
        "ابعتها", "ابعته", "ابعتهالي", "ابعتها لي", "ابعتليها",
        "ارسلها", "ارسلها لي", "وريني", "ورينيها", "ورينيه",
        "اشوفها", "اشوفه", "شوفها", "شوفه", "هاتها", "هاتيها", "اعرضها",
    )
)

_PRODUCT_IMAGE_WORDS = frozenset(
    normalize_arabic(word)
    for word in (
        "صورة", "صوره", "صور", "صورتها", "صورته", "صوره المنتج",
        "شكلها", "شكله", "photo", "picture", "image", "img",
    )
)
_PRODUCT_IMAGE_WORD_FORMS = frozenset().union(
    *(token_forms(word) for word in _PRODUCT_IMAGE_WORDS)
)

# سياقات تشخيص/فحص صورة مرفقة من العميل وليست طلباً لإرسال صورة منتج.
_PRODUCT_IMAGE_DIAGNOSIS_CUES = tuple(
    normalize_arabic(cue)
    for cue in (
        "افحص", "شخص", "تشخيص", "اعراض", "علاج", "مريض", "مرض",
        "المشكله", "فيها ايه", "ايه ده", "ما نوع", "نوع السمكه",
        "نوع السمك", "السمكه دي", "الطيور دي", "قطتي", "سمكتي",
        "بعتلك", "ارسلتلك", "ارسلت", "مرفقه", "المرفقه",
        "الصوره دي", "هذه الصوره", "دي صوره",
    )
)

_PRODUCT_IMAGE_REQUEST_VERBS = tuple(
    normalize_arabic(cue)
    for cue in (
        "ابعت", "ارسل", "تبعت", "ترسل", "وريني", "عايز", "عايزه", "ممكن",
        "فين", "هات", "اعرض", "اشوف", "شوف", "نفسي", "لو سمحت",
        "send", "show", "want", "please", "see", "where",
    )
)


def _has_product_image_word(norm_text):
    for token in (norm_text or "").split():
        if token_forms(token) & _PRODUCT_IMAGE_WORD_FORMS:
            return True
    return False


def is_product_image_request(text):
    """هل يطلب العميل صورة المنتج أو يشير إليها (مثل: ابعت الصورة / عايز صورتها)؟"""
    norm = normalize_arabic(text or "")
    if not norm:
        return False
    if norm in ("ابعت", "ابعتلي", "ارسل", "ارسللي") and len(norm.split()) == 1:
        return True
    if any(cue in norm for cue in _PRODUCT_IMAGE_DIAGNOSIS_CUES):
        return False
    if any(phrase in norm for phrase in _PRODUCT_IMAGE_IMPLICIT_PHRASES):
        return True
    if not _has_product_image_word(norm):
        return False
    if any(word in norm for word in ("send", "show", "want", "please", "see", "where")):
        return True
    if any(verb in norm for verb in _PRODUCT_IMAGE_REQUEST_VERBS):
        return True
    # رسالة قصيرة تقتصر على الإشارة للصورة مثل «الصورة» أو «صورتها» أو «طيب الصورة».
    tokens = [tok for tok in norm.split() if len(tok) >= 2]
    return len(tokens) <= 5


_PRODUCT_MORE_IMAGE_CUES = tuple(
    dict.fromkeys(
        normalize_arabic(cue)
        for cue in (
            "صور تانية", "صور تانيه", "صور تاني", "صور تانين", "صور تانيين",
            "صور ثانية", "صور اكتر", "صور أكتر", "صور كتير", "صور إضافية",
            "صور اضافية", "صور أخرى", "صور اخري", "صور جديدة", "صور جديده",
            "باقي الصور", "باقى الصور", "بقية الصور", "بقيه الصور",
            "كل الصور", "جميع الصور", "المزيد من الصور",
            "وريني الباقي", "وريني باقي", "ابعت الباقي", "ابعتلي الباقي",
            "ارسل الباقي", "هات الباقي", "عايز الباقي", "عايزه الباقي",
            "وريني صور تانية", "وريني صور تانيه",
            "more photos", "more pictures", "more images", "other photos",
            "other pictures", "all photos", "all images", "another photo",
        )
    )
)

_PRODUCT_MORE_IMAGE_WORDS = frozenset(
    normalize_arabic(word)
    for word in (
        "تاني", "تانيه", "تانيين", "تانى", "اكتر", "أكتر", "اضافي",
        "اضافيه", "إضافي", "إضافية", "باقي", "باقى", "بقيه", "بقية",
        "كل", "جميع", "غيرها", "غيرهم", "جديده", "جديد", "more", "other",
        "another", "extra", "all", "next",
    )
)


def is_more_product_images_request(text):
    """هل يطلب العميل صوراً إضافية أو باقي صور المنتج (مثل: «صور تانية» / «باقي الصور»)؟"""
    norm = normalize_arabic(text or "")
    if not norm:
        return False
    if any(cue in norm for cue in _PRODUCT_IMAGE_DIAGNOSIS_CUES):
        return False
    if any(cue in norm for cue in _PRODUCT_MORE_IMAGE_CUES):
        return True
    if not _has_product_image_word(norm):
        return False
    return any(token in _PRODUCT_MORE_IMAGE_WORDS for token in norm.split())


def _history_texts(history, roles, max_messages=24):
    """استخراج نصوص الرسائل الحديثة من سجل المحادثة (الأحدث أولاً)."""
    if not history:
        return []
    try:
        messages = list(history)[-max_messages:]
    except TypeError:
        return []
    contents = []
    role_set = {str(r).strip().lower() for r in roles}
    for msg in reversed(messages):
        if isinstance(msg, dict):
            role = str(msg.get("role") or "").strip().lower()
            content = str(msg.get("content") or "").strip()
        elif isinstance(msg, str):
            role, content = "user", msg.strip()
        else:
            continue
        if role in role_set and content and not content.startswith("[صورة"):
            contents.append(content)
    return contents


def resolve_product_image_item(
    prompt,
    items,
    *,
    history=None,
    assistant_reply="",
    allow_reply_fallback=False,
    fallback_item=None,
    limit=1,
    only_available=True,
):
    """تحديد المنتج المطلوب إرسال صورته، مع دعم المتابعة (مثل: «ابعت الصورة»)."""
    if not items:
        return None
    # أسئلة التشخيص/العلاج (حتى لو ذُكر اسم سمكة أو طير) ليست طلب صورة منتج.
    prompt_norm = normalize_arabic(prompt or "")
    if any(cue in prompt_norm for cue in _PRODUCT_IMAGE_DIAGNOSIS_CUES):
        return None
    matches = find_matching_inventory_items(
        prompt, items, limit=limit, only_available=only_available
    )
    if matches:
        return matches[0]

    wants_image = (
        is_product_image_request(prompt)
        or is_more_product_images_request(prompt)
    )
    if not (wants_image or allow_reply_fallback):
        return None

    if wants_image:
        for content in _history_texts(history, ("user", "human")):
            matches = find_matching_inventory_items(
                content, items, limit=limit, only_available=only_available
            )
            if matches:
                return matches[0]

    assistant_texts = []
    if assistant_reply and (wants_image or allow_reply_fallback):
        assistant_texts.append(str(assistant_reply))
    if wants_image:
        assistant_texts.extend(
            _history_texts(history, ("assistant", "model", "bot"))
        )
    for content in assistant_texts:
        matches = find_matching_inventory_items(
            content, items, limit=2, only_available=only_available
        )
        if len(matches) == 1:
            return matches[0]

    # ذاكرة آخر منتج تم التعرف عليه لنفس المحادثة (مفيدة لو فُقد سجل Upstash
    # أو توزّعت الطلبات على أكثر من عملية Vercel/Render). نُحدّث بياناته من
    # النسخة الحالية للمخزون حتى لا نرسل صورة قديمة بعد تعديل الشيت أو حذفها.
    if wants_image and isinstance(fallback_item, dict):
        fallback_product = normalize_arabic(fallback_item.get("product") or "")
        current_match = None
        if fallback_product:
            for current in items:
                if not isinstance(current, dict):
                    continue
                if normalize_arabic(current.get("product") or "") == fallback_product:
                    current_match = current
                    break
        if current_match is not None:
            fallback_item = current_match
            if (
                (not only_available or fallback_item.get("available"))
                and get_item_image_urls(fallback_item)
            ):
                return fallback_item
    return None


def plan_product_image_send(
    prompt,
    items,
    *,
    history=None,
    assistant_reply="",
    fallback_item=None,
    first_batch_size=MAX_PRODUCT_IMAGES_PER_SEND,
    only_available=True,
):
    """تحديد المنتج والصور التي ستُرسل الآن في هذه الرسالة.

    - عند السؤال عن المنتج أو طلب «عايز الصورة»: أول 3 صور كحد أقصى.
    - عند طلب «صور تانية / باقي الصور»: الصور من رقم 4 فصاعداً (حتى 3 صور).
    - عند عدم وجود صور إضافية لطلب «صور تانية»: ترجع images فارغة مع more_requested=True.
    """
    item = resolve_product_image_item(
        prompt,
        items,
        history=history,
        assistant_reply=assistant_reply,
        fallback_item=fallback_item,
        only_available=only_available,
    )
    if not item:
        return None
    urls = get_item_image_urls(item)
    if not urls:
        return None

    try:
        batch_size = max(1, int(first_batch_size or MAX_PRODUCT_IMAGES_PER_SEND))
    except (TypeError, ValueError):
        batch_size = MAX_PRODUCT_IMAGES_PER_SEND

    more_requested = is_more_product_images_request(prompt)
    if more_requested:
        remaining = urls[batch_size:]
        return {
            "item": item,
            "images": remaining[:batch_size],
            "start_index": batch_size + 1,
            "total_images": len(urls),
            "more_requested": True,
            "all_images": urls,
        }
    return {
        "item": item,
        "images": urls[:batch_size],
        "start_index": 1,
        "total_images": len(urls),
        "more_requested": False,
        "all_images": urls,
    }


def build_product_image_messages(plan):
    """قائمة (رابط الصورة، التعليق) للإرسال من خطة plan_product_image_send."""
    if not isinstance(plan, dict):
        return []
    item = plan.get("item") or {}
    urls = list(plan.get("images") or [])
    if not urls:
        return []
    try:
        total = int(plan.get("total_images") or len(urls))
    except (TypeError, ValueError):
        total = len(urls)
    try:
        start = max(1, int(plan.get("start_index") or 1))
    except (TypeError, ValueError):
        start = 1
    messages = []
    for offset, url in enumerate(urls):
        caption = format_product_image_caption(
            item, index=start + offset, total=total
        )
        messages.append((url, caption))
    return messages


def format_product_image_caption(item, index=None, total=None):
    """تسمية مختصرة تُرفق مع صورة المنتج في واتساب مع ترقيم (1/3) عند تعدد الصور."""
    product = str((item or {}).get("product") or "").strip()
    price_text = format_item_price(item)
    status = str(
        (item or {}).get("status")
        or ("متوفر" if (item or {}).get("available") else "غير متوفر")
    ).strip()
    caption = f"{product} — {price_text} | {status}"
    if index is not None and total:
        try:
            index_int = max(1, int(index))
            total_int = max(index_int, int(total))
        except (TypeError, ValueError):
            return caption
        if total_int > 1:
            caption += f" ({index_int}/{total_int})"
    return caption


def _image_mime_from_bytes(data):
    if not data:
        return ""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return ""


def _product_image_candidate_urls(image_url):
    url = normalize_product_image_url(image_url)
    if not url:
        return []
    candidates = []

    def add(candidate):
        if candidate and candidate not in candidates:
            candidates.append(candidate)

    add(url)
    drive_id = ""
    match = re.search(r"googleusercontent\.com/d/([a-zA-Z0-9_-]{20,})", url)
    if match:
        drive_id = match.group(1)
    elif "drive.google.com" in url.lower() or "drive.usercontent.google.com" in url.lower():
        found = re.search(r"/d/([a-zA-Z0-9_-]{20,})", url) or re.search(
            r"[?&]id=([a-zA-Z0-9_-]{20,})", url
        )
        if found:
            drive_id = found.group(1)
    if drive_id:
        add(f"https://lh3.googleusercontent.com/d/{drive_id}")
        add(f"https://drive.google.com/thumbnail?id={drive_id}&sz=w1200")
        add(f"https://drive.google.com/uc?export=download&id={drive_id}")
    return candidates


def download_product_image(image_url, *, timeout=6.0, max_bytes=5 * 1024 * 1024):
    """تنزيل صورة المنتج والتحقق من أنها صورة فعلية (لرفعها كوسائط لواتساب)."""
    last_error = None
    for candidate in _product_image_candidate_urls(image_url):
        try:
            req = Request(
                candidate,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; SouqAlzinaBot/1.0)",
                    "Accept": "image/png,image/jpeg,image/*;q=0.8,*/*;q=0.5",
                },
            )
            with urlopen(req, timeout=timeout) as resp:
                data = resp.read(max_bytes + 1)
            if not data or len(data) > max_bytes:
                continue
            mime = _image_mime_from_bytes(data)
            if mime:
                return data, mime
        except Exception as exc:
            last_error = exc
            continue
    if last_error is not None:
        print(
            "WA_PRODUCT_IMAGE_DOWNLOAD_ERROR:",
            safe_error_summary(last_error),
            flush=True,
        )
    return None, None


def _http_error_detail(exc, limit=240):
    if not hasattr(exc, "read"):
        return ""
    try:
        return exc.read().decode("utf-8", errors="replace")[:limit]
    except Exception:
        return ""


def _build_multipart_form_data(field_name, filename, content_type, data, extra_fields=None):
    boundary = "----SouqAlzina" + uuid.uuid4().hex
    chunks = []
    for key, value in (extra_fields or {}).items():
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )
    safe_filename = re.sub(r"[^A-Za-z0-9._-]+", "_", filename or "image.jpg")
    chunks.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field_name}"; '
            f'filename="{safe_filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(data or b"")
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return boundary, b"".join(chunks)


def _graph_post_json(url, payload, access_token, timeout=10.0):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    if isinstance(data, dict) and data.get("error"):
        error_obj = data.get("error")
        message = ""
        if isinstance(error_obj, dict):
            message = str(error_obj.get("message") or "")
        raise RuntimeError(f"Graph API error: {message[:160]}")
    return data


def send_whatsapp_image_cloud(
    access_token,
    phone_number_id,
    to_number,
    image_url,
    caption="",
    *,
    api_version="v21.0",
    timeout=10.0,
    download_timeout=6.0,
):
    """إرسال صورة منتج عبر WhatsApp Cloud API.

    يفضّل تنزيل الصورة ورفعها كوسائط (media id) حتى لا يعتمد واتساب على جلب
    روابط Google Drive بنفسه، ثم يرجع لإرسال الرابط المباشر كخطة بديلة.
    """
    token = str(access_token or "").strip()
    phone_id = str(phone_number_id or "").strip()
    recipient = str(to_number or "").strip()
    link = normalize_product_image_url(image_url) or str(image_url or "").strip()
    if not token or not phone_id or not recipient or not link:
        return False
    if not link.startswith(("http://", "https://")):
        print("WA_IMAGE_SEND_ERROR: invalid image_url", flush=True)
        return False

    caption_clean = (caption or "").strip()[:1000]
    base_url = f"https://graph.facebook.com/{api_version}/{phone_id}"

    image_bytes, detected_mime = download_product_image(
        link, timeout=download_timeout
    )
    if image_bytes and detected_mime in ("image/jpeg", "image/png"):
        media_id = ""
        try:
            filename = (
                "product_image.jpg"
                if detected_mime == "image/jpeg"
                else "product_image.png"
            )
            boundary, body = _build_multipart_form_data(
                "file",
                filename,
                detected_mime,
                image_bytes,
                {"messaging_product": "whatsapp"},
            )
            req = Request(
                f"{base_url}/media",
                data=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                },
                method="POST",
            )
            with urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            media_data = json.loads(raw.decode("utf-8")) if raw else {}
            media_id = str(media_data.get("id") or "").strip()
            if not media_id:
                print("WA_IMAGE_MEDIA_UPLOAD_ERROR: missing media id", flush=True)
        except Exception as exc:
            print(
                "WA_IMAGE_MEDIA_UPLOAD_ERROR:",
                safe_error_summary(exc),
                _http_error_detail(exc),
                flush=True,
            )
            media_id = ""

        if media_id:
            image_payload = {"id": media_id}
            if caption_clean:
                image_payload["caption"] = caption_clean
            payload = {
                "messaging_product": "whatsapp",
                "to": recipient,
                "type": "image",
                "image": image_payload,
            }
            try:
                _graph_post_json(
                    f"{base_url}/messages", payload, token, timeout=timeout
                )
                print("WA_PRODUCT_IMAGE_SENT: media", flush=True)
                return True
            except Exception as exc:
                print(
                    "WA_IMAGE_SEND_ERROR:",
                    safe_error_summary(exc),
                    _http_error_detail(exc),
                    flush=True,
                )

    image_payload = {"link": link}
    if caption_clean:
        image_payload["caption"] = caption_clean
    payload = {
        "messaging_product": "whatsapp",
        "to": recipient,
        "type": "image",
        "image": image_payload,
    }
    try:
        _graph_post_json(f"{base_url}/messages", payload, token, timeout=timeout)
        print("WA_PRODUCT_IMAGE_SENT: link", flush=True)
        return True
    except Exception as exc:
        print(
            "WA_IMAGE_SEND_ERROR:",
            safe_error_summary(exc),
            _http_error_detail(exc),
            flush=True,
        )
        return False


def format_inventory_text(items, max_chars=60000):
    """تحويل قائمة الأصناف إلى نص مختصر يصلح لبرومبت الذكاء الاصطناعي."""
    lines = []

    for it in items or []:
        if not isinstance(it, dict):
            continue

        product = str(it.get("product") or "").strip()
        if not product:
            continue

        category = str(it.get("category") or "عام").strip()
        price = it.get("raw_price")
        if price in (None, ""):
            numeric = it.get("price")
            price = format_price(numeric) if numeric else ""
        price = str(price).strip() or "تواصل للسعر"

        status = it.get("status") or (
            "متوفر" if it.get("available", True) else "غير متوفر"
        )
        notes = str(it.get("notes") or "").strip()
        specs = str(it.get("specs") or "").strip()
        aliases = str(it.get("aliases") or "").strip()

        note_str = f" ({notes})" if notes else ""
        spec_str = f" [مواصفات: {specs[:80]}]" if specs else ""
        alias_str = f" [أسماء بديلة: {aliases[:120]}]" if aliases else ""
        info = get_product_info(it)
        info_parts = []
        if info.get("features"):
            info_parts.append(f"مميزات: {info['features'][:100]}")
        if info.get("benefits"):
            info_parts.append(f"فوائد: {info['benefits'][:100]}")
        if info.get("suitable_for"):
            info_parts.append(f"يناسب: {info['suitable_for'][:60]}")
        if info.get("limits"):
            info_parts.append(f"تنبيهات: {info['limits'][:90]}")
        info_str = f" [{'؛ '.join(info_parts)}]" if info_parts else ""
        image_urls = get_item_image_urls(it) if it.get("available") else []
        if len(image_urls) > 1:
            image_str = f" [صور متاحة: {len(image_urls)}]"
        elif image_urls:
            image_str = " [صورة متاحة]"
        else:
            image_str = ""

        lines.append(
            f"- [{category}] {product} | السعر: {price} ج | الحالة: {status}"
            f"{note_str}{spec_str}{info_str}{alias_str}{image_str}"
        )

    return "\n".join(lines)[:max_chars] or "لا توجد منتجات مسجلة حالياً."


# ==========================================
# اختيار نسخة مرشّحة من المخزون لموجّه النموذج
# ==========================================

INVENTORY_PROMPT_MAX_CHARS = 4500

_INVENTORY_PROMPT_STOPWORDS = frozenset(
    normalize_arabic(w)
    for w in (
        "في", "من", "على", "عن", "الى", "إلى", "او", "أو", "و", "ثم", "مع",
        "عند", "عندي", "عندك", "عندكم", "فيه", "فيها", "هل", "ايه", "إيه",
        "اي", "أي", "ما", "ماذا", "بكام", "بكم", "كام", "كم", "سعر", "اسعار",
        "أسعار", "متوفر", "متوفرة", "متوفره", "موجود", "متاح", "توفر",
        "للبيع", "بيع", "تبيع", "بتبيع", "عايز", "عايزه", "عايزة", "اريد",
        "أريد", "ممكن", "لو", "سمحت", "من فضلك", "ال", "هو", "هي", "ده", "دي",
        "دا", "دول", "كده", "كدا", "اللي", "الي", "ينفع", "ازاي", "إزاي",
        "كيف", "ليه", "لماذا", "امتى", "متى", "اين", "أين", "تاني", "تانى",
        "برضه", "بردو", "طيب", "طب", "تمام", "كمان", "بس", "عشان", "علشان",
        "النهارده", "دلوقتي", "the", "a", "an", "is", "are", "to", "of",
        "for", "and", "or", "in", "on", "with", "how", "what", "price",
        "available", "buy", "please",
    )
)

_INVENTORY_GENERAL_CATALOG_CUES = tuple(
    normalize_arabic(cue)
    for cue in (
        "عروض", "عرض", "المتاح", "قائمه", "قائمة", "كل المتوفر", "كل حاجه",
        "انواع", "اصناف", "منتجات", "اليوم", "الموجود", "متوفر اليوم",
    )
)

_INVENTORY_FOOD_TERMS = frozenset(
    normalize_arabic(term)
    for term in (
        "طعام", "اطعمة", "غذاء", "علف", "اكل", "دراي", "دراى", "كنز",
        "معلبات", "معلبه", "وجبه", "وجبات",
    )
)

_INVENTORY_PLANT_TERMS = frozenset(
    normalize_arabic(term)
    for term in (
        "نبات", "نباتات", "شتله", "شتلات", "بوتس", "صبار", "كاكتوس", "بذور",
    )
)


def _inventory_query_forms(text):
    forms = set()
    for token in normalize_arabic(text or "").split():
        if token in _INVENTORY_PROMPT_STOPWORDS or len(token) < 2:
            continue
        forms.update(token_forms(token))
    return forms


def _inventory_item_forms(item):
    text = " ".join(
        str(item.get(key) or "")
        for key in ("product", "aliases", "notes", "category", "specs")
    )
    forms = set()
    for token in normalize_arabic(text).split():
        if len(token) < 2:
            continue
        forms.update(token_forms(token))
    return forms


def _inventory_item_direct_score(item, query_norm):
    product_norm = normalize_arabic(item.get("product", ""))
    if product_norm and len(product_norm) >= 3 and product_norm in query_norm:
        return 12.0
    aliases_raw = str(item.get("aliases") or "")
    for alias in re.split(r"[,،;؛/\n]+", aliases_raw):
        alias_norm = normalize_arabic(alias.strip())
        if alias_norm and len(alias_norm) >= 3 and alias_norm in query_norm:
            return 10.0
    product_forms = _inventory_query_forms(item.get("product", ""))
    query_forms = _inventory_query_forms(query_norm)
    overlap = len(product_forms & query_forms)
    if overlap:
        return min(overlap * 4.0, 12.0)
    return 0.0


def _inventory_prompt_line(item, *, compact=False):
    product = " ".join(str(item.get("product") or "").split())[:180]
    category = " ".join(str(item.get("category") or "عام").split())[:60]
    status = " ".join(str(item.get("status") or ("متوفر" if item.get("available") else "غير متوفر")).split())[:60]
    price = format_item_price(item)
    info = get_product_info(item)
    base = f"- [{category}] {product} | السعر: {price} | الحالة: {status}"
    notes = " ".join(str(item.get("notes") or "").split())
    specs = " ".join(str(item.get("specs") or "").split())
    aliases = " ".join(str(item.get("aliases") or "").split())
    if compact:
        if specs:
            base += f" | مواصفات: {specs[:50]}"
        if info.get("features"):
            base += f" | مميزات: {info['features'][:60]}"
        elif info.get("benefits"):
            base += f" | فوائد: {info['benefits'][:60]}"
        return base
    if specs:
        base += f" | مواصفات: {specs[:120]}"
    if info.get("features"):
        base += f" | مميزات: {info['features'][:110]}"
    if info.get("benefits"):
        base += f" | فوائد: {info['benefits'][:110]}"
    if info.get("suitable_for"):
        base += f" | يناسب: {info['suitable_for'][:80]}"
    if info.get("limits"):
        base += f" | حدود وتنبيهات: {info['limits'][:100]}"
    if info.get("info_source"):
        base += f" | مصدر: {info['info_source'][:60]}"
    if notes:
        base += f" | ملاحظات: {notes[:110]}"
    if aliases:
        base += f" | أسماء بديلة: {aliases[:100]}"
    if item.get("available"):
        image_count = len(get_item_image_urls(item))
        if image_count > 1:
            base += f" | صور متاحة: {image_count}"
        elif image_count == 1:
            base += " | صورة متاحة"
    return base


def _inventory_fill_rank(index, item):
    category = normalize_arabic(item.get("category", ""))
    if is_live_fish_category(category):
        category_rank = 0
    elif is_live_bird_category(category):
        category_rank = 1
    elif is_food_category(category):
        category_rank = 2
    elif any(term in category for term in ("نبات", "شتله", "شتلات", "بذور")):
        category_rank = 3
    else:
        category_rank = 4
    available_rank = 0 if item.get("available") else 1
    return (available_rank, category_rank, index)


def _truncate_prompt_text(text, max_chars):
    if len(text) > max_chars:
        return text[: max_chars - 1].rstrip() + "…"
    return text


def _build_scoped_prompt_inventory_text(valid_items, scope, query, max_chars):
    """نسخة المخزون لسؤال محدد النطاق: لا تُملأ من خارج النطاق إطلاقاً."""
    total = len(valid_items)
    label = describe_catalog_scope(scope)

    if scope.needs_animal_clarification:
        result = (
            f"نطاق الطلب: {label} — نوع الحيوان غير محدد.\n"
            f"إجمالي الأصناف المسجلة: {total} — المعروض في النسخة المرشّحة: 0.\n"
            "[تعليمات إلزامية: لم يحدد العميل نوع الحيوان المرتبط بالطلب. "
            "اسأله أولاً عن نوع الحيوان (الأسماك، القطط، الكلاب، الطيور...) "
            "قبل عرض أي أصناف، ولا تذكر أصناف نوع معين قبل أن يحدده.]"
        )
        return _truncate_prompt_text(result, max_chars)

    items_only = [item for _idx, item in valid_items]
    scoped_objs = select_items_for_scope(items_only, scope, query)
    idx_by_id = {id(item): idx for idx, item in valid_items}
    scoped_pairs = []
    seen_idx = set()
    for item in scoped_objs:
        idx = idx_by_id.get(id(item))
        if idx is None or idx in seen_idx:
            continue
        seen_idx.add(idx)
        scoped_pairs.append((idx, item))

    scope_line = f"نطاق الطلب: {label} — قيد إلزامي."
    if not scoped_pairs:
        result = (
            f"نطاق الطلب: {label} — قيد إلزامي.\n"
            f"إجمالي الأصناف المسجلة: {total} — لا توجد أصناف مطابقة داخل هذا النطاق.\n"
            f"[تعليمات إلزامية: لا تعرض أي صنف من خارج نطاق «{label}» ولو اشترك "
            "في كلمة مع الطلب، وقل للعميل بوضوح إنه لا يوجد صنف مسجل مطابق "
            "لهذا النطاق في قائمة المخزون الحالية.]"
        )
        return _truncate_prompt_text(result, max_chars)

    notice = (
        f"[قيد إلزامي: اعرض فقط الأصناف المذكورة في القائمة داخل نطاق «{label}» "
        "ولا تذكر أي صنف من خارج هذا النطاق ولو اشترك في كلمة مع الطلب. "
        "الأصناف غير المتوفرة داخل النطاق مذكورة بحالتها ولا تُستبدل "
        "بأصناف من أقسام أخرى.]"
    )
    summary_reserve = 100
    notice_reserve = len(notice) + 4
    scope_reserve = len(scope_line) + 2
    content_limit = max(
        120, max_chars - summary_reserve - notice_reserve - scope_reserve
    )
    lines = []
    used_chars = 0
    included = set()

    def _try_add(idx, item, compact=False):
        nonlocal used_chars
        line = _inventory_prompt_line(item, compact=compact)
        additional = len(line) + (1 if lines else 0)
        if used_chars + additional > content_limit:
            return False
        lines.append(line)
        used_chars += additional
        included.add(idx)
        return True

    # كل الأصناف داخل النطاق (بما فيها غير المتوفرة) وبالترتيب الأكثر صلة.
    for idx, item in scoped_pairs:
        _try_add(idx, item, compact=False)
    for idx, item in scoped_pairs:
        if idx in included:
            continue
        if not _try_add(idx, item, compact=True):
            break
    if not lines:
        first_idx, first_item = scoped_pairs[0]
        first_line = _inventory_prompt_line(first_item, compact=True)
        lines = [first_line[:content_limit]]
        included.add(first_idx)

    summary = (
        f"إجمالي الأصناف المسجلة: {total} — داخل النطاق: {len(scoped_pairs)} "
        f"— المعروض في النسخة المرشّحة: {len(included)}."
    )
    result = (
        summary
        + "\n"
        + scope_line
        + "\n"
        + notice
        + "\n"
        + "\n".join(lines)
    )
    return _truncate_prompt_text(result, max_chars)


def build_prompt_inventory_text(items, query="", history=None, max_chars=INVENTORY_PROMPT_MAX_CHARS):
    """بناء نسخة مرشّحة ومحدودة من المخزون لموجّه النموذج.

    - عند وجود نطاق طلب محدد (قسم/نوع منتج/نوع حيوان) تُعرض أصنافه فقط
      ولا تُملأ المساحة الفارغة بأصناف من خارجه، وتبقى غير المتوفرة ظاهرة.
    - للأسئلة العامة: تُرتَّب الأصناف الأكثر صلة بالسؤال وسياقه أولاً،
      ويُملأ باقي الحد المتاح بأصناف أخرى مختصرة حتى يعرف النموذج اتساع القائمة.
    - يبقى المخزون الكامل متاحاً للحراس وتبويب «المتوفر اليوم» في التطبيق.
    """
    if not items:
        return (
            "لا توجد قائمة أسعار ومخزون محدثة حالياً؛ لا تخترع أسعاراً أو توفّراً، "
            "ووضّح أن التأكد من المتوفر والأسعار يتم عبر إدارة المحل."
        )

    try:
        max_chars = max(600, int(max_chars or INVENTORY_PROMPT_MAX_CHARS))
    except (TypeError, ValueError):
        max_chars = INVENTORY_PROMPT_MAX_CHARS

    valid_items = []
    for idx, it in enumerate(items):
        if isinstance(it, dict) and str(it.get("product") or "").strip():
            valid_items.append((idx, it))
    if not valid_items:
        return "لا توجد منتجات صالحة للعرض حالياً."

    scope = resolve_catalog_scope(query or "", history=history)
    if (
        scope is not None
        and scope.facets
        and not scope.is_advice
        and not scope.general_catalog
    ):
        return _build_scoped_prompt_inventory_text(
            valid_items, scope, query or "", max_chars
        )

    query_norm = normalize_arabic(query or "")
    query_forms = _inventory_query_forms(query or "")
    history_forms = set()
    if history:
        try:
            user_texts = []
            for msg in list(history)[-8:]:
                if not isinstance(msg, dict):
                    continue
                if str(msg.get("role") or "").strip().lower() not in ("user", "human"):
                    continue
                content = str(msg.get("content") or "").strip()
                if content and not content.startswith("[صورة"):
                    user_texts.append(content)
            history_forms = _inventory_query_forms(" ".join(user_texts[-3:]))
        except TypeError:
            history_forms = set()

    general_catalog = any(cue in query_norm for cue in _INVENTORY_GENERAL_CATALOG_CUES)
    targets = detect_animal_types(query or "")
    if not targets and not general_catalog:
        # في المتابعة نستنتج نوع الحيوان من السجل، أما طلب الكتالوج العام
        # فيعرض كل الأصناف دون حصرها في نوع سابق.
        targets = _history_animal_types(history)
    query_live_fish = is_live_fish_intent(query or "")
    query_live_bird = is_live_bird_intent(query or "")
    query_food = bool(query_forms & _INVENTORY_FOOD_TERMS)
    query_plants = bool(query_forms & _INVENTORY_PLANT_TERMS)

    scored = []
    excluded = set()
    for idx, item in valid_items:
        item_forms = _inventory_item_forms(item)
        score = _inventory_item_direct_score(item, query_norm)
        overlap = item_forms & query_forms
        if overlap:
            score += min(len(overlap), 4) * 2.5
        history_overlap = item_forms & history_forms
        if history_overlap:
            score += min(len(history_overlap), 3) * 0.8

        tags = item_animal_types(item)
        is_food = is_food_item(item)
        if targets:
            if tags & targets:
                score += 8.0
            elif tags and not (tags & targets):
                # لا نعرض أصناف نوع آخر (طعاماً أو غيره) في النسخة المرشّحة
                # لسؤال محدد عن نوع معين؛ القائمة الكاملة تبقى متاحة للحراس والتبويب.
                excluded.add(idx)
                continue

        category = str(item.get("category") or "")
        cat_norm = normalize_arabic(category)
        product_norm = normalize_arabic(item.get("product", ""))
        if query_live_fish and is_live_fish_category(category):
            score += 6.0
        if query_live_bird and is_live_bird_category(category):
            score += 6.0
        if query_food and is_food:
            score += 4.0
        if query_plants and any(
            term in cat_norm or term in product_norm
            for term in ("نبات", "شتله", "شتلات", "بذور", "صبار", "كاكتوس", "بوتس")
        ):
            score += 5.0
        if item.get("available"):
            score += 1.0
        if general_catalog:
            if is_live_fish_category(category):
                score += 3.0
            elif is_live_bird_category(category):
                score += 2.0
            if item.get("available"):
                score += 1.5

        if score > 0.5:
            scored.append((score, idx, item))

    scored.sort(key=lambda pair: (-pair[0], _inventory_fill_rank(pair[1], pair[2])))

    notice_reserve = 190
    summary_reserve = 90
    content_limit = max(250, max_chars - notice_reserve - summary_reserve)
    lines = []
    used_chars = 0
    included = set()

    def _try_add(idx, item, compact=False):
        nonlocal used_chars
        line = _inventory_prompt_line(item, compact=compact)
        additional = len(line) + (1 if lines else 0)
        if used_chars + additional > content_limit:
            return False
        lines.append(line)
        used_chars += additional
        included.add(idx)
        return True

    # أولاً: الأصناف المرتبطة بالسؤال/السياق.
    for _score, idx, item in scored:
        if idx in included:
            continue
        _try_add(idx, item, compact=False)

    # ثانياً: ملء المساحة المتبقية بأصناف أخرى مختصرة (المتوفر أولاً ثم الأقسام الأساسية).
    remaining = sorted(
        [
            (idx, item)
            for idx, item in valid_items
            if idx not in included and idx not in excluded
        ],
        key=lambda pair: _inventory_fill_rank(pair[0], pair[1]),
    )
    for idx, item in remaining:
        if not _try_add(idx, item, compact=True):
            break

    if not lines:
        return "توجد منتجات مسجلة، لكن تعذر عرض تفاصيلها ضمن حد النص."

    total = len(valid_items)
    summary = f"إجمالي الأصناف المسجلة: {total} — المعروض في النسخة المرشّحة: {len(included)}."
    result = summary + "\n" + "\n".join(lines)
    if len(included) < total:
        result += (
            "\n\n[ملاحظة: هذه نسخة مرشّحة من قائمة المخزون الكاملة؛ "
            "عدم ظهور صنف هنا لا يعني عدم توفره. إن سأل العميل عن صنف غير مذكور "
            "فاطلب اسمه بدقة أو وضّح أن التأكد من الإدارة.]"
        )
    if len(result) > max_chars:
        result = result[: max_chars - 1].rstrip() + "…"
    return result
