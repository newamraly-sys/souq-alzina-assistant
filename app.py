import os
import time
import streamlit as st
from pypdf import PdfReader
from google import genai
from google.genai import types

st.set_page_config(
    page_title="مساعد محل سوق الزينة الذكي",
    page_icon="🐠",
    layout="centered"
)

# ضبط اتجاه الواجهة بالكامل من اليمين إلى اليسار (RTL)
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
    combined_text = []
    loaded_files = []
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
                    combined_text.append(f"=== مرجع: {fname} ===\n{text}")
                    loaded_files.append(fname)
            elif fname.lower().endswith(".pdf"):
                reader = PdfReader(fpath)
                pages_text = [page.extract_text() or "" for page in reader.pages]
                text = "\n".join(pages_text).strip()
                if text:
                    combined_text.append(f"=== مرجع PDF: {fname} ===\n{text}")
                    loaded_files.append(fname)

    return "\n\n".join(combined_text), loaded_files

knowledge_base, loaded_files = load_all_references()

api_key = st.secrets.get("GEMINI_API_KEY") if "GEMINI_API_KEY" in st.secrets else os.environ.get("GEMINI_API_KEY")
client = genai.Client(api_key=api_key) if api_key else None
MODEL_NAME = "gemini-3.8-flash"

SYSTEM_PROMPT = f"""
أنت المساعد الذكي الرسمي المسجل باسم «محل سوق الزينة» المتخصص في أسماك الزينة والحيوانات الأليفة ومستلزماتها.

قواعد العمل الإلزامية:
1. الهوية والأسلوب: خاطب العميل بلطف ووضوح باللغة العربية، وعرّف نفسك دائماً كمساعد «محل سوق الزينة».
2. الاعتماد على المراجع والدقة: استند أولاً إلى قاعدة المعرفة المرفقة أدناه، ويمكنك استكمال التفاصيل العلمية الدقيقة في أسماك الزينة والحيوانات الأليفة عند الحاجة، مع ذكر الأرقام بدقة (درجة الحرارة، حجم الحوض، التوافق، ونظام التغذية).
3. الأمان البيطري: في الحالات الخطيرة أو الطارئة، قدّم الإسعاف الأولي الآمن فقط ووجّه العميل فوراً لزيارة طبيب بيطري مختص، ولا تصف أبداً أدوية بشرية أو جرعات عشوائية.
4. الأسعار والتوفر: لا تخمّن أي سعر أو توفر منتج غير مذكور في ملفات المحل؛ بل وجّه العميل بلطف للتواصل مباشرة مع إدارة «محل سوق الزينة».
5. التنظيم: اعرض الإجابة في نقاط واضحة ومباشرة وسهلة القراءة.

--- قاعدة المعرفة المعتمدة لمحل سوق الزينة ---
{knowledge_base}
"""

st.title("🐠🐾 مساعد محل سوق الزينة الذكي")
st.markdown(
    '<p class="subtitle">مرحباً بك في محل سوق الزينة! اسأل عن أسماك الزينة، تأسيس الأحواض، توافق الأنواع، ورعاية القطط وطيور الزينة والسلاحف.</p>',
    unsafe_allow_html=True
)

if "messages" not in st.session_state:
    st.session_state.messages = []

if "selected_example" not in st.session_state:
    st.session_state.selected_example = None

# عرض أمثلة سريعة قبل بدء المحادثة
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

# عرض سجل المحادثة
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
        if not client:
            error_msg = "عذراً، لم يتم ضبط مفتاح GEMINI_API_KEY في إعدادات التطبيق بعد."
            st.error(error_msg)
            st.session_state.messages.append({"role": "assistant", "content": error_msg})
        else:
            message_placeholder = st.empty()
            contents = []
            for item in st.session_state.messages[-7:]:
                role = "model" if item["role"] == "assistant" else "user"
                contents.append(types.Content(role=role, parts=[types.Part.from_text(text=item["content"])]))

            full_text = ""
            for attempt in range(3):
                try:
                    response_stream = client.models.generate_content_stream(
                        model=MODEL_NAME,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            system_instruction=SYSTEM_PROMPT,
                            temperature=0.3,
                        )
                    )
                   models_to_try = [
                "gemini-3.8-flash",
                "gemini-3.8-flash-lite",
                "gemini-2.5-flash-lite",
                "gemini-3.8-flash",
            ]
            full_text = ""
            success = False

            for i, current_model in enumerate(models_to_try):
                try:
                    response_stream = client.models.generate_content_stream(
                        model=current_model,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            system_instruction=SYSTEM_PROMPT,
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
                    err_msg = str(e)
                    if "404" in err_msg or "NOT_FOUND" in err_msg:
                        continue
                    if ("503" in err_msg or "UNAVAILABLE" in err_msg or "429" in err_msg) and i < len(models_to_try) - 1:
                        message_placeholder.markdown("⏳ الخادم مزدحم لحظياً، جاري التحويل لخادم بديل...")
                        time.sleep(3)
                        continue
                    break

            if not success:
                full_text = "عذراً، يوجد ضغط مرتفع حالياً على الخادم. يرجى إعادة إرسال سؤالك بعد نصف دقيقة."
                message_placeholder.markdown(full_text)

            st.session_state.messages.append({"role": "assistant", "content": full_text})
