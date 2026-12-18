# مساعد محل سوق الزينة الذكي 🐠

نظام مساعد ذكي لمحل **«سوق الزينة»** (أسماك الزينة ومستلزماتها) يقدّم استشارات فنية وتشخيصاً بالصور، ويعرض الأسعار والمتوفر اليوم من Google Sheets، ويستقبل الطلبات والاستفسارات عبر واتساب.

---

## 1. مكونات المشروع

| المكوّن | الدور | بيئة التشغيل |
|---|---|---|
| `app.py` | تطبيق **Streamlit** بواجهة عربية: محادثة وتشخيص بالصور، المتوفر اليوم وسلة واتساب، حاسبة الحوض، فحص توافق الأسماك | Streamlit / محلي |
| `bot/api/index.py` | **بوت واتساب الكامل** (Flask Serverless): ردود ذكية، تشخيص صور، استقبال فواتير المدير وترحيلها لـ Google Sheets، فحص ذاتي، تسجيل الأسئلة | Vercel Serverless |
| `whatsapp_bot.py` | نسخة مبسطة من بوت واتساب (ردود نصية وصور) | Render / أي خادم Flask |
| `bot/shared_core.py` | **المنطق المشترك** بين الواجهات الثلاث (بدون تكرار) | يستورده الجميع |
| `01_*.txt` … `12_*.txt` | قاعدة المعرفة العلمية والتجارية للمحل | تُحمَّل ديناميكياً |
| `logo.jpg` | شعار المحل | واجهة Streamlit |
| `.streamlit/config.toml` | إعدادات ثيم Streamlit | واجهة Streamlit |

### هيكل المشروع

```
souq-alzina-assistant/
├── app.py                  # تطبيق Streamlit
├── whatsapp_bot.py         # بوت واتساب (Render)
├── requirements.txt        # اعتماديات التطبيق والبوتات
├── logo.jpg                # شعار المحل
├── 01_shop_info.txt        # معلومات المحل
├── 02_fish_guide.txt       # دليل أسماك الزينة
├── 03_pets_guide.txt       # دليل القطط والطيور
├── 04_fish_compatibility_20.txt
├── 05_fish_diseases_care.txt
├── 06_pets_vaccines_care.txt
├── 07_water_chemistry_filtration.txt
├── 08_planted_aquarium_algae.txt
├── 09_fish_nutrition_breeding.txt
├── 10_fish_equipment_emergencies.txt
├── 11_shrimp_snails_invertebrates.txt
├── 12_marine_reef_aquarium.txt
├── .streamlit/
│   └── config.toml
└── bot/
    ├── shared_core.py      # الكود المشترك
    ├── requirements.txt    # اعتماديات Vercel
    ├── vercel.json         # توجيه كل الطلبات إلى /api/index
    └── api/
        └── index.py        # بوت واتساب (Vercel)
```

---

## 2. المنطق المشترك (`bot/shared_core.py`)

تم تجميع المنطق المكرر في ملف واحد تستورده الملفات الثلاثة:

- **الأرقام والتواريخ:** `parse_price`، `parse_int`، `format_price`، `parse_expiry_date`، `get_egypt_today`.
- **تطبيع النص العربي:** `normalize_arabic`، `token_forms`، `matches_keyword`.
- **تصنيف الاستفسارات:** `classify_question` (الأسعار والعروض، أمراض وعلاج، توافق الأسماك، تأسيس وفلترة، نباتات وطحالب، تغذية وتفريخ، جمبري وقواقع، مياه مالحة، قطط وطيور وسلاحف).
- **المراجع العلمية:** `load_reference_docs` (تحميل TXT/PDF مع دعم UTF-8 وCP1256) و`select_knowledge` (اختيار المراجع المرتبطة بالسؤال ضمن حد أحرف).
- **المخزون:** `parse_inventory_csv` (قراءة Google Sheets CSV، استبعاد منتهي الصلاحية، توحيد حالة التوفر) و`format_inventory_text`.

> ملاحظة: `shared_core.py` يعتمد على مكتبة بايثون القياسية فقط، ويستورد `pypdf` عند الحاجة فقط، لذا يعمل في Streamlit وVercel وRender دون تعديل.

---

## 3. كيف يعمل النظام

1. **قاعدة المعرفة:** تُحمَّل ملفات `01_*.txt` … `12_*.txt` (و`references/` إن وجد) ثم يُختار منها الجزء المرتبط بسؤال العميل ويُحقن في `system_prompt`.
2. **المخزون:** يُقرأ رابط Google Sheets بصيغة CSV (مع كسر الكاش)، وتُستبعد الأصناف منتهية الصلاحية، وتُوحَّد حالة التوفر (`متوفر` / `غير متوفر` / `غير محدد`).
3. **محركات الذكاء الاصطناعي:**
   - **Groq** أولاً (قائمة نماذج ديناميكية من الـ API).
   - **Gemini** كاحتياطي (مع دعم الصور).
   - في `bot/api/index.py` يوجد احتياطي ثالث يبحث في الكتالوج ويعرض الأسعار مباشرة عند تعطل المحركات.
4. **التكاملات:** Google Apps Script Webhook (تسجيل الأسئلة/الطلبات/الفواتير) + WhatsApp Cloud API + روابط `wa.me` لسلة الطلبات.

### أعمدة Google Sheets المتوقعة

| العمود | الاستخدام |
|---|---|
| `المنتج` | اسم الصنف (إلزامي) |
| `القسم` | التصنيف (أسماك، مستلزمات، عروض…) |
| `السعر` | السعر (يدعم الأرقام العربية والفواصل) |
| `التوفر` | متوفر / غير متوفر / … |
| `ملاحظات` | ملاحظات إضافية |
| `تاريخ الانتهاء` | لاستبعاد الأصناف المنتهية |
| `عدد الطلبات` | لترتيب «الأكثر طلباً» |
| `رابط الصورة` | رابط صورة الصنف (اختياري) |
| `مواصفات الغلاف` | مواصفات مختصرة (اختياري) |
| `أسماء بديلة` | مرادفات وأسماء عامية يتعلم منها البوت (اختياري) |

---

## 4. متغيرات البيئة والإعدادات

| المتغير | يستخدمه | الوصف |
|---|---|---|
| `GROQ_API_KEY` | الجميع | مفتاح Groq |
| `GEMINI_API_KEY` | الجميع | مفتاح Google Gemini |
| `SHEET_CSV_URL` | الجميع | رابط نشر Google Sheets بصيغة CSV (`output=csv`) |
| `ORDER_WEBHOOK_URL` | الجميع | رابط Google Apps Script لتسجيل الأسئلة والطلبات والفواتير |
| `WHATSAPP_TOKEN` | البوتات | توكن WhatsApp Cloud API |
| `PHONE_NUMBER_ID` | البوتات | معرف رقم واتساب |
| `VERIFY_TOKEN` | البوتات | توكن تحقق Webhook (يُفضّل تغيير القيمة الافتراضية) |
| `MAIN_SHOP_WHATSAPP` | الجميع | رقم واتساب المحل بكود الدولة بدون `+` |
| `ADMIN_PHONE` | `bot/api/index.py` | رقم المدير لاستقبال الفواتير وأمر الفحص الذاتي |
| `PORT` | `whatsapp_bot.py` | منفذ الخادم (افتراضي 10000) |

- **Streamlit:** تُقرأ المفاتيح من `.streamlit/secrets.toml` أو متغيرات البيئة:

```toml
GROQ_API_KEY = "..."
GEMINI_API_KEY = "..."
SHEET_CSV_URL = "https://docs.google.com/spreadsheets/d/.../export?format=csv"
```

---

## 5. التشغيل المحلي

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -r requirements.txt

# واجهة Streamlit
streamlit run app.py

# بوت واتساب (Render/محلي)
python whatsapp_bot.py
```

### النشر

- **Streamlit Community Cloud / أي خادم:** ملف الدخول `app.py` مع `requirements.txt` وملفات المراجع.
- **Vercel (بوت واتساب):** اجعل مجلد الجذر `bot/`؛ `vercel.json` يوجّه كل الطلبات إلى `api/index.py`، و`shared_core.py` موجود داخل `bot/` فيُحزم تلقائياً.
  - ⚠️ ملفات المراجع `01_*.txt` … `12_*.txt` موجودة في جذر المستودع (خارج `bot/`). إذا كان مجلد جذر Vercel هو `bot/` فلن تُحزم هذه الملفات تلقائياً؛ لضمان عمل قاعدة المعرفة على Vercel انسخ ملفات المراجع إلى مجلد `bot/` أو أضف خطوة نسخ أثناء النشر.
- **Render (`whatsapp_bot.py`):** أمر التشغيل `python whatsapp_bot.py` أو `gunicorn whatsapp_bot:app`.

---

## 6. الأوامر والسلوكيات الخاصة

- **`/فحص` أو `تقرير الفحص`** (من رقم المدير فقط في `bot/api/index.py`): يُرجع تقريراً بحالة Google Sheets وGroq وGemini.
- **صورة من المدير** (بدون تعليق يبدأ بـ «تشخيص»): تُعالَج كفاتورة، تُقرأ بالرؤية الاصطناعية وتُرحَّل إلى Google Sheets.
- **صورة من عميل أو تعليق يبدأ بـ «تشخيص»:** تشخيص مبدئي للسمكة/المشكلة مع إرشادات آمنة.

---

## 7. الأمان

- لا ترفع المفاتيح أو ملفات `secrets.toml` أو `credentials*.json` إلى Git؛ `.gitignore` يغطيها.
- غيّر `VERIFY_TOKEN` الافتراضي في الإنتاج، واضبط `ADMIN_PHONE` صراحةً.
- البوت لا يشخّص الأمراض نهائياً ولا يوصي بأدوية أو جرعات دون تحقق، ويوجّه الحالات الحرجة للطبيب البيطري أو الإدارة.
