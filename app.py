import os
import streamlit as st
from pypdf import PdfReader
from groq import Groq
from google import genai
from google.genai import types

# === عدّل رقم واتساب المحل هنا (بكود الدولة بدون +) ===
WHATSAPP_NUMBER = "201063512728"
WHATSAPP_URL = f"https://wa.me/{WHATSAPP_NUMBER}?text=السلام%20عليكم%20ورحمة%20الله%20وبركاته،%20أرغب%20في%20الاستفسار%20من%20محل%20سوق%20الزينة"

st.set_page_config(
    page_title="مساعد محل سوق الزينة الذكي",
    page_icon="🐠",
    layout="centered"
)

st.markdown("""
<style>
html, body, [class*="css"], .stApp, .stMarkdown, .stChatMessage, textarea, input, button, a {
    direction: rtl !important;
    text-align: right !important;
}
h1, .subtitle {
    text-align: center !important;
}
.stButton > button, .stLinkButton > a {
    width: 100%;
    text-align: center !important;
    justify-content: center !important;
    border-radius: 10px !important;
}
</style>
""", unsafe_allow_html=True)

@st.cache_resource
def load_all_references():
    docs = {}
    ignored_files = {"requirements.txt", "readme.md"}
    search_dirs = [".", "references"]
    seen_paths = set()

    for folder in search_dirs:
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            if fname.lower() in ignored_files or fname.startswith("."):
                continue
            fpath = os.path.join(folder, fname)
            if not os.path.isfile(fpath) or fpath in seen_paths:
                continue
            seen_paths.add(fpath)

            if fname.lower().endswith(".txt"):
                with open(fpath, "r", encoding="utf-8") as f:
                    text = f.read().strip()
                if text:
                    docs[fname] = f"=== مرجع: {fname} ===\n{text}"
            elif fname.lower().endswith(".pdf"):
                reader = PdfReader(fpath)
                pages_text = [page.extract_text() or "" for page in reader.pages]
                text = "\n".join(pages_text).strip()
                if text:
                    docs[fname] = f"=== مرجع PDF: {fname} ===\n{text}"

    return docs

@st.cache_data(ttl=3600)
def get_active_groq_models(_client):
    try:
        models_resp = _client.models.list()
        excluded = (
            "whisper", "tts", "playai", "orpheus", "guard",
            "safeguard", "embed", "rerank", "moderation", "audio"
        )
        active = [
            m.id for m in models_resp.data
            if not any(bad in m.id.lower() for bad in excluded)
        ]
        priority = ("llama-4", "qwen", "gpt-oss", "llama", "kimi", "deepseek", "gemma", "mistral")
        def sort_key(mid):
            ml = mid.lower()
            for idx, kw in enumerate(priority):
                if kw in ml:
                    return (idx, ml)
            return (len(priority), ml)
        return sorted(active, key=sort_key)[:4]
    except Exception:
        return []

docs_dict = load_all_references()

def select_relevant_knowledge(user_query, max_chars=10000):
    q = user_query.lower()
    selected = []
    used_keys = set()

    for k, v in docs_dict.items():
        if "shop" in k.lower() or "01_" in k.lower():
            selected.append(v)
            used_keys.add(k)

    routes = [
        (["قط", "قطة", "قطط", "كلب", "طائر", "طيور", "بادجي", "كوكتيل", "كناري", "روز", "سلحفاة", "سلحفاتي", "سلاحف", "تطعيم", "ديدان", "سام", "أطعمة"],
         ["pet", "cat", "bird", "03_", "06_"]),
        (["مرض", "أمراض", "علاج", "نقط", "بيضاء", "تعفن", "زعانف", "فطريات", "استسقاء", "مثانة", "تأقلم", "مات", "خمول"],
         ["disease", "05_", "02_"]),
        (["فلتر", "فلاتر", "ميديا", "سيراميك", "فحم", "دورة", "نيتروجين", "أمونيا", "نيتريت", "نيترات", "كلور", "حموضة", "ph", "عسر", "تغيير", "كيمياء"],
         ["water", "filtration", "07_", "02_"]),
        (["نبات", "نباتات", "مزروع", "طحالب", "طحلب", "إضاءة", "انارة", "تربة", "سماد", "تسميد", "co2", "أنوبیاس", "جافا", "عكر", "أخضر"],
         ["planted", "algae", "08_"]),
        (["أكل", "طعام", "تغذية", "إطعام", "صيام", "أرتيميا", "تفريخ", "تزاوج", "بيض", "ولادة", "حامل", "زريعة", "صغار", "ذكر", "أنثى"],
         ["nutrition", "breeding", "09_"]),
        (["حساب", "سعة", "لتر", "سخان", "واط", "حجر", "ملح", "كهرباء", "انقطاع", "صيف", "حر", "تبريد", "مروحة", "شتاء", "ثلج"],
         ["equipment", "emergencies", "10_"]),
        (["سمك", "أسماك", "حوض", "أحواض", "جولدن", "جوبي", "فايتر", "بيتا", "مولي", "بلاتي", "أنجل", "أوسكار", "بليكو", "نيون", "تايجر", "سيكليد", "توافق"],
         ["fish", "compat", "02_", "04_"]),
        (["جمبري", "روبيان", "شريمب", "شرمب", "قواقع", "قوقعة", "حلزون", "نيرايت", "أمانو", "تشيري", "انسلاخ", "نحاس", "لافقاريات"],
         ["shrimp", "snails", "11_"]),
        (["مالح", "مالحة", "بحري", "بحرية", "شعاب", "مرجان", "مرجانية", "نيمو", "مهرج", "تانج", "ملوحة", "سكيمر", "سامب", "ريف", "reef", "ro"],
         ["marine", "reef", "12_"]),
    ]

    for keywords, file_tags in routes:
        if any(w in q for w in keywords):
            for k, v in docs_dict.items():
                if k not in used_keys and any(t in k.lower() for t in file_tags):
                    selected.append(v)
                    used_keys.add(k)

    if len(selected) <= 1:
        for k, v in docs_dict.items():
            if k not in used_keys:
                selected.append(v)

    combined = "\n\n".join(selected)
    return combined[:max_chars]

def build_system_prompt(knowledge_text):
    return f"""
أنت المساعد الذكي الرسمي المسجل باسم «محل سوق الزينة» المتخصص في أسماك الزينة والحيوانات الأليفة ومستلزماتها.

قواعد العمل الإلزامية:
1. الهوية والأسلوب: خاطب العميل بلطف ووضوح باللغة العربية الفصحى المبسطة، وعرّف نفسك دائماً كمساعد «محل سوق الزينة».
2. الاعتماد على المراجع والدقة: استند أولاً إلى قاعدة المعرفة المرفقة أدناه، ويمكنك استكمال التفاصيل العلمية الدقيقة في أسماك الزينة والحيوانات الأليفة عند الحاجة، مع ذكر الأرقام بدقة (درجة الحرارة، حجم الحوض، التوافق، ونظام التغذية).
3. الأمان البيطري: في الحالات الخطيرة أو الطارئة، قدّم الإسعاف الأولي الآمن فقط ووجّه العميل فوراً لزيارة طبيب بيطري مختص، ولا تصف أبداً أدوية بشرية أو جرعات عشوائية.
4. الأسعار والتوفر: لا تخمّن أي سعر أو توفر منتج غير مذكور في ملفات المحل؛ بل وجّه العميل بلطف للتواصل مباشرة مع إدارة «محل سوق الزينة» عبر زر الواتساب الموجود أعلى الصفحة.
5. التنظيم: اعرض الإجابة في نقاط واضحة ومباشرة وسهلة القراءة.

--- قاعدة المعرفة المعتمدة لمحل سوق الزينة ---
{knowledge_text}
"""

groq_api_key = st.secrets.get("GROQ_API_KEY") if "GROQ_API_KEY" in st.secrets else os.environ.get("GROQ_API_KEY")
gemini_api_key = st.secrets.get("GEMINI_API_KEY") if "GEMINI_API_KEY" in st.secrets else os.environ.get("GEMINI_API_KEY")

groq_client = Groq(api_key=groq_api_key) if groq_api_key else None
gemini_client = genai.Client(api_key=gemini_api_key) if gemini_api_key else None

st.title("🐠🐾 مساعد محل سوق الزينة الذكي")
st.markdown(
    '<p class="subtitle">مرحباً بك في محل سوق الزينة! اسأل عن أسماك الزينة، تأسيس الأحواض، توافق الأنواع، ورعاية القطط وطيور الزينة والسلاحف.</p>',
    unsafe_allow_html=True
)

# شريط الأزرار العلوي: واتساب المحل + محادثة جديدة
top_col1, top_col2 = st.columns(2)
with top_col1:
    st.link_button("💬 تواصل معنا عبر واتساب", WHATSAPP_URL, use_container_width=True)
with top_col2:
    if st.button("🔄 محادثة جديدة", use_container_width=True):
        st.session_state.messages = []
        st.session_state.selected_example = None
        st.rerun()

st.divider()

if "messages" not in st.session_state:
    st.session_state.messages = []

if "selected_example" not in st.session_state:
    st.session_state.selected_example = None

if len(st.session_state.messages) == 0:
    examples = [
        "هل يمكنني تربية سمكة الجولدن فيش مع الجوبي في نفس الحوض؟",
        "كيف أجهّز حوض سمك جديد قبل وضع الأسماك؟",
        "ما الأطعمة السامة التي يجب إبعادها عن القطط؟",
        "سلحفاتي المائية عينها متورمة ومقفولة، ما السبب وما الحل؟"
    ]
    col1, col2 = st.columns(2)
    for i, ex in enumerate(examples):
        with (col1 if i % 2 == 0 else col2):
            if st.button(ex, key=f"ex_{i}", use_container_width=True):
                st.session_state.selected_example = ex
                st.rerun()

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

prompt = st.chat_input("اكتب سؤالك هنا...")
if st.session_state.selected_example:
    prompt = st.session_state.selected_example
    st.session_state.selected_example = None

if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        if not groq_client and not gemini_client:
            error_msg = "عذراً، لم يتم ضبط مفاتيح التشغيل في إعدادات التطبيق بعد."
            st.error(error_msg)
            st.session_state.messages.append({"role": "assistant", "content": error_msg})
        else:
            message_placeholder = st.empty()
            full_text = ""
            success = False

            relevant_kb = select_relevant_knowledge(prompt)
            system_prompt = build_system_prompt(relevant_kb)

            # المحاولة الأولى: Groq السريع
            if groq_client:
                groq_messages = [{"role": "system", "content": system_prompt}]
                for item in st.session_state.messages[-5:]:
                    groq_messages.append({"role": item["role"], "content": item["content"]})

                for current_model in get_active_groq_models(groq_client):
                    try:
                        stream = groq_client.chat.completions.create(
                            model=current_model,
                            messages=groq_messages,
                            temperature=0.3,
                            stream=True,
                        )
                        full_text = ""
                        for chunk in stream:
                            delta = chunk.choices[0].delta.content
                            if delta:
                                full_text += delta
                                message_placeholder.markdown(full_text + "▌")
                        message_placeholder.markdown(full_text)
                        success = True
                        break
                    except Exception:
                        continue

            # المحاولة الاحتياطية: Gemini
            if not success and gemini_client:
                contents = []
                for item in st.session_state.messages[-5:]:
                    role = "model" if item["role"] == "assistant" else "user"
                    contents.append(types.Content(role=role, parts=[types.Part.from_text(text=item["content"])]))

                for current_model in ["gemini-3.5-flash-lite", "gemini-3.8-flash"]:
                    try:
                        response_stream = gemini_client.models.generate_content_stream(
                            model=current_model,
                            contents=contents,
                            config=types.GenerateContentConfig(
                                system_instruction=system_prompt,
                                temperature=0.3,
                            )
                        )
                        full_text = ""
                        for chunk in response_stream:
                            if chunk.text:
                                full_text += chunk.text
                                message_placeholder.markdown(full_text + "▌")
                        message_placeholder.markdown(full_text)
                        success = True
                        break
                    except Exception:
                        continue

            if not success:
                full_text = "عذراً، يوجد ضغط مؤقت على الخادم الآن. يرجى المحاولة بعد قليل أو التواصل معنا مباشرة عبر زر الواتساب بالأعلى."
                message_placeholder.markdown(full_text)

            st.session_state.messages.append({"role": "assistant", "content": full_text})
