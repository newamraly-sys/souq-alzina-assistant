import os
import sys
import io
import csv
import re
import secrets
import math
import json
import base64
import logging
import threading
import unicodedata
from datetime import datetime, timezone, timedelta
from urllib.request import urlopen, Request
from urllib.parse import quote
from pathlib import Path
import streamlit as st
from pypdf import PdfReader
from groq import Groq
from google import genai
from google.genai import types

# ==================================================
# 1. تحديد مجلد التطبيق والعثور على الشعار
# ==================================================

BASE_DIR = Path(__file__).resolve().parent
_BOT_DIR = BASE_DIR / "bot"
if str(_BOT_DIR) not in sys.path:
    sys.path.insert(0, str(_BOT_DIR))

from shared_core import (  # noqa: E402
    DEFAULT_SHOP_WHATSAPP,
    INVENTORY_PROMPT_MAX_CHARS,
    build_care_guard,
    build_food_reply,
    build_live_bird_reply,
    build_live_fish_reply,
    build_no_sale_animal_reply,
    build_product_features_reply,
    build_prompt_inventory_text,
    build_scoped_catalog_reply,
    build_setup_guard,
    classify_question,
    format_price,
    format_product_image_caption,
    get_egypt_today,
    get_item_image_urls,
    is_food_query_intent,
    is_live_bird_intent,
    is_live_fish_category,
    is_live_fish_intent,
    is_no_sale_animal_intent,
    matches_keyword,
    normalize_arabic as normalize,
    parse_expiry_date,
    parse_int,
    parse_inventory_csv,
    parse_price,
    resolve_product_image_item,
    safe_error_summary,
    token_forms,
)
from knowledge_engine import (  # noqa: E402
    build_knowledge_prompt,
    get_knowledge_stats,
)
from assistant_policy import (  # noqa: E402
    SHEET_SOURCE,
    SHOP_CARD_SOURCE,
    SHOP_NAME,
    build_conversation_context,
    build_system_prompt as build_policy_system_prompt,
    sanitize_reply_prices,
)
from conversation_store import (  # noqa: E402
    ConversationStore,
    DEFAULT_MAX_MESSAGES,
    DEFAULT_MODEL_HISTORY_MAX_CHARS,
    DEFAULT_MODEL_HISTORY_MESSAGES,
    DEFAULT_MODEL_HISTORY_MIN_MESSAGES,
    make_chat_key,
    select_recent_messages,
)

def get_setting(name, default=""):
    """قراءة الإعداد من st.secrets ثم متغيرات البيئة."""
    try:
        value = st.secrets.get(name)
    except Exception:
        value = None
    if not value:
        value = os.environ.get(name, default)
    return str(value or "").strip()


# ==================================================
# استمرارية اختيارية للمحادثة عبر ?chat= وUpstash
# ==================================================

_CHAT_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def _valid_chat_token(value):
    """التحقق من رمز رابط المحادثة (?chat=) قبل استخدامه."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    token = str(value or "").strip()
    return token if _CHAT_TOKEN_RE.fullmatch(token) else ""


def _new_chat_token():
    return secrets.token_urlsafe(18)


def _get_app_chat_store():
    """مخزن المحادثة الاختياري لتطبيق Streamlit (Upstash عبر st.secrets أو البيئة)."""
    url = get_setting("UPSTASH_REDIS_REST_URL")
    token = get_setting("UPSTASH_REDIS_REST_TOKEN")
    if not url or not token:
        return None
    return ConversationStore(url=url, token=token)


def _init_chat_persistence():
    """ربط الجلسة بمحادثة محفوظة اختيارياً عبر ?chat= وUpstash (نصوص فقط، 48 ساعة).

    عند غياب مفاتيح Upstash يعمل التطبيق بجلسة الذاكرة المعتادة دون إضافة أي
    معامل للرابط ودون أي طلبات شبكة.
    """
    reset = bool(st.session_state.pop("_reset_chat_persistence", False))
    store = _get_app_chat_store()
    if store is None:
        return None, ""
    try:
        requested = _valid_chat_token(st.query_params.get("chat"))
        if reset or not requested:
            token = _new_chat_token()
            st.query_params["chat"] = token
        else:
            token = requested
        chat_key = make_chat_key("app", token)
        previous_token = st.session_state.get("_persist_chat_token")
        first_bind = previous_token != token
        st.session_state["_persist_chat_token"] = token
        if reset:
            st.session_state.messages = []
        elif first_bind:
            # نستعيد النصوص فقط (لا صور ولا مصادر محلية محفوظة في Redis).
            stored = store.get_history(chat_key, limit=DEFAULT_MAX_MESSAGES)
            st.session_state.messages = [
                {"role": m["role"], "content": m["content"]}
                for m in stored
                if m.get("role") in ("user", "assistant") and m.get("content")
            ]
        return store, chat_key
    except Exception as exc:
        logging.warning(
            "Chat persistence unavailable: %s", safe_error_summary(exc)
        )
        return None, ""


def _persist_chat_exchange(store, chat_key, prompt_text, assistant_text):
    """حفظ تبادل الرسالة والرد نصياً في Upstash مع تجاهل الصور."""
    if store is None or not chat_key:
        return
    try:
        store.append_exchange(chat_key, prompt_text, assistant_text)
    except Exception as exc:
        logging.warning(
            "Chat persistence save failed: %s", safe_error_summary(exc)
        )


# === إعدادات المحل (تُقرأ من Secrets أو متغيرات البيئة) ===
WHATSAPP_NUMBER = get_setting("MAIN_SHOP_WHATSAPP") or DEFAULT_SHOP_WHATSAPP
ORDER_WEBHOOK_URL = get_setting("ORDER_WEBHOOK_URL")
SHEET_CSV_URL = get_setting("SHEET_CSV_URL")
WHATSAPP_URL = f"https://wa.me/{WHATSAPP_NUMBER}?text={quote('السلام عليكم ورحمة الله وبركاته، أرغب في الاستفسار من محل سوق الزينة')}"


def find_logo_path():
    """
    البحث عن شعار المحل بجوار ملف app.py.
    يحتفظ بأسماء ملفات الشعار المستخدمة حاليًا.
    """

    candidates = (
        "logo.png",
        "logo.jpg",
        "logo.jpeg",
        "203234.jpg",
    )

    for fname in candidates:
        logo_file = BASE_DIR / fname

        if logo_file.is_file():
            return str(logo_file)

    return None


LOGO_PATH = find_logo_path()


# ==================================================
# 2. إعداد صفحة Streamlit
# ==================================================

st.set_page_config(
    page_title="مساعد محل سوق الزينة الذكي",
    page_icon=LOGO_PATH if LOGO_PATH else "🐠",
    layout="centered",
)


# ==================================================
# 3. تنسيق الواجهة العربية
# ==================================================

CUSTOM_CSS = """
<style>

/* الاتجاه العام للواجهة */
html,
body,
.stApp {
    direction: rtl !important;
    text-align: right !important;
}

/* منطقة المحتوى */
[data-testid="stAppViewContainer"] {
    direction: rtl !important;
}

[data-testid="stMarkdownContainer"] {
    direction: rtl !important;
    text-align: right !important;
}

/* المحتوى العلوي */
.block-container {
    padding-top: 2.5rem !important;
}

/* رأس المحل */
.brand-header {
    text-align: center !important;
    margin-bottom: 0.8rem !important;
}

/* الشعار */
.brand-logo {
    max-width: 155px;
    max-height: 155px;
    width: auto;
    height: auto;
    object-fit: contain;
    display: block;
    margin: 0 auto 0.4rem auto;
}

/* اسم المحل */
.brand-title {
    text-align: center !important;
    color: #0D2B4E !important;
    font-size: 1.85rem !important;
    font-weight: 800 !important;
    margin: 0.2rem 0 !important;
}

/* الخط الفاصل */
.brand-divider {
    width: 90px;
    height: 3px;
    background: linear-gradient(
        90deg,
        #0D2B4E,
        #C59B27,
        #0D2B4E
    );
    margin: 0.5rem auto 0.6rem auto;
    border-radius: 3px;
}

/* النص الفرعي */
.subtitle {
    text-align: center !important;
    color: #475569 !important;
    font-size: 0.95rem !important;
    margin-bottom: 1rem !important;
}

/* حقول الإدخال */
input,
textarea {
    direction: rtl !important;
    text-align: right !important;
}

/* الأزرار وروابط الأزرار */
.stButton > button,
.stLinkButton > a {
    width: 100%;
    text-align: center !important;
    justify-content: center !important;
    border-radius: 10px !important;
    border: 1px solid #CBD5E1 !important;
}

.stButton > button:hover,
.stLinkButton > a:hover {
    border-color: #C59B27 !important;
}

/* الأرقام والمؤشرات */
div[data-testid="stMetricValue"],
div[data-testid="stMetricLabel"] {
    text-align: right !important;
}

/* القوائم */
[data-testid="stMarkdownContainer"] ul,
[data-testid="stMarkdownContainer"] ol {
    padding-right: 1.2rem !important;
    padding-left: 0 !important;
    margin-right: 0 !important;
    list-style-position: inside !important;
}

[data-testid="stMarkdownContainer"] li {
    text-align: right !important;
    direction: rtl !important;
}

[data-testid="stMarkdownContainer"] li > p {
    display: inline !important;
}

</style>
"""


# استخدام st.html في الإصدارات الحديثة،
# مع الاحتفاظ بالتوافق مع الإصدارات القديمة.
if hasattr(st, "html"):
    st.html(CUSTOM_CSS)
else:
    st.markdown(
        CUSTOM_CSS,
        unsafe_allow_html=True
    )


def is_offer_category(cat_name):
    """
    تحديد ما إذا كان القسم خاصاً بالعروض أو الباقات.

    يدعم اختلافات الكتابة العربية،
    ويتجنب مطابقة الكلمات الموجودة داخل كلمات أخرى.
    """

    if not isinstance(cat_name, str) or not cat_name.strip():
        return False

    # توحيد النص العربي
    text = unicodedata.normalize("NFKC", cat_name)

    text = re.sub(
        r"[\u064B-\u065F\u0670\u0640]",
        "",
        text
    )

    text = re.sub(r"[أإآ]", "ا", text)
    text = text.replace("ى", "ي")

    # استخراج الكلمات منفصلة
    words = re.findall(r"[\w]+", text)

    keywords = {
        "عرض",
        "عروض",
        "باقه",
        "باقات",
        "توفير"
    }

    for word in words:

        candidates = {word}

        # التعامل مع حروف العطف والجر الملحقة
        for prefix in ("و", "ف", "ب", "ل", "ك"):

            if word.startswith(prefix) and len(word) > 2:
                shortened = word[1:]
                candidates.add(shortened)

        # إزالة أداة التعريف
        for candidate in list(candidates):
            if candidate.startswith("ال") and len(candidate) > 3:
                candidates.add(candidate[2:])

        if candidates & keywords:
            return True

    return False


def log_question_to_sheet(webhook_url, question_text, has_image=False):
    if not webhook_url or not question_text:
        return
    category = classify_question(question_text)
    def _send():
        try:
            payload = json.dumps({
                "type": "question",
                "category": category,
                "question": question_text[:500],
                "has_image": bool(has_image)
            }).encode("utf-8")
            req = Request(
                webhook_url,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
                method="POST"
            )
            with urlopen(req, timeout=6) as _:
                pass
        except Exception:
            pass
    threading.Thread(target=_send, daemon=True).start()

@st.cache_resource
def get_live_order_boost():
    return {}


import json
import logging

from urllib.request import Request, urlopen


def log_order_to_sheet(webhook_url, product_names):
    """
    تسجيل المنتجات المطلوبة في Google Sheets،
    وتحديث عداد الطلبات المؤقت.
    
    Returns:
        True: عند نجاح التسجيل.
        False: عند عدم توفر البيانات أو فشل الإرسال.
    """

    # 1. التحقق من رابط الإرسال
    if not webhook_url:
        logging.error("Order webhook URL is missing")
        return False

    # 2. التحقق من قائمة المنتجات
    if product_names is None:
        return False

    # إذا وصل اسم منتج واحد كنص
    # نعامله كمنتج واحد وليس مجموعة حروف
    if isinstance(product_names, str):
        product_names = [product_names]

    # 3. تنظيف أسماء المنتجات
    try:
        clean_names = [
            str(name).strip()
            for name in product_names
            if name is not None and str(name).strip()
        ]

    except TypeError:
        logging.error("Invalid product_names data")
        return False

    if not clean_names:
        return False

    # 4. تحديث عداد الطلبات المؤقت
    boost = get_live_order_boost()

    for name in clean_names:
        boost[name] = boost.get(name, 0) + 1

    # 5. تجهيز البيانات
    payload = {
        "products": clean_names
    }

    try:

        data = json.dumps(
            payload,
            ensure_ascii=False
        ).encode("utf-8")

        req = Request(
            webhook_url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0"
            },
            method="POST"
        )

        # 6. إرسال البيانات والتحقق من الاستجابة
        with urlopen(req, timeout=10) as response:

            status = response.getcode()
            response.read(1000)

            if not 200 <= status < 300:
                logging.error(
                    "Order logging failed. HTTP status: %s",
                    status
                )
                return False

        return True

    except Exception:

        logging.exception(
            "Failed to log order to Google Sheets"
        )

        return False


import csv
import io
import re
import time
import logging
import unicodedata

from urllib.request import Request, urlopen
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse


def _bust_csv_cache(url: str) -> str:
    """إضافة طابع زمني للرابط لمنع Google من إرجاع نسخة CSV مخبأة"""
    if not url:
        return url
    parsed = urlparse(url)
    query = dict(parse_qsl(parsed.query))
    query["_cb"] = str(int(time.time()))
    return urlunparse(parsed._replace(query=urlencode(query)))


@st.cache_data(
    ttl=30,
    max_entries=4,
    show_spinner=False,
)
def load_inventory_from_sheet(csv_url):
    """
    تحميل المنتجات من Google Sheets وتحويلها
    إلى قائمة بيانات منظمة للاستخدام داخل التطبيق.
    """
    if not csv_url:
        logging.warning("Inventory CSV URL is missing")
        return []

    try:
        fresh_url = _bust_csv_cache(csv_url)
        req = Request(
            fresh_url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
            }
        )

        with urlopen(req, timeout=10) as resp:
            content = resp.read().decode("utf-8-sig")

        reader = csv.DictReader(io.StringIO(content))
        headers = {
            re.sub(r"[أإآٱ]", "ا", (h or "").strip())
            for h in (reader.fieldnames or [])
        }
        if "المنتج" not in headers:
            logging.error("Inventory CSV is missing the product column")
            return []

        items = parse_inventory_csv(
            content,
            today=get_egypt_today(),
            skip_invalid_expiry=False,
        )

        for it in items:
            if it.get("raw_price") and it.get("price", 0) <= 0:
                logging.warning(
                    "Invalid or unspecified price for product: %s",
                    it.get("product"),
                )

        logging.info(
            "Inventory loaded successfully: %s products",
            len(items),
        )
        return items

    except Exception:
        logging.exception("Failed to load inventory from Google Sheets")
        return []


def build_inventory_text(items, max_chars=60000):
    """
    تحويل قائمة المنتجات إلى نص منظم
    لإرساله إلى نموذج الذكاء الاصطناعي.

    يحافظ على سجلات المنتجات كاملة،
    ولا يقطع السطور عند تجاوز الحد المسموح.
    """

    empty_message = (
        "لا توجد قائمة أسعار محدثة حالياً؛ "
        "وجّه العميل للتواصل عبر زر الواتساب "
        "للسؤال عن السعر والتوفر."
    )

    if not items:
        return empty_message[:max_chars]

    # التحقق من حد الأحرف
    try:
        max_chars = int(max_chars)
    except (ValueError, TypeError):
        max_chars = 60000

    if max_chars <= 0:
        return ""

    def clean_field(value, limit=200):
        """تنظيف الحقول ومنع الأسطر غير المقصودة."""
        text = str(value or "")
        text = " ".join(text.split())
        return text[:limit]

    live_fish_lines = []
    other_lines = []

    for it in items:

        if not isinstance(it, dict):
            continue

        product = clean_field(it.get("product"), 180)

        if not product:
            continue

        category = clean_field(
            it.get("category") or "عام",
            60
        )

        status = clean_field(
            it.get("status") or "غير محدد",
            60
        )

        raw_price = clean_field(
            it.get("raw_price"),
            80
        )

        # التحقق من السعر الرقمي
        try:
            raw_number = it.get("price", 0)

            price_num = (
                0.0 if isinstance(raw_number, bool)
                else float(raw_number)
            )

            if not math.isfinite(price_num):
                price_num = 0.0

        except (ValueError, TypeError, OverflowError):
            price_num = 0.0

        # تجهيز السعر
        if price_num > 0:
            price_str = f"{format_price(price_num)} جنيه"
        else:
            price_str = raw_price or "حسب الحجم"

        # تجهيز تاريخ الصلاحية
        expiry = clean_field(
            it.get("expiry"),
            20
        )

        exp_str = (
            f" | ساري حتى: {expiry}"
            if expiry else ""
        )

        # تجهيز الملاحظات وأسماء البديلة
        notes = clean_field(
            it.get("notes"),
            180
        )
        aliases = clean_field(
            it.get("aliases"),
            180
        )

        note_str = f" | ملاحظات: {notes}" if notes else ""
        alias_str = f" | أسماء بديلة: {aliases}" if aliases else ""

        # إنشاء سجل كامل للمنتج؛ يشمل الأقسام الحية وغير الحية بلا استثناء.
        line = (
            f"- [{category}] {product} "
            f"| السعر: {price_str} "
            f"| الحالة: {status}"
            f"{exp_str}{note_str}{alias_str}"
        )

        is_live_fish = is_live_fish_category(category)
        (live_fish_lines if is_live_fish else other_lines).append(line)

    lines = live_fish_lines + other_lines

    if not lines:
        return "لا توجد منتجات صالحة للعرض حالياً."

    # إضافة المنتجات دون قطع السجل الواحد
    selected_lines = []
    used_chars = 0
    truncated = False

    notice = (
        "\n\nتنبيه: القائمة جزئية، "
        "وقد توجد منتجات أخرى لم تظهر في هذه النتيجة."
    )

    content_limit = max_chars - len(notice)

    for line in lines:

        additional_chars = len(line) + (
            1 if selected_lines else 0
        )

        if used_chars + additional_chars > content_limit:
            truncated = True
            break

        selected_lines.append(line)
        used_chars += additional_chars

    if not selected_lines:
        return "توجد منتجات مسجلة، لكن تعذر عرض تفاصيلها ضمن حد النص."

    result = "\n".join(selected_lines)

    if truncated:
        result += notice

    return result



import os
import logging
from pypdf import PdfReader


logger = logging.getLogger(__name__)


def _retrieve_knowledge(user_query, max_chars=4000, history=None):
    """استرجاع المقاطع الموثوقة من قاعدة المعرفة الجديدة (مع ترويسة المصادر)."""
    return build_knowledge_prompt(
        user_query,
        max_chars=max_chars,
        max_chunks=5,
        history=history,
    )


def build_system_prompt(
    knowledge_text,
    inventory_text=None,
    *,
    channel="app",
    has_image=False,
    conversation_context=None,
):
    """موجّه النظام الموحد من السياسة المشتركة (دون تكرار القواعد في التطبيق)."""
    if inventory_text is None:
        inventory_text = (
            globals().get("inventory_text")
            or globals().get("INVENTORY_TEXT")
            or (st.session_state.get("inventory_text") if "st" in globals() else None)
            or "لا تتوفر قائمة أسعار ومخزون محدّثة حالياً؛ يُرجى التحقق من إدارة المحل."
        )
    if not str(inventory_text).strip():
        inventory_text = "لا تتوفر قائمة أسعار ومخزون محدّثة حالياً؛ يُرجى التحقق من إدارة المحل."
    return build_policy_system_prompt(
        knowledge_text,
        inventory_text=inventory_text,
        channel=channel,
        has_image=has_image,
        shop_whatsapp=WHATSAPP_NUMBER,
        conversation_context=conversation_context,
    )


def _render_used_sources(sources):
    """عرض المراجع المستخدمة في الإجابة داخل التطبيق."""
    items = []
    seen = set()
    for src in sources or []:
        if not isinstance(src, dict):
            continue
        label = str(src.get("label") or src.get("title") or "").strip()
        url = str(src.get("url") or "").strip()
        if not label:
            continue
        key = (label, url)
        if key in seen:
            continue
        seen.add(key)
        items.append((label, url))
    if not items:
        return
    with st.expander("📚 المراجع المستخدمة في هذه الإجابة", expanded=False):
        for label, url in items:
            if url.startswith(("http://", "https://")):
                st.markdown(f"- [{label}]({url})")
            else:
                st.markdown(f"- {label}")
_GROQ_TEXT_FALLBACKS = (
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-120b",
    "llama-3.1-8b-instant",
)
_GROQ_VISION_FALLBACKS = ("qwen/qwen3.8-27b",)
_GEMINI_FALLBACK_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
)


def render_product_images_grid(
    image_urls,
    *,
    caption_base="",
    caption_formatter=None,
    width=190,
    columns_per_row=3,
):
    """عرض مجموعة صور منتج داخل Streamlit في صفوف مرتبة (حتى 3 أعمدة بالصف)."""
    urls = [str(url or "").strip() for url in (image_urls or []) if str(url or "").strip()]
    if not urls:
        return
    if caption_formatter is not None:
        captions = [
            caption_formatter(idx, url)
            for idx, url in enumerate(urls, start=1)
        ]
    else:
        captions = [caption_base] * len(urls)
    per_row = max(1, int(columns_per_row or 1))
    for start in range(0, len(urls), per_row):
        chunk = urls[start:start + per_row]
        cols = st.columns(len(chunk))
        for offset, (col, url) in enumerate(zip(cols, chunk)):
            with col:
                caption = captions[start + offset] or None
                st.image(url, caption=caption, width=width)


@st.cache_data(
    ttl=30,
    max_entries=4,
    show_spinner=False
)
def get_active_groq_models(_client, vision_only=False):
    """
    جلب نماذج Groq المتاحة وترتيبها حسب الأولوية.

    vision_only=True:
        إرجاع نماذج الرؤية المعتمدة فقط.

    vision_only=False:
        إرجاع أفضل أربعة نماذج مرشحة للمحادثات، مع بدء الأولوية بـ
        llama-3.3-70b-versatile.
    """

    if _client is None:
        return []

    try:

        # جلب قائمة النماذج
        models_resp = _client.models.list()

        models_data = getattr(
            models_resp,
            "data",
            []
        ) or []

        # استبعاد النماذج غير المخصصة للمحادثات
        excluded = (
            "whisper",
            "tts",
            "playai",
            "orpheus",
            "guard",
            "safeguard",
            "embed",
            "rerank",
            "moderation",
            "audio"
        )

        active = []
        seen = set()

        for model in models_data:

            model_id = str(
                getattr(model, "id", "") or ""
            ).strip()

            if not model_id:
                continue

            model_lower = model_id.casefold()

            # استبعاد النموذج إذا كان غير نشط صراحة
            if getattr(model, "active", True) is False:
                continue

            # استبعاد النماذج غير المناسبة
            if any(
                keyword in model_lower
                for keyword in excluded
            ):
                continue

            if model_id not in seen:
                active.append(model_id)
                seen.add(model_id)

        # =====================================
        # نماذج تحليل الصور
        # =====================================

        if vision_only:

            # قائمة محددة للنماذج الموثقة للرؤية
            # في بيئة الإنتاج الحالية.
            vision_allowlist = set(_GROQ_VISION_FALLBACKS)

            vision_models = [
                model
                for model in active
                if model.casefold() in vision_allowlist
            ]

            return sorted(vision_models)[:3] or list(_GROQ_VISION_FALLBACKS)

        if not active:
            return list(_GROQ_TEXT_FALLBACKS)

        # =====================================
        # ترتيب نماذج المحادثات
        # =====================================

        priority = (
            "llama-3.3-70b-versatile",
            "gpt-oss-120b",
            "gpt-oss",
            "llama-3.1-8b-instant",
            "llama-3.3",
            "llama",
            "qwen",
            "kimi",
            "deepseek",
            "gemma",
            "mistral"
        )

        def sort_key(model_id):

            model_lower = model_id.casefold()

            for index, keyword in enumerate(priority):

                if keyword in model_lower:
                    return index, model_lower

            return len(priority), model_lower

        ordered = sorted(active, key=sort_key)[:4]
        return ordered or list(_GROQ_TEXT_FALLBACKS)

    except Exception as exc:

        logging.warning(
            "Failed to retrieve Groq models: %s",
            safe_error_summary(exc),
        )

        return list(_GROQ_VISION_FALLBACKS if vision_only else _GROQ_TEXT_FALLBACKS)



groq_api_key = get_setting("GROQ_API_KEY") or None
gemini_api_key = get_setting("GEMINI_API_KEY") or None


groq_client = Groq(api_key=groq_api_key) if groq_api_key else None

gemini_client = (
    genai.Client(api_key=gemini_api_key)
    if gemini_api_key else None
)


# === ترويسة الهوية البصرية والشعار ===

logo_html = ""

if LOGO_PATH:
    try:
        logo_path = str(LOGO_PATH).strip()
        logo_ext = os.path.splitext(logo_path)[1].lower()

        mime_types = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }

        logo_mime = mime_types.get(logo_ext)

        if logo_mime and os.path.isfile(logo_path):
            with open(logo_path, "rb") as lf:
                logo_data = lf.read()

            if logo_data:
                b64_logo = base64.b64encode(logo_data).decode("ascii")

                logo_html = (
                    f'<img src="data:{logo_mime};base64,{b64_logo}" '
                    'class="brand-logo" alt="شعار سوق الزينة" />'
                )

    except (OSError, ValueError, TypeError):
        logo_html = ""


st.markdown(f"""
<div class="brand-header">
    {logo_html}
    <h1 class="brand-title">مساعد محل سوق الزينة الذكي</h1>
    <div class="brand-divider"></div>
    <p class="subtitle">
        استشارات بالمحادثة والصور • العروض والمتوفر اليوم •
        حاسبة الأحواض • فحص التوافق
    </p>
</div>
""", unsafe_allow_html=True)


# === الأزرار العلوية ===

top_col1, top_col2 = st.columns(2)

with top_col1:
    st.link_button(
        "💬 تواصل معنا عبر واتساب",
        WHATSAPP_URL,
        use_container_width=True
    )

with top_col2:
    if st.button(
        "🔄 محادثة جديدة",
        use_container_width=True,
        key="new_conversation_button",
    ):
        st.session_state.messages = []
        st.session_state["_reset_chat_persistence"] = True
        st.session_state.selected_example = None
        st.session_state.uploader_key = st.session_state.get("uploader_key", 0) + 1
        st.rerun()


# === تبويبات التطبيق ===

tab_chat, tab_shop, tab_calc, tab_compat = st.tabs([
    "💬 المحادثة والصور",
    "🛒 المتوفر اليوم وسلة واتساب",
    "🧮 حاسبة الحوض",
    "🐠 فحص التوافق"
])


# تحميل المخزون قبل معالجة أي سؤال من المحادثة.
# هذا يضمن أن مطالبة النظام تحتوي دائمًا أحدث نسخة من جدول الأسعار.
fetched_inventory = (
    load_inventory_from_sheet(SHEET_CSV_URL) if SHEET_CSV_URL else []
)
if fetched_inventory:
    st.session_state.inventory_items = fetched_inventory
elif "inventory_items" not in st.session_state:
    st.session_state.inventory_items = []

inventory_items = st.session_state.inventory_items
if inventory_items:
    inventory_text = build_inventory_text(inventory_items, max_chars=60000)
    st.session_state["inventory_text"] = inventory_text
    globals()["inventory_text"] = inventory_text
elif not st.session_state.get("inventory_text"):
    inventory_text = build_inventory_text([], max_chars=60000)
    st.session_state["inventory_text"] = inventory_text


# ==========================================
# التبويب 1: المحادثة والتشخيص بالصور
# ==========================================

with tab_chat:

    # === تهيئة حالة المحادثة ===
    if "messages" not in st.session_state:
        st.session_state.messages = []

    if "selected_example" not in st.session_state:
        st.session_state.selected_example = None

    if "uploader_key" not in st.session_state:
        st.session_state.uploader_key = 0

    if "analyze_image_now" not in st.session_state:
        st.session_state.analyze_image_now = False

    def _add_setup_items_to_cart(item_ids):
        """إضافة أصناف التجهيزة المختارة إلى سلة الجلسة دون تكرار الكميات."""
        cart = st.session_state.get("cart")
        if not isinstance(cart, dict):
            cart = {}
        for item_id in item_ids or []:
            item_id = str(item_id)
            try:
                current = int(cart.get(item_id, 0) or 0)
            except (TypeError, ValueError):
                current = 0
            cart[item_id] = max(1, current)
            # إزالة حالة حقل الكمية القديمة حتى يبدأ من كمية السلة المحدثة.
            st.session_state.pop(f"qty_{item_id}", None)
        st.session_state.cart = cart

    # === استمرارية اختيارية للمحادثة عبر ?chat= وUpstash (نصوص فقط) ===
    chat_store, chat_key = _init_chat_persistence()
    if chat_store is not None:
        st.caption(
            "💾 محادثتك محفوظة مؤقتاً (نصوص فقط لمدة 48 ساعة) ويمكنك "
            "استكمالها لاحقاً من نفس رابط الصفحة؛ لا تشارك الرابط مع غيرك."
        )

    # === رفع الصور ===
    with st.expander(
        "📷 إرفاق صورة للتشخيص أو التعرف على السمك / الطحالب",
        expanded=False
    ):
        uploaded_file = st.file_uploader(
            "اختر صورة واضحة من جهازك (JPG / PNG / WebP)",
            type=["jpg", "jpeg", "png", "webp"],
            key=f"img_uploader_{st.session_state.uploader_key}"
        )

        if uploaded_file is not None:
            st.image(
                uploaded_file,
                caption="الصورة الجاهزة للفحص",
                width=260
            )

            if st.button(
                "🔍 افحص هذه الصورة الآن",
                use_container_width=True
            ):
                st.session_state.analyze_image_now = True
                st.rerun()

    # === الأسئلة المقترحة ===
    if len(st.session_state.messages) == 0:
        examples = [
            "ما هي العروض والأسماك المتوفرة اليوم وأسعارها؟",
            "هل يمكنني تربية سمكة الجولدن فيش مع الجوبي في نفس الحوض؟",
            "كيف أجهّز حوض سمك جديد قبل وضع الأسماك؟",
            "الكهرباء قطعت عندي وعندي فلتر خارجي، كيف أتصرف؟"
        ]

        col1, col2 = st.columns(2)

        for i, ex in enumerate(examples):
            with (col1 if i % 2 == 0 else col2):
                if st.button(
                    ex,
                    key=f"ex_{i}",
                    use_container_width=True
                ):
                    st.session_state.selected_example = ex
                    st.rerun()

    # === عرض سجل المحادثة ===
    msg_idx = -1
    for msg in st.session_state.messages:
        msg_idx += 1
        with st.chat_message(msg["role"]):
            if msg.get("image_bytes"):
                st.image(msg["image_bytes"], width=240)

            st.markdown(msg["content"])

            saved_setup_item_ids = [
                str(i) for i in (msg.get("setup_item_ids") or []) if i
            ]
            if saved_setup_item_ids:
                if st.button(
                    "➕ أضف التجهيزة إلى السلة",
                    key=f"setup_add_cart_{msg_idx}",
                    use_container_width=True,
                ):
                    _add_setup_items_to_cart(saved_setup_item_ids)
                    st.success(
                        "✅ تمت إضافة أصناف التجهيزة إلى السلة — "
                        "راجع تبويب «المتوفر اليوم» لإتمام الطلب."
                    )

            saved_product_images = [
                url for url in (msg.get("product_images") or []) if url
            ]
            if not saved_product_images and msg.get("product_image_url"):
                saved_product_images = [msg["product_image_url"]]
            if saved_product_images:
                saved_product_caption = msg.get("product_image_caption") or ""
                if len(saved_product_images) == 1:
                    st.image(
                        saved_product_images[0],
                        caption=saved_product_caption or None,
                        width=240,
                    )
                else:
                    def _saved_image_caption(idx, _url):
                        if saved_product_caption:
                            return (
                                f"{saved_product_caption} "
                                f"({idx}/{len(saved_product_images)})"
                            )
                        return f"({idx}/{len(saved_product_images)})"

                    render_product_images_grid(
                        saved_product_images,
                        caption_formatter=_saved_image_caption,
                        width=190,
                        columns_per_row=3,
                    )

            if msg.get("sources"):
                _render_used_sources(msg["sources"])

    # حاوية محجوزة لعرض الرسائل الجديدة فوق مربع الإدخال مباشرة،
    # حتى يبقى مربع الإدخال آخر عنصر في تبويب المحادثة.
    chat_reply_container = st.container()

    # === شريط إدخال المحادثة (آخر عنصر داخل التبويب) ===
    prompt = st.chat_input(
        "اكتب سؤالك هنا (أو اسأل عن الأسعار والعروض والصور)...",
        key="main_chat_input",
    )

is_example = False
analyze_requested = bool(st.session_state.get("analyze_image_now", False))

if st.session_state.get("selected_example"):
    prompt = st.session_state.selected_example
    st.session_state.selected_example = None
    is_example = True

elif analyze_requested:
    if uploaded_file is not None and not prompt:
        prompt = (
            "افحص هذه الصورة: ما نوع السمكة أو المشكلة "
            "أو الطحالب الظاهرة فيها؟ وما النصائح والإسعافات "
            "المناسبة؟ اذكر حدود التشخيص إذا لم تكن الصورة كافية."
        )

# لا نسمح ببقاء طلب تحليل الصورة معلقًا
st.session_state.analyze_image_now = False

# === معالجة السؤال ===
if prompt:
    with chat_reply_container:

        img_bytes = None
        img_mime = None

        # لا نرفق الصورة تلقائيًا مع الأسئلة الجاهزة
        if uploaded_file is not None and not is_example:
            img_bytes = uploaded_file.getvalue()
            img_mime = uploaded_file.type or "image/jpeg"

            # تغيير مفتاح أداة الرفع لتفريغ الصورة بعد استخدامها
            st.session_state.uploader_key = st.session_state.get("uploader_key", 0) + 1

        # === تسجيل السؤال ===
        try:
            log_question_to_sheet(
                ORDER_WEBHOOK_URL,
                prompt,
                has_image=bool(img_bytes),
            )
        except Exception as exc:
            print(f"Question logging failed: {type(exc).__name__}")

        # سجل المحادثة السابق (بدون السؤال الحالي) لتمريره لمحرك الاسترجاع
        # وللحراس ولسياق المحادثة: آخر 12 رسالة (6 أدوار) للحفاظ على المتابعة.
        history_for_retrieval = [
            {"role": m.get("role"), "content": m.get("content", "")}
            for m in st.session_state.messages[-12:]
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]

        # === حفظ رسالة العميل ===
        st.session_state.messages.append({
            "role": "user",
            "content": prompt,
            "image_bytes": img_bytes,
            "image_mime": img_mime,
        })

        with st.chat_message("user"):
            if img_bytes:
                st.image(img_bytes, width=240)
            st.markdown(prompt)

        # === تجهيز المعرفة والسياق وقائمة الأسعار المحدّثة ===
        relevant_kb, kb_result = _retrieve_knowledge(
            prompt,
            max_chars=4000,
            history=history_for_retrieval,
        )
        kb_sources = list(kb_result.sources)

        # تحديث المخزون مباشرة قبل كل سؤال حتى لا يبقى النص القديم من الجلسة السابقة.
        fetched_items = (
            load_inventory_from_sheet(SHEET_CSV_URL) if SHEET_CSV_URL else []
        )
        if fetched_items:
            inventory_items = fetched_items
        else:
            inventory_items = st.session_state.get("inventory_items") or []
        st.session_state["inventory_items"] = inventory_items
        if inventory_items:
            current_inventory_text = build_inventory_text(inventory_items, max_chars=60000)
        else:
            current_inventory_text = st.session_state.get("inventory_text") or ""

        st.session_state["inventory_text"] = current_inventory_text
        globals()["inventory_text"] = current_inventory_text

        # نسخة مرشّحة مختصرة من المخزون لموجّه النموذج فقط (حد ~4500 حرف)
        # لتقليل استهلاك حدود النماذج المجانية؛ القائمة الكاملة تبقى للحراس والتبويب.
        prompt_inventory_text = build_prompt_inventory_text(
            inventory_items,
            prompt,
            history=history_for_retrieval,
            max_chars=INVENTORY_PROMPT_MAX_CHARS,
        )

        # حراس الرد المباشر من الشيت قبل استدعاء النموذج:
        # رفيق الرعاية بعد الشراء، ثم الأسماك الحية، الطيور الحية، الطعام حسب
        # نوع الحيوان، الحيوانات غير المباعة حية، ثم «جهّز لي الحوض»،
        # ثم الردود المحددة النطاق.
        guard_reply = None
        setup_plan = None
        if not img_bytes:
            care_reply, _care_plan = build_care_guard(
                inventory_items,
                WHATSAPP_NUMBER,
                prompt,
                history=history_for_retrieval,
            )
            if care_reply:
                guard_reply = care_reply
            elif is_live_fish_intent(prompt):
                guard_reply = build_live_fish_reply(
                    inventory_items,
                    WHATSAPP_NUMBER,
                    prompt,
                    history=history_for_retrieval,
                )
            elif is_live_bird_intent(prompt):
                guard_reply = build_live_bird_reply(
                    inventory_items,
                    WHATSAPP_NUMBER,
                    prompt,
                    history=history_for_retrieval,
                )
            elif is_food_query_intent(prompt):
                guard_reply = build_food_reply(
                    inventory_items,
                    WHATSAPP_NUMBER,
                    prompt,
                    history=history_for_retrieval,
                )
            elif is_no_sale_animal_intent(prompt):
                guard_reply = build_no_sale_animal_reply(
                    inventory_items,
                    WHATSAPP_NUMBER,
                    prompt,
                    history=history_for_retrieval,
                )
            else:
                guard_reply, setup_plan = build_setup_guard(
                    inventory_items,
                    WHATSAPP_NUMBER,
                    prompt,
                    history=history_for_retrieval,
                )
                if not guard_reply:
                    guard_reply = build_product_features_reply(
                        inventory_items,
                        WHATSAPP_NUMBER,
                        prompt,
                        history=history_for_retrieval,
                    )
                if not guard_reply:
                    guard_reply = build_scoped_catalog_reply(
                        inventory_items,
                        WHATSAPP_NUMBER,
                        prompt,
                        history=history_for_retrieval,
                    )

        system_prompt = build_system_prompt(
            relevant_kb,
            inventory_text=prompt_inventory_text,
            channel="app",
            has_image=bool(img_bytes),
            conversation_context=build_conversation_context(history_for_retrieval),
        )

        # نافذة سجل النموذج: حتى 21 رسالة و~8000 حرف مع الاحتفاظ بآخر 4 رسائل على الأقل.
        recent_msgs = select_recent_messages(
            st.session_state.messages,
            max_messages=DEFAULT_MODEL_HISTORY_MESSAGES,
            max_chars=DEFAULT_MODEL_HISTORY_MAX_CHARS,
            min_messages=DEFAULT_MODEL_HISTORY_MIN_MESSAGES,
        )

        # === صورة المنتج المطابق (عند السؤال عن المنتج أو متابعة مثل «عايز الصورة») ===
        product_image_item = None
        try:
            product_image_item = resolve_product_image_item(
                prompt,
                inventory_items,
                history=history_for_retrieval,
                fallback_item=st.session_state.get("last_product_image_item"),
            )
        except Exception as exc:
            logging.warning(
                "Product image resolution failed: %s",
                safe_error_summary(exc),
            )
        if product_image_item is not None:
            st.session_state["last_product_image_item"] = product_image_item
        product_image_urls = (
            get_item_image_urls(product_image_item)
            if product_image_item
            else []
        )
        displayed_product_image_urls = product_image_urls
        product_image_url = (
            product_image_urls[0] if product_image_urls else ""
        )
        product_image_caption = (
            format_product_image_caption(product_image_item)
            if product_image_url
            else ""
        )

        def _render_assistant_product_image():
            if not product_image_urls:
                return
            total_images = len(product_image_urls)
            if total_images == 1:
                caption = format_product_image_caption(
                    product_image_item, index=1, total=1
                )
                st.image(product_image_urls[0], caption=caption, width=260)
                return
            render_product_images_grid(
                product_image_urls,
                caption_formatter=lambda idx, _url: format_product_image_caption(
                    product_image_item, index=idx, total=total_images
                ),
                width=190,
                columns_per_row=3,
            )

        # === توليد رد المساعد ===
        with st.chat_message("assistant"):

            if guard_reply:
                full_text = guard_reply
                st.markdown(full_text)
                setup_item_ids = []
                if setup_plan is not None:
                    setup_item_ids = [
                        str(it.get("id"))
                        for it in setup_plan.items
                        if it.get("available") and it.get("id") is not None
                    ]
                if setup_item_ids:
                    setup_message_index = len(st.session_state.messages)
                    if st.button(
                        "➕ أضف التجهيزة إلى السلة",
                        key=f"setup_add_cart_{setup_message_index}",
                        use_container_width=True,
                    ):
                        _add_setup_items_to_cart(setup_item_ids)
                        st.success(
                            "✅ تمت إضافة أصناف التجهيزة إلى السلة — "
                            "راجع تبويب «المتوفر اليوم» لإتمام الطلب."
                        )
                _render_assistant_product_image()
                assistant_sources = [SHOP_CARD_SOURCE, SHEET_SOURCE]
                _render_used_sources(assistant_sources)
                st.session_state.messages.append({
                    "role": "assistant",
                    "content": full_text,
                    "sources": assistant_sources,
                    "product_image_url": product_image_url,
                    "product_images": displayed_product_image_urls,
                    "product_image_caption": product_image_caption,
                    "setup_item_ids": setup_item_ids,
                })

            elif not groq_client and not gemini_client:

                full_text = (
                    "عذراً، لم يتم ضبط مفاتيح التشغيل "
                    "في إعدادات التطبيق بعد."
                )

                st.error(full_text)

                st.session_state.messages.append({
                    "role": "assistant",
                    "content": full_text,
                })

            else:

                message_placeholder = st.empty()
                full_text = ""
                success = False

                # === المحاولة الأولى: Groq ===
                if groq_client:

                    try:
                        groq_messages = [
                            {
                                "role": "system",
                                "content": system_prompt
                            }
                        ]

                        for idx, item in enumerate(recent_msgs):

                            if (
                                idx == len(recent_msgs) - 1
                                and img_bytes
                            ):
                                b64_img = base64.b64encode(
                                    img_bytes
                                ).decode("ascii")

                                groq_messages.append({
                                    "role": "user",
                                    "content": [
                                        {
                                            "type": "text",
                                            "text": item["content"]
                                        },
                                        {
                                            "type": "image_url",
                                            "image_url": {
                                                "url": (
                                                    f"data:{img_mime};"
                                                    f"base64,{b64_img}"
                                                )
                                            }
                                        }
                                    ]
                                })

                            else:
                                groq_messages.append({
                                    "role": item["role"],
                                    "content": item["content"]
                                })

                        models_list = get_active_groq_models(
                            groq_client,
                            vision_only=bool(img_bytes)
                        )

                        for current_model in models_list:

                            try:
                                stream = (
                                    groq_client.chat.completions.create(
                                        model=current_model,
                                        messages=groq_messages,
                                        temperature=0.3,
                                        stream=True
                                    )
                                )

                                candidate_text = ""

                                for chunk in stream:
                                    if not chunk.choices:
                                        continue

                                    delta = chunk.choices[0].delta.content

                                    if isinstance(delta, str) and delta:
                                        candidate_text += delta

                                        message_placeholder.markdown(
                                            candidate_text + "▌"
                                        )

                                if candidate_text.strip():
                                    full_text = candidate_text
                                    message_placeholder.markdown(full_text)
                                    success = True
                                    break

                            except Exception as exc:
                                logging.warning(
                                    "Groq model failed (%s): %s",
                                    current_model,
                                    safe_error_summary(exc),
                                )
                                continue

                    except Exception as exc:
                        logging.warning(
                            "Groq processing failed: %s",
                            safe_error_summary(exc),
                        )

                # === المحاولة الثانية: Gemini (احتياطي دائم حتى لو غاب Groq) ===
                if not success and gemini_client:

                    try:
                        contents = []

                        for idx, item in enumerate(recent_msgs):

                            role = (
                                "model"
                                if item["role"] == "assistant"
                                else "user"
                            )

                            parts = [
                                types.Part.from_text(
                                    text=item["content"]
                                )
                            ]

                            if (
                                idx == len(recent_msgs) - 1
                                and img_bytes
                            ):
                                parts.append(
                                    types.Part.from_bytes(
                                        data=img_bytes,
                                        mime_type=img_mime
                                    )
                                )

                            contents.append(
                                types.Content(
                                    role=role,
                                    parts=parts
                                )
                            )

                        for current_model in _GEMINI_FALLBACK_MODELS:

                            try:
                                response_stream = (
                                    gemini_client.models.generate_content_stream(
                                        model=current_model,
                                        contents=contents,
                                        config=types.GenerateContentConfig(
                                            system_instruction=system_prompt,
                                            temperature=0.3
                                        )
                                    )
                                )

                                candidate_text = ""

                                for chunk in response_stream:
                                    if chunk.text:
                                        candidate_text += chunk.text

                                        message_placeholder.markdown(
                                            candidate_text + "▌"
                                        )

                                if candidate_text.strip():
                                    full_text = candidate_text
                                    message_placeholder.markdown(full_text)
                                    success = True
                                    break

                            except Exception as exc:
                                logging.warning(
                                    "Gemini model failed (%s): %s",
                                    current_model,
                                    safe_error_summary(exc),
                                )
                                continue

                    except Exception as exc:
                        logging.warning(
                            "Gemini processing failed: %s",
                            safe_error_summary(exc),
                        )

                # === فشل جميع المحاولات ===
                if not success:

                    full_text = (
                        "عذراً، يوجد ضغط مؤقت على الخادم الآن. "
                        "يرجى المحاولة بعد قليل أو التواصل معنا "
                        "مباشرة عبر زر الواتساب بالأعلى."
                    )

                    message_placeholder.markdown(full_text)

                else:
                    # فحص برمجي للأسعار الواردة في رد النموذج ومطابقتها بالمخزون.
                    try:
                        price_check = sanitize_reply_prices(
                            full_text,
                            inventory_items,
                        )
                        if price_check.corrected:
                            full_text = price_check.text
                            message_placeholder.markdown(full_text)
                    except Exception as exc:
                        logging.warning(
                            "Reply price sanitization failed: %s",
                            safe_error_summary(exc),
                        )

                assistant_sources = kb_sources or [SHOP_CARD_SOURCE, SHEET_SOURCE]
                _render_used_sources(assistant_sources)
                if success:
                    _render_assistant_product_image()

                # === حفظ رد المساعد ===
                st.session_state.messages.append({
                    "role": "assistant",
                    "content": full_text,
                    "sources": assistant_sources,
                    "product_image_url": product_image_url if success else "",
                    "product_images": displayed_product_image_urls if success else [],
                    "product_image_caption": product_image_caption if success else "",
                })

    # حفظ تبادل الرسالة والرد نصياً في Upstash (اختياري، دون صور).
    if chat_store is not None and chat_key and st.session_state.messages:
        last_msg = st.session_state.messages[-1]
        if last_msg.get("role") == "assistant":
            _persist_chat_exchange(
                chat_store,
                chat_key,
                prompt,
                last_msg.get("content", ""),
            )


# ==========================================
# التبويب 2: العروض + الأكثر طلباً تلقائياً + الأقسام + سلة واتساب
# ==========================================
with tab_shop:
    head_c1, head_c2 = st.columns([3, 1])
    with head_c1:
        st.subheader("🛒 المتوفر اليوم في محل سوق الزينة")
    with head_c2:
        if st.button("🔄 تحديث القائمة", use_container_width=True):
            load_inventory_from_sheet.clear()
            st.session_state.pop("inventory_text", None)
            fresh_items = (
                load_inventory_from_sheet(SHEET_CSV_URL) if SHEET_CSV_URL else []
            )
            if fresh_items:
                st.session_state["inventory_items"] = fresh_items
            st.rerun()

    if "cart" not in st.session_state:
        st.session_state.cart = {}
    if "confirmed_wa_url" not in st.session_state:
        st.session_state.confirmed_wa_url = None
    if "confirmed_signature" not in st.session_state:
        st.session_state.confirmed_signature = None

    def render_product_card(it, key_prefix="main", show_orders_badge=False):
        with st.container(border=True):
            card_image_urls = get_item_image_urls(it)
            if card_image_urls:
                c_img, c_info, c_action = st.columns([1, 3, 1])
                with c_img:
                    st.image(card_image_urls[0], width=84)
                    if len(card_image_urls) > 1:
                        st.caption(f"🖼️ {len(card_image_urls)} صور")
            else:
                c_info, c_action = st.columns([3, 1])
            with c_info:
                badge = "🟢 متوفر" if it["available"] else "🔴 غير متوفر"
                price_display = f"{format_price(it['price'])} جنيه" if it["price"] > 0 else (it["raw_price"] or "تواصل للسعر")
                st.markdown(f"**{it['product']}** — `{price_display}` | {badge}")
                meta_parts = []
                if it["notes"]:
                    meta_parts.append(f"📌 {it['notes']}")
                if it["expiry"]:
                    meta_parts.append(f"⏳ ساري حتى {it['expiry']}")
                if show_orders_badge and it.get("effective_orders", 0) > 0:
                    meta_parts.append(f"⭐ طُلب {it['effective_orders']} مرة")
                if meta_parts:
                    st.caption("  •  ".join(meta_parts))
            with c_action:
                if it["available"]:
                    if key_prefix == "top":
                        cur = st.session_state.cart.get(it["id"], 0)
                        lbl = f"➕ أضف ({cur})" if cur > 0 else "➕ أضف للسلة"
                        if st.button(lbl, key=f"top_btn_{it['id']}", use_container_width=True):
                            new_val = cur + 1
                            st.session_state.cart[it["id"]] = new_val
                            st.session_state[f"qty_{it['id']}"] = new_val
                            st.rerun()
                    else:
                        current_qty = st.session_state.cart.get(it["id"], 0)
                        new_qty = st.number_input(
                            "الكمية",
                            min_value=0,
                            max_value=50,
                            value=current_qty,
                            step=1,
                            key=f"qty_{it['id']}"
                        )
                        if new_qty > 0:
                            st.session_state.cart[it["id"]] = new_qty
                        elif it["id"] in st.session_state.cart:
                            del st.session_state.cart[it["id"]]
            if len(card_image_urls) > 1:
                render_product_images_grid(
                    card_image_urls[1:],
                    width=120,
                    columns_per_row=4,
                )

    # تحويل قائمة المنتجات المحدّثة إلى نص وتخزينه للدردشة وبناء الـ System Prompt
    if inventory_items:
        built_inv_text = build_inventory_text(inventory_items, max_chars=60000)
        st.session_state["inventory_text"] = built_inv_text
        globals()["inventory_text"] = built_inv_text
    elif not st.session_state.get("inventory_text"):
        st.session_state["inventory_text"] = build_inventory_text([], max_chars=60000)

    if not SHEET_CSV_URL:
        st.info("لم يتم ربط رابط جدول الأسعار (`SHEET_CSV_URL`) في إعدادات `Secrets` بعد.")
    elif not inventory_items:
        st.warning("تعذّر قراءة المنتجات من الجدول. تأكد من صحة رابط `output=csv` وأن الصف الأول يحتوي على العناوين المطلوبة.")
    else:
        live_boost = get_live_order_boost()
        for it in inventory_items:
            it["effective_orders"] = it["orders"] + live_boost.get(it["product"], 0)
        non_offer_cats = list(dict.fromkeys(it["category"] for it in inventory_items if not is_offer_category(it["category"])))
        offer_cats = list(dict.fromkeys(it["category"] for it in inventory_items if is_offer_category(it["category"])))
        filter_options = ["الكل"] + (["🔥 العروض"] if offer_cats else []) + ["⭐ الأكثر طلباً"] + non_offer_cats

        f1, f2 = st.columns([1, 2])
        with f1:
            selected_cat = st.selectbox("القسم:", filter_options)
        with f2:
            search_q = st.text_input("ابحث عن سمكة أو منتج:", placeholder="مثلاً: جوبي، فايتر، سخان...")

        show_only_avail = st.checkbox("إظهار المتوفر فقط", value=True)

        def matches_filters(it):
            if show_only_avail and not it["available"]:
                return False
            if search_q and search_q.strip().lower() not in (it["product"] + " " + it["notes"] + " " + it["category"] + " " + str(it.get("aliases") or "")).lower():
                return False
            return True

        filtered_all = [it for it in inventory_items if matches_filters(it)]
        offers_list = [it for it in filtered_all if is_offer_category(it["category"])]
        most_requested = sorted(
            [it for it in filtered_all if it["available"] and not is_offer_category(it["category"]) and it["effective_orders"] > 0],
            key=lambda x: x["effective_orders"],
            reverse=True
        )[:4]

        shown_anything = False

        if selected_cat in ("الكل", "🔥 العروض") and offers_list:
            shown_anything = True
            st.markdown("#### 🔥 العروض الحالية")
            for it in offers_list:
                render_product_card(it, key_prefix="main")

        if selected_cat in ("الكل", "⭐ الأكثر طلباً"):
            if most_requested:
                shown_anything = True
                st.markdown("#### ⭐ الأكثر طلباً في محل سوق الزينة")
                for it in most_requested:
                    render_product_card(it, key_prefix="top", show_orders_badge=True)
            elif selected_cat == "⭐ الأكثر طلباً":
                shown_anything = True
                st.info("سيظهر هنا تلقائياً أكثر الأصناف طلباً بمجرد تسجيل أول طلبات العملاء.")

        if selected_cat not in ("🔥 العروض", "⭐ الأكثر طلباً"):
            regular_items = [
                it for it in filtered_all
                if not is_offer_category(it["category"]) and (selected_cat == "الكل" or it["category"] == selected_cat)
            ]
            grouped_cats = list(dict.fromkeys(it["category"] for it in regular_items))
            for cat_name in grouped_cats:
                shown_anything = True
                st.markdown(f"#### 📂 {cat_name}")
                for it in [x for x in regular_items if x["category"] == cat_name]:
                    render_product_card(it, key_prefix="main")

        if not shown_anything:
            st.info("لا توجد منتجات مطابقة لبحثك حالياً.")

        items_by_id = {it["id"]: it for it in inventory_items}
        active_cart = {k: v for k, v in st.session_state.cart.items() if k in items_by_id and v > 0}

        if active_cart:
            st.divider()
            st.subheader("🧾 سلة طلبك المبدئية")
            total_cost = 0.0
            order_lines = []
            ordered_product_names = []

            for item_id, qty in active_cart.items():
                it = items_by_id[item_id]
                sub = it["price"] * qty
                total_cost += sub
                sub_str = f" ({format_price(sub)} جنيه)" if it["price"] > 0 else ""
                line = f"- {it['product']} × {qty}{sub_str}"
                st.markdown(line)
                order_lines.append(line)
                ordered_product_names.append(it["product"])

            if total_cost > 0:
                st.success(f"**الإجمالي المبدئي:** {format_price(total_cost)} جنيه")

            wa_order_msg = (
                "السلام عليكم ورحمة الله وبركاته، محل سوق الزينة 🐠\n"
                "أرغب في طلب الأصناف التالية:\n"
                + "\n".join(order_lines)
                + (f"\n\nالإجمالي المبدئي: {format_price(total_cost)} جنيه" if total_cost > 0 else "")
                + "\nيرجى تأكيد التوفر وموعد الاستلام/التوصيل."
            )
            wa_url = f"https://wa.me/{WHATSAPP_NUMBER}?text={quote(wa_order_msg)}"
            cart_signature = tuple(sorted(active_cart.items()))

            b1, b2 = st.columns([3, 1])
            with b1:
                if st.session_state.confirmed_signature == cart_signature and st.session_state.confirmed_wa_url:
                    st.link_button(
                        "💬 اضغط هنا لإرسال الطلبية عبر واتساب الآن",
                        st.session_state.confirmed_wa_url,
                        use_container_width=True
                    )
                else:
                    if st.button("✅ تجهيز الطلبية للإرسال عبر واتساب", use_container_width=True):
                        log_order_to_sheet(ORDER_WEBHOOK_URL, ordered_product_names)
                        st.session_state.confirmed_wa_url = wa_url
                        st.session_state.confirmed_signature = cart_signature
                        st.rerun()
            with b2:
                if st.button("🗑️ إفراغ السلة", use_container_width=True):
                    st.session_state.cart = {}
                    st.session_state.confirmed_wa_url = None
                    st.session_state.confirmed_signature = None
                    st.rerun()


# ==========================================
# التبويب 3: حاسبة الحوض والمعدات
# ==========================================

with tab_calc:
    st.subheader("🧮 احسب سعة حوضك والمعدات المناسبة")

    # === أبعاد الحوض ===
    c1, c2, c3 = st.columns(3)

    with c1:
        length_cm = st.number_input(
            "الطول (سم)",
            min_value=15,
            max_value=300,
            value=60,
            step=5
        )

    with c2:
        width_cm = st.number_input(
            "العرض (سم)",
            min_value=15,
            max_value=150,
            value=30,
            step=5
        )

    with c3:
        height_cm = st.number_input(
            "الارتفاع (سم)",
            min_value=15,
            max_value=150,
            value=40,
            step=5
        )

    # === نوع الحوض ===
    tank_type = st.radio(
        "نوع الأسماك أو الحوض:",
        [
            "أسماك استوائية عادية",
            "جولدن فيش",
            "سيكليد أفريقي",
            "فايتر",
            "جمبري",
            "أسماك مياه باردة أخرى"
        ],
        horizontal=True
    )

    # === درجات الحرارة ===
    with st.expander("🌡️ إعدادات درجة الحرارة", expanded=True):
        temp_c1, temp_c2 = st.columns(2)

        with temp_c1:
            room_temp = st.number_input(
                "أقل درجة حرارة متوقعة للغرفة (°م)",
                min_value=5.0,
                max_value=40.0,
                value=20.0,
                step=1.0
            )

        with temp_c2:
            target_temp = st.number_input(
                "درجة حرارة الماء المستهدفة (°م)",
                min_value=10.0,
                max_value=35.0,
                value=25.0,
                step=1.0
            )

    # === حساب الحجم ===
    gross_liters = (
        length_cm * width_cm * height_cm
    ) / 1000

    liters = round(gross_liters, 1)
    gallons = round(liters * 0.264172, 1)

    st.caption(
        "الحجم المعروض هندسي تقريبي قبل خصم الرمل والديكور "
        "والمسافة الفارغة أعلى الحوض."
    )

    # === تقدير السخان ===
    temp_difference = target_temp - room_temp

    standard_heaters = [25, 50, 75, 100, 150, 200, 300]

    heater_watt = None
    heater_tip = ""

    if temp_difference <= 0:
        heater_tip = (
            "درجة حرارة الغرفة تساوي أو تتجاوز درجة الماء المستهدفة. "
            "قد لا تحتاج إلى سخان، لكن راقب حرارة الماء بترمومتر."
        )

    elif temp_difference <= 5:
        required_watt = liters

        heater_watt = next(
            (
                watt for watt in standard_heaters
                if watt >= required_watt
            ),
            None
        )

        if heater_watt:
            heater_tip = (
                "تقدير مبدئي على أساس نحو 1 واط لكل لتر "
                "عندما يكون فرق الحرارة في حدود 5 درجات. "
                "تحقق من جدول الشركة المصنعة."
            )
        else:
            heater_tip = (
                "الحوض يحتاج قدرة أكبر من الخيارات المفردة المعروضة. "
                "راجع جدول الشركة المصنعة، وقد يكون استخدام سخانين "
                "مناسبين لتوزيع الحرارة."
            )

    else:
        heater_tip = (
            "فرق الحرارة أكبر من 5 درجات؛ لا يمكن تحديد قدرة السخان "
            "بقاعدة واط لكل لتر وحدها. راجع جدول الشركة المصنعة "
            "حسب حجم الماء وفرق الحرارة وظروف الحوض."
        )

    # === تقدير الفلتر ===
    if tank_type == "جولدن فيش":
        filter_min = int(liters * 6)
        filter_max = int(liters * 8)
        filter_tip = (
            "ترشيح بيولوجي قوي مع سعة مناسبة لميديا الفلتر، "
            "ومتابعة الأمونيا والنتريت والنترات."
        )

    elif tank_type == "سيكليد أفريقي":
        filter_min = int(liters * 6)
        filter_max = int(liters * 8)
        filter_tip = (
            "فلتر قوي بترشيح ميكانيكي وبيولوجي جيد، "
            "مع مراعاة نوع السيكليد والحمل الحيوي."
        )

    elif tank_type in ("فايتر", "جمبري"):
        filter_min = int(liters * 2)
        filter_max = int(liters * 3)
        filter_tip = (
            "اختر فلترًا بتيار هادئ، مع حماية مدخل الفلتر "
            "بإسفنجة مناسبة، خصوصًا لحماية صغار الجمبري."
        )

    else:
        filter_min = int(liters * 4)
        filter_max = int(liters * 6)
        filter_tip = (
            "يمكن اختيار فلتر مناسب بمعدل دوران مبدئي "
            "مع توفير مساحة كافية للميديا البيولوجية."
        )

    # === تغيير المياه ===
    weekly_change = round(liters * 0.25, 1)

    # === عرض النتائج ===
    st.divider()

    m1, m2, m3 = st.columns(3)

    m1.metric(
        "💧 السعة الهندسية",
        f"{liters} لتر",
        f"≈ {gallons} جالون أمريكي"
    )

    m2.metric(
        "🌡️ فرق الحرارة",
        f"{round(temp_difference, 1)} °م"
    )

    m3.metric(
        "⚙️ معدل دوران الفلتر",
        f"{filter_min}-{filter_max}",
        "لتر / ساعة (تقديري)"
    )

    if heater_watt:
        st.info(
            f"🌡️ **السخان التقديري:** {heater_watt} واط\n\n"
            f"💡 {heater_tip}"
        )
    else:
        st.warning(
            f"🌡️ **لم نحدد قدرة سخان نهائية.**\n\n"
            f"{heater_tip}"
        )

    st.info(
        f"⚙️ **نصيحة الفلترة:** {filter_tip}\n\n"
        f"🚿 **تغيير مبدئي للمياه:** حوالي {weekly_change} لتر "
        "أسبوعيًا (25% من الحجم الهندسي)، "
        "ويُعدّل حسب اختبارات الماء والحمل الحيوي."
    )

    st.caption(
        "معدل دوران الفلتر هو معدل اسمي تقريبي؛ "
        "التدفق الفعلي قد يقل بعد تركيب الميديا وامتلائها."
    )

    # === رسالة واتساب ===
    heater_text = (
        f"سخان {heater_watt} واط"
        if heater_watt
        else "تحديد قدرة السخان المناسبة حسب فرق الحرارة"
    )

    wa_calc_text = (
        "السلام عليكم ورحمة الله وبركاته، محل سوق الزينة 🐠\n"
        f"لدي حوض مقاس {length_cm}×{width_cm}×{height_cm} سم "
        f"(حجم هندسي {liters} لتر).\n"
        f"نوع الحوض: {tank_type}\n"
        f"أقل حرارة للغرفة: {room_temp}°م\n"
        f"حرارة الماء المستهدفة: {target_temp}°م\n"
        "أرغب في الاستفسار عن توفر وأسعار:\n"
        f"- {heater_text}\n"
        f"- فلتر بمعدل دوران {filter_min}-{filter_max} لتر/ساعة\n"
        "- مزيل كلور مناسب.\n"
        "يرجى مساعدتي في اختيار المعدات المناسبة."
    )

    st.link_button(
        "🛒 اطلب هذه المعدات عبر واتساب المحل",
        f"https://wa.me/{WHATSAPP_NUMBER}?text={quote(wa_calc_text)}",
        use_container_width=True
    )

FISH_DB = {
    "جولدن فيش (Goldfish)": {
        "temp": (18, 22),
        "min_l": 50,
        "coldwater": True,
        "peaceful": True,
        "note": "سمك مياه باردة يحتاج حوضاً كبيراً (40-60 لتراً للسمكة الواحدة) وفلترة قوية، ولا يُجمع مع الأسماك الاستوائية."
    },
    "جوبي (Guppy)": {
        "temp": (24, 27),
        "min_l": 30,
        "coldwater": False,
        "peaceful": True,
        "note": "سمك استوائي مسالم مناسب للمبتدئين والأحواض الجماعية؛ يُفضّل نسبة ذكر واحد لكل 2-3 إناث."
    },
    "مولي (Molly)": {
        "temp": (24, 28),
        "min_l": 50,
        "coldwater": False,
        "peaceful": True,
        "note": "سمك استوائي مسالم ونشيط يتوافق مع الجوبي والبلاتي."
    },
    "بلاتي (Platy)": {
        "temp": (23, 26),
        "min_l": 40,
        "coldwater": False,
        "peaceful": True,
        "note": "سمك استوائي مسالم وقوي التحمل ومناسب للمبتدئين."
    },
    "فايتر / بيتا (Betta)": {
        "temp": (25, 27),
        "min_l": 15,
        "coldwater": False,
        "peaceful": False,
        "note": "الذكر يُربّى منفرداً في حوض بفلتر هادئ وسخان؛ لا يُجمع ذكران ولا يُوضع مع قاضمي الزعانف."
    },
    "أنجل فيش (Angelfish)": {
        "temp": (25, 28),
        "min_l": 90,
        "coldwater": False,
        "peaceful": False,
        "note": "استوائي شبه عدواني يحتاج حوضاً مرتفعاً (80-100 لتر فأكثر) وقد يفترس الأسماك الصغيرة جداً عند البلوغ."
    },
}


# ==========================================
# التبويب 4: أداة فحص توافق الأسماك
# ==========================================

with tab_compat:
    st.subheader("🐠 اختبر توافق الأسماك قبل الشراء")

    selected_fish = st.multiselect(
        "اختر نوعًا أو أكثر من القائمة:",
        options=list(FISH_DB.keys()),
        placeholder="اضغط لاختيار أنواع الأسماك...",
    )

    if len(selected_fish) == 1:
        name = selected_fish[0]
        info = FISH_DB.get(name, {})

        temp = info.get("temp")
        min_l = info.get("min_l")
        note = info.get("note", "لا توجد ملاحظات مسجلة لهذا النوع.")

        st.info(f"**{name}**")

        if (
            isinstance(temp, (list, tuple))
            and len(temp) == 2
            and all(
                isinstance(x, (int, float)) and not isinstance(x, bool)
                for x in temp
            )
        ):
            st.markdown(
                f"- **🌡️ نطاق الحرارة المسجل:** من **{temp[0]}** إلى **{temp[1]}°م**"
            )
        else:
            st.warning("نطاق الحرارة غير متوفر أو غير صالح في قاعدة البيانات.")

        if (
            isinstance(min_l, (int, float))
            and not isinstance(min_l, bool)
            and min_l > 0
        ):
            st.markdown(
                f"- **📐 الحجم المبدئي المسجل للحوض:** {min_l} لتر"
            )
        else:
            st.warning("لا تتوفر قيمة صالحة لحجم الحوض في قاعدة البيانات.")

        st.markdown(f"- **📌 ملاحظات:** {note}")

    elif len(selected_fish) > 1:
        temps = []
        max_min_l = 0
        warnings = []
        issues = []
        has_cold = False
        has_tropical = False

        for name in selected_fish:
            info = FISH_DB.get(name, {})
            temp = info.get("temp")
            min_l = info.get("min_l")
            coldwater = bool(info.get("coldwater", False))
            peaceful = bool(info.get("peaceful", True))

            if coldwater:
                has_cold = True
            else:
                has_tropical = True

            if (
                isinstance(temp, (list, tuple))
                and len(temp) == 2
                and all(
                    isinstance(x, (int, float)) and not isinstance(x, bool)
                    for x in temp
                )
            ):
                temps.append((name, temp[0], temp[1]))

            if (
                isinstance(min_l, (int, float))
                and not isinstance(min_l, bool)
                and min_l > 0
            ):
                max_min_l = max(max_min_l, min_l)

            if not peaceful:
                warnings.append(
                    f"⚠️ **{name}** شبه عدواني أو إقليمي؛ راقب سلوكه مع بقية الأسماك."
                )

        if has_cold and has_tropical:
            issues.append(
                "تم الجمع بين أسماك مياه باردة وأسماك استوائية؛ يُنصح بالفصل لاختلاف الحرارة والبيئة."
            )

        temp_range = None
        if temps:
            overlap_low = max(t[1] for t in temps)
            overlap_high = min(t[2] for t in temps)
            if overlap_low <= overlap_high:
                temp_range = (overlap_low, overlap_high)
            else:
                warnings.append(
                    "⚠️ لا يوجد نطاق حرارة مشترك مريح بين جميع الأنواع المختارة."
                )

        min_l = max_min_l if max_min_l > 0 else None

        if (
            "check_compatibility" in globals()
            and callable(globals()["check_compatibility"])
        ):
            result = check_compatibility(selected_fish)
            if isinstance(result, (list, tuple)) and len(result) == 4:
                extra_issues, extra_warnings, extra_temp_range, extra_min_l = result
                issues.extend(extra_issues or [])
                warnings.extend(extra_warnings or [])

                if (
                    isinstance(extra_temp_range, (list, tuple))
                    and len(extra_temp_range) == 2
                    and all(
                        isinstance(x, (int, float)) and not isinstance(x, bool)
                        for x in extra_temp_range
                    )
                ):
                    temp_range = extra_temp_range

                if (
                    isinstance(extra_min_l, (int, float))
                    and not isinstance(extra_min_l, bool)
                    and extra_min_l > 0
                ):
                    min_l = max(min_l or 0, extra_min_l)

        issues = list(dict.fromkeys(issues or []))
        warnings = list(dict.fromkeys(warnings or []))

        for issue in issues:
            st.error(f"⛔ {issue}")

        for warning in warnings:
            st.warning(warning)

        if not issues and not warnings:
            st.success(
                "✅ الأنواع المختارة متوافقة مبدئياً من حيث الحرارة والطباع "
                "بشرط توفير مساحة وحجم حوض مناسبين."
            )

        st.caption(
            "هذه النتيجة لا تعني ضمان التوافق الكامل؛ "
            "يجب مراعاة السلوك والحجم البالغ ومتطلبات الماء."
        )

        # === نطاق الحرارة ===
        valid_temp_range = (
            isinstance(temp_range, (list, tuple))
            and len(temp_range) == 2
            and all(
                isinstance(x, (int, float)) and not isinstance(x, bool)
                for x in temp_range
            )
            and temp_range[0] <= temp_range[1]
        )

        if valid_temp_range:
            st.markdown(
                f"- **🌡️ نطاق الحرارة المشترك المسجل:** "
                f"من **{temp_range[0]}** إلى **{temp_range[1]}°م**"
            )
        else:
            st.warning(
                "لا يمكن تحديد نطاق حرارة مشترك موثوق "
                "بناءً على البيانات الحالية."
            )

        # === حجم الحوض ===
        if (
            isinstance(min_l, (int, float))
            and not isinstance(min_l, bool)
            and min_l > 0
        ):
            st.markdown(
                f"- **📐 الحد الأدنى المقترح لحجم الحوض:** **{min_l} لتر** فأكثر"
            )
            st.caption(
                "هذا الرقم لا يمثل ضمانًا لكفاية الحوض؛ "
                "يجب مراجعة أبعاد الحوض وعدد الأسماك وحجمها عند البلوغ."
            )
        else:
            st.warning(
                "لا يمكن تحديد حجم حوض مبدئي موثوق "
                "بسبب نقص البيانات أو عدم صلاحيتها."
            )

        # === ملاحظات الأنواع ===
        with st.expander("📋 ملاحظات سريعة عن كل نوع اخترته"):
            for name in selected_fish:
                info = FISH_DB.get(name, {})
                note = info.get(
                    "note",
                    "لا توجد ملاحظات مسجلة لهذا النوع."
                )
                st.markdown(f"- **{name}:** {note}")

        # === رسالة واتساب ===
        wa_compat_text = (
            "السلام عليكم ورحمة الله وبركاته، محل سوق الزينة 🐠\n"
            "أرغب في الاستفسار عن توفر وأسعار الأنواع التالية:\n"
            f"{'، '.join(selected_fish)}\n"
            "وأرغب في معرفة مدى ملاءمتها للتربية معًا."
        )

        st.link_button(
            "💬 استفسر عن توفر هذه الأنواع عبر واتساب",
            f"https://wa.me/{WHATSAPP_NUMBER}?text={quote(wa_compat_text)}",
            use_container_width=True
        )
