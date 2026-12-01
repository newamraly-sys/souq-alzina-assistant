import os
import streamlit as st
from pypdf import PdfReader
from groq import Groq
from google import genai
from google.genai import types

st.set_page_config(
    page_title="مساعد محل سوق الزينة الذكي",
    page_icon="🐠",
    layout="centered"
)

st.markdown("""
<style>
html, body, [class*="css"], .stApp, .stMarkdown, .stChatMessage, textarea, input, button {
    direction: rtl !important;
    text-align: right !important;
}
h1, .subtitle {
    text-align: center !important;
}
.stButton > button {
    width: 100%;
    text-align: right !important;
    justify-content: flex-start !important;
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

docs_dict = load_all_references()

def select_relevant_knowledge(user_query, max_chars=9000):
    q = user_query.lower()
    selected = []
    used_keys = set()

    # دائماً نضيف ملف بيانات المحل إن وجد
    for k, v in docs_dict.items():
        if "shop" in k.lower() or "01_" in k.lower():
            selected.append(v)
            used_keys.add(k)

    # مطابقة الكلمات المفتاحية لتقليل الحجم وتسريع Groq
    pet_keywords = ["قط", "قطة", "قطط", "كلب", "طائر", "طيور", "بادجي", "كوكتيل", "كناري", "روز", "سلحفاة", "سلحفاتي", "سلاحف", "تطعيم", "ديدان", "سام", "أطعمة"]
    disease_keywords = ["مرض", "أمراض", "علاج", "نقط", "بيضاء", "تعفن", "زعانف", "فطريات", "استسقاء", "مثانة", "تأقلم", "أمونيا", "مات", "خمول"]
    fish_keywords = ["سمك", "أسماك", "حوض", "أحواض", "جولدن", "جوبي", "فايتر", "بيتا", "مولي", "بلاتي", "أنجل", "أوسكار", "بليكو", "نيون", "تايجر", "سيكليد", "توافق", "فلتر", "سخان", "ماء", "دورة"]

    is_pet = any(w in q for w in pet_keywords)
    is_disease = any(w in q for w in disease_keywords)
    is_fish = any(w in q for w in fish_keywords)

    for k, v in docs_dict.items():
        if k in used_keys:
            continue
        kl = k.lower()
        if is_pet and any(x in kl for x in ["pet", "cat", "bird", "03_", "06_"]):
            selected.append(v)
            used_keys.add(k)
        elif is_disease and any(x in kl for x in ["disease", "05_", "02_"]):
            selected.append(v)
            used_keys.add(k)
        elif is_fish and any(x in kl for x in ["fish", "compat", "02_", "04_"]):
            selected.append(v)
            used_keys.add(k)

    # إذا لم يطابق شيئاً محدداً، نضيف بقية الملفات ضمن الحد المسموح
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
4. الأسعار والتوفر: لا تخمّن أي سعر أو توفر منتج غير مذكور في ملفات المحل؛ بل وجّه العميل بلطف للتواصل مباشرة مع إدارة «محل سوق الزينة».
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
            if st.button(ex, key=f"ex_{i}"):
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
            errors_log = []
            success = False

            relevant_kb = select_relevant_knowledge(prompt)
            system_prompt = build_system_prompt(relevant_kb)

            # المحاولة الأولى: خوادم Groq السريعة
            if groq_client:
                groq_messages = [{"role": "system", "content": system_prompt}]
                for item in st.session_state.messages[-5:]:
                    groq_messages.append({"role": item["role"], "content": item["content"]})

                groq_models = [
                    "llama-3.3-70b-versatile",
                    "llama-3.1-8b-instant",
                ]
                for current_model in groq_models:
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
                    except Exception as e:
                        errors_log.append(f"[Groq - {current_model}]: {e}")
                        continue
            else:
                errors_log.append("[Groq]: مفتاح GROQ_API_KEY غير موجود في Secrets")

            # المحاولة الاحتياطية: خوادم Gemini
            if not success and gemini_client:
                contents = []
                for item in st.session_state.messages[-5:]:
                    role = "model" if item["role"] == "assistant" else "user"
                    contents.append(types.Content(role=role, parts=[types.Part.from_text(text=item["content"])]))

                gemini_models = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
                for current_model in gemini_models:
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
                    except Exception as e:
                        errors_log.append(f"[Gemini - {current_model}]: {e}")
                        continue

            if not success:
                details = "\n".join(errors_log)
                full_text = f"عذراً، تعذّر الاتصال بالخوادم حالياً.\n\n**سجل التشخيص:**\n```\n{details}\n```"
                message_placeholder.markdown(full_text)

            st.session_state.messages.append({"role": "assistant", "content": full_text})
