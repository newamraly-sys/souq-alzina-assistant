# مساعد محل سوق الزينة الذكي 🐠

نظام مساعد ذكي لمحل **«سوق الزينة»** (أسماك الزينة ومستلزماتها) يقدّم استشارات فنية وتشخيصاً بالصور، ويعرض الأسعار والمتوفر اليوم من Google Sheets، ويستقبل الطلبات والاستفسارات عبر واتساب.

---

## 1. مكونات المشروع

| المكوّن | الدور | بيئة التشغيل |
|---|---|---|
| `app.py` | تطبيق **Streamlit** بواجهة عربية: محادثة وتشخيص بالصور، المتوفر اليوم وسلة واتساب، حاسبة الحوض، فحص توافق الأسماك | Streamlit / محلي |
| `bot/api/index.py` | **بوت واتساب الكامل** (Flask Serverless): ردود ذكية، تشخيص صور، استقبال فواتير المدير وترحيلها لـ Google Sheets، فحص ذاتي، تسجيل الأسئلة | Vercel Serverless |
| `whatsapp_bot.py` | نسخة مبسطة من بوت واتساب: ردود نصية وصور، واستقبال فواتير المدير وترحيلها لورقة «فواتير الشراء»، وفحص ذاتي | Render / أي خادم Flask |
| `bot/shared_core.py` | **المنطق المشترك** بين الواجهات الثلاث (المخزون، حارس الأسماك الحية، قاعدة المعرفة، تطبيع النصوص) | يستورده الجميع |
| `bot/invoice_core.py` | **منطق الفواتير المشترك** بين بوت Vercel وبوت Render (قراءة الفاتورة عبر Gemini، الترحيل إلى Apps Script، فحص الـ Webhook، صياغة الرد الصادق) | يستورده البوتان |
| `bot/knowledge/01_*.txt` … `12_*.txt` | قاعدة المعرفة العلمية والتجارية للمحل | تُحمَّل ديناميكياً |
| `logo.jpg` | شعار المحل | واجهة Streamlit |
| `.streamlit/config.toml` | إعدادات ثيم Streamlit | واجهة Streamlit |
| `.env.example` | نموذج متغيرات البيئة المطلوبة | مرجع للإعداد |
| `templates/purchase_invoices_sheet.gs` | **Apps Script Webhook + ورقة «فواتير الشراء»**: يستقبل `purchase_invoice` من البوت ويكتب البنود في Google Sheets مع منع التكرار وأرشفة الصورة، ومتوافق مع `question` و`products` | Google Apps Script |
| `templates/purchase_invoices_template.xlsx` | قالب Excel لتبويب «فواتير الشراء» (18 عموداً + ورقة تعليمات) | مرجع / استيراد |

### هيكل المشروع

```
souq-alzina-assistant/
├── app.py                  # تطبيق Streamlit
├── whatsapp_bot.py         # بوت واتساب (Render)
├── requirements.txt        # اعتماديات التطبيق والبوتات
├── .env.example            # نموذج متغيرات البيئة
├── logo.jpg                # شعار المحل
├── .streamlit/
│   └── config.toml
└── bot/
    ├── shared_core.py      # الكود المشترك
    ├── invoice_core.py     # منطق فواتير الشراء المشترك
    ├── requirements.txt    # اعتماديات Vercel
    ├── vercel.json         # توجيه الطلبات إلى /api/index وتضمين knowledge
    ├── knowledge/          # قاعدة المعرفة (المصدر الوحيد)
    │   ├── 01_shop_info.txt
    │   ├── 02_fish_guide.txt
    │   ├── 03_pets_guide.txt
    │   ├── 04_fish_compatibility_20.txt
    │   ├── 05_fish_diseases_care.txt
    │   ├── 06_pets_vaccines_care.txt
    │   ├── 07_water_chemistry_filtration.txt
    │   ├── 08_planted_aquarium_algae.txt
    │   ├── 09_fish_nutrition_breeding.txt
    │   ├── 10_fish_equipment_emergencies.txt
    │   ├── 11_shrimp_snails_invertebrates.txt
    │   └── 12_marine_reef_aquarium.txt
    └── api/
        └── index.py        # بوت واتساب (Vercel)
└── templates/
    ├── build_inventory_sheet.gs
    ├── inventory_template.xlsx
    ├── purchase_invoices_sheet.gs
    ├── purchase_invoices_template.xlsx
    └── README.md
```

---

## 2. المنطق المشترك (`bot/shared_core.py`)

تم تجميع المنطق المكرر في ملف واحد تستورده الملفات الثلاثة:

- **الأرقام والتواريخ:** `parse_price`، `parse_int`، `format_price`، `parse_expiry_date`، `get_egypt_today`.
- **تطبيع النص العربي:** `normalize_arabic`، `token_forms`، `matches_keyword`.
- **تصنيف الاستفسارات:** `classify_question` (الأسعار والعروض، أمراض وعلاج، توافق الأسماك، تأسيس وفلترة، نباتات وطحالب، تغذية وتفريخ، جمبري وقواقع، مياه مالحة، قطط وطيور وسلاحف).
- **المراجع العلمية:** `load_reference_docs` (تحميل TXT/PDF من `bot/knowledge/` ومجلدات `references/` مع دعم UTF-8 وCP1256) و`select_knowledge` (اختيار المراجع المرتبطة بالسؤال ضمن حد أحرف).
- **الأمان:** `verify_meta_signature` (التحقق من توقيع `X-Hub-Signature-256` لواتساب) و`normalize_msisdn` (تطبيع أرقام الهاتف لمطابقة المدير).
- **المخزون:** `parse_inventory_csv` (قراءة Google Sheets CSV، استبعاد منتهي الصلاحية فقط، إبقاء الأصناف ذات تاريخ الانتهاء غير الصالح مع تحذير، توحيد حالة التوفر) و`format_inventory_text` (حد 60000 حرف) و`prioritize_live_fish` (إظهار الأسماك الحية أولاً).
- **حارس الأسماك الحية:** `is_live_fish_intent` (كشف أسئلة توفر/بيع الأسماك الحية بأي لفظ أو اسم نوع مع استثناء أسئلة المرض/الرعاية/التوافق/التغذية/المعدات/الحيوانات الأخرى) و`build_live_fish_reply` (رد حاسم من الشيت دون أي نفي لبيع الأسماك الحية).
- **الفواتير:** `bot/invoice_core.py` يوفّر `handle_purchase_invoice` و`forward_invoice_to_apps_script` و`check_webhook_health` و`format_invoice_summary`، ولا يعلن نجاح الترحيل إلا بعد رد `status=success` مع `rows_added>0`، ويعرض «مسجلة مسبقاً» عند `duplicate`، وخطوات الإصلاح عند الفشل. الترحيل إلى تبويب «فواتير الشراء» فقط دون تعديل المخزون.

> ملاحظة: `shared_core.py` يعتمد على مكتبة بايثون القياسية فقط، ويستورد `pypdf` عند الحاجة فقط، لذا يعمل في Streamlit وVercel وRender دون تعديل.

---

## 3. كيف يعمل النظام

1. **قاعدة المعرفة:** تُحمَّل ملفات `bot/knowledge/01_*.txt` … `12_*.txt` (و`references/` إن وجد) ثم يُختار منها الجزء المرتبط بسؤال العميل ويُحقن في `system_prompt`.
2. **المخزون:** يُقرأ رابط Google Sheets بصيغة CSV (مع كسر الكاش وطلب `Cache-Control: no-cache`، وتحديث كل 30 ثانية مع الاحتفاظ بآخر نسخة سليمة عند الفشل)، وتُستبعد الأصناف منتهية الصلاحية فقط، وتُوحَّد حالة التوفر (`متوفر` / `غير متوفر` / `غير محدد`). يُرسل النص حتى 60000 حرف مع بقاء الأسماك الحية في أول القائمة.
3. **حارس الأسماك الحية:** قبل استدعاء أي نموذج ذكاء اصطناعي، تُكتشف أسئلة الأسماك الحية (بأي لفظ مثل «سمك / أسماك / فيه سمك؟ / بتجيبوا أسماك؟» أو اسم نوع مثل «جوبي / فايتر / أوسكار / كوي») ويُرد فوراً من جدول المخزون بالأسماك الحية المتوفرة وأسعارها، أو بتوضيح تخصص المحل وأن التوفر اليومي يُؤكَّد من الإدارة — دون أي عبارة تفيد بعدم بيع الأسماك الحية. أسئلة المرض/الرعاية/التوافق/التغذية/المعدات لا يلتقطها الحارس وتُوجَّه للنموذج.
4. **محركات الذكاء الاصطناعي:** (أسماء النماذج تم التحقق منها من توثيق المزودين)
   - **Groq** أولاً: نماذج نصية `llama-3.3-70b-versatile` / `openai/gpt-oss-120b` / `llama-3.1-8b-instant` (مع قائمة ديناميكية من الـ API)، ونموذج الرؤية الوحيد المدعوم حالياً `qwen/qwen3.8-27b`.
   - **Gemini** كاحتياطي (مع دعم الصور): `gemini-3.5-flash-lite` أولاً (الأكثر توفراً حالياً)، ثم `gemini-3.8-flash`، ثم `gemini-3.6-flash` (نموذجا 2.0/2.5 مهجوران/متوقفان). في بوتَي واتساب (Vercel وRender) تُطبَّق مهلة قصيرة لكل محاولة (بدون إعادة المحاولات التلقائية الطويلة في مكتبة Gemini) حتى لا تتجاوز معالجة الفواتير مهلة Vercel البالغة 60 ثانية.
   - في `bot/api/index.py` يوجد احتياطي ثالث يبحث في الكتالوج ويعرض الأسعار مباشرة عند تعطل المحركات (وكذلك للأسئلة المباشرة عن السعر/التوفر، دون أسئلة الرعاية/الأمراض).
5. **التكاملات:** Google Apps Script Webhook (تسجيل الأسئلة/الطلبات/الفواتير) + WhatsApp Cloud API + روابط `wa.me` لسلة الطلبات.
   - **فواتير المدير:** صورة الفاتورة من رقم المدير (بدون تعليق يبدأ بـ «تشخيص») تُقرأ عبر Gemini وتُرحَّل إلى تبويب «فواتير الشراء» فقط عبر `ORDER_WEBHOOK_URL`، في البوتين (`bot/api/index.py` و`whatsapp_bot.py`). لا يتغير المخزون تلقائياً من الفاتورة.
   - تفاصيل ورقة **«فواتير الشراء»** وطريقة دمج/نشر `templates/purchase_invoices_sheet.gs` في `templates/README.md`.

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
| `VERIFY_TOKEN` | البوتات | توكن تحقق Webhook — **إلزامي** (لا توجد قيمة افتراضية في الكود) |
| `WHATSAPP_APP_SECRET` | البوتات | App Secret من Meta للتحقق من توقيع `X-Hub-Signature-256` — **إلزامي**، وبدونه تُرفض الطلبات بـ 403 |
| `MAIN_SHOP_WHATSAPP` | الجميع | رقم واتساب المحل بكود الدولة بدون `+` (الافتراضي في الكود: `201063512728`) |
| `ADMIN_PHONE` | البوتان (`bot/api/index.py` و`whatsapp_bot.py`) | رقم المدير لاستقبال الفواتير وأمر الفحص الذاتي (بكود الدولة، ويُطبَّع تلقائياً) — الافتراضي `201063512728` (نفس رقم المحل/المدير)، ويمكن تغييره بمتغير البيئة |
| `PORT` | `whatsapp_bot.py` | منفذ الخادم (افتراضي 10000) |

- **Streamlit:** تُقرأ الإعدادات من `.streamlit/secrets.toml` ثم متغيرات البيئة:

```toml
GROQ_API_KEY = "..."
GEMINI_API_KEY = "..."
SHEET_CSV_URL = "https://docs.google.com/spreadsheets/d/.../export?format=csv"
ORDER_WEBHOOK_URL = "https://script.google.com/macros/s/.../exec"
MAIN_SHOP_WHATSAPP = "201063512728"
```

- **Vercel / Render (البوتات):** أضف المتغيرات التالية في لوحة الإعدادات: `WHATSAPP_TOKEN`، `PHONE_NUMBER_ID`، `VERIFY_TOKEN`، `WHATSAPP_APP_SECRET`، `GROQ_API_KEY`، `GEMINI_API_KEY`، `SHEET_CSV_URL`، `ORDER_WEBHOOK_URL`، `ADMIN_PHONE`، `MAIN_SHOP_WHATSAPP`.
- نموذج كامل للمتغيرات موجود في `.env.example` (لا ترفع ملف `.env` الحقيقي إلى Git).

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
- **Vercel (بوت واتساب):** اجعل مجلد الجذر `bot/`؛ `vercel.json` يوجّه كل الطلبات إلى `api/index.py` ويضمّن `knowledge/**` في حزمة الدالة عبر `functions.includeFiles`، لذا تُحزَّم قاعدة المعرفة تلقائياً من `bot/knowledge/`.
- **Render (`whatsapp_bot.py`):** أمر التشغيل `python whatsapp_bot.py` أو `gunicorn whatsapp_bot:app`.

---

## 6. الأوامر والسلوكيات الخاصة

- **`/فحص` أو `فحص` أو `تقرير الفحص`** (من رقم المدير فقط في البوتين): يُرجع تقريراً بحالة Google Sheets (عدد الأصناف ووقت آخر تحديث)، وGroq وGemini، وويب هوك `ORDER_WEBHOOK_URL` عبر GET health، ورقم المدير المعتمد.
- **صورة من المدير** (بدون تعليق يبدأ بـ «تشخيص»): تُعالَج كفاتورة في البوتين، تُقرأ بالرؤية الاصطناعية وتُرحَّل إلى تبويب «فواتير الشراء» فقط خلال ميزانية زمنية محددة تناسب Vercel (`maxDuration: 60`). لا يظهر «تم الترحيل» إلا بعد نجاح مؤكد، وتظهر خطوات الإصلاح عند الفشل، ويُرسل رد خطأ واضح دائماً بدلاً من الصمت عند أي تعذر أو انتهاء مهلة.
- **صورة من عميل أو تعليق يبدأ بـ «تشخيص»:** تشخيص مبدئي للسمكة/المشكلة مع إرشادات آمنة.

---

## 7. الأمان

- لا ترفع المفاتيح أو ملفات `secrets.toml` أو `credentials*.json` إلى Git؛ `.gitignore` يغطيها.
- `VERIFY_TOKEN` و`WHATSAPP_APP_SECRET` بلا قيم افتراضية في الكود: اضبطهما صراحةً في بيئة الإنتاج. كل طلب POST إلى Webhook يُتحقق من توقيعه بـ `X-Hub-Signature-256`، ويُرفض بـ 403 عند غياب/خطأ التوقيع.
- رقم المدير الافتراضي في البوتين هو `201063512728` (نفس رقم المحل/المدير `01063512728`) ويمكن تغييره عبر `ADMIN_PHONE`. صلاحيات المدير تُمنح فقط عند تطابق تام لرقم الهاتف بعد تطبيعه (`normalize_msisdn`)؛ وإذا كان `ADMIN_PHONE` فارغاً تُعطَّل ميزات المدير بالكامل.
- البوت لا يشخّص الأمراض نهائياً ولا يوصي بأدوية أو جرعات دون تحقق، ويوجّه الحالات الحرجة للطبيب البيطري أو الإدارة.
