/**
 * قالب مخزون محل «سوق الزينة» — Google Apps Script
 * -------------------------------------------------
 * يبني داخل جدول Google Sheets الحالي أربعة تبويبات جاهزة:
 *   1) المخزون    : الأعمدة المطلوبة + قوائم منسدلة + تحقق من الأرقام والتواريخ + تنسيقات
 *   2) القوائم    : الأقسام وحالات التوفر التي تغذي القوائم المنسدلة
 *   3) أمثلة      : 5 صفوف نموذجية توضح طريقة الإدخال الصحيحة
 *   4) تعليمات    : قواعد الإدخال وخطوات ربط الجدول بالتطبيق
 *
 * طريقة الاستخدام:
 *   Extensions ← Apps Script ← الصق هذا الملف في Code.gs ← احفظ ← شغّل buildInventoryTemplate
 *   (أو أعد تحميل الجدول واستخدم قائمة «قالب المخزون» ← «بناء / إعادة بناء القالب»).
 */

const TEMPLATE_CONFIG = {
  SHEETS: {
    INVENTORY: 'المخزون',
    LISTS: 'القوائم',
    EXAMPLES: 'أمثلة',
    INSTRUCTIONS: 'تعليمات',
  },
  IMAGE: {
    URL_HEADER: 'رابط الصورة',
    PREVIEW_HEADER: 'صورة المنتج',
    URL_HEADERS: ['رابط الصورة', 'رابط الصورة 2', 'رابط الصورة 3'],
    PREVIEW_HEADERS: ['صورة المنتج', 'صورة المنتج 2', 'صورة المنتج 3'],
    MAX_IMAGES: 3,
    FOLDER_NAME: 'صور المنتجات',
    PREVIEW_COL_WIDTH: 112,
    PREVIEW_SIZE_PX: 78,
    ROW_HEIGHT: 88,
    DEFAULT_ROW_HEIGHT: 30,
    MAX_UPLOAD_BYTES: 8 * 1024 * 1024,
  },
  HEADERS: [
    'المنتج',
    'القسم',
    'السعر',
    'التوفر',
    'ملاحظات',
    'تاريخ الانتهاء',
    'عدد الطلبات',
    'رابط الصورة',
    'رابط الصورة 2',
    'رابط الصورة 3',
    'مواصفات الغلاف',
    'أسماء بديلة',
    'صورة المنتج',
    'صورة المنتج 2',
    'صورة المنتج 3',
    'مميزات',
    'فوائد',
    'يناسب',
    'حدود وتنبيهات',
    'مصدر المعلومات',
    'حالة المراجعة',
    'تاريخ المراجعة',
  ],
  WIDTHS: [220, 130, 95, 115, 220, 125, 105, 220, 220, 220, 210, 230, 112, 112, 112, 280, 280, 220, 240, 190, 140, 125],
  // أعمدة معلومات المنتج الموثقة (تُضاف تلقائياً للجداول القديمة دون حذف البيانات).
  PRODUCT_INFO_COLUMNS: [
    { header: 'مميزات', width: 280 },
    { header: 'فوائد', width: 280 },
    { header: 'يناسب', width: 220 },
    { header: 'حدود وتنبيهات', width: 240 },
    { header: 'مصدر المعلومات', width: 190 },
    { header: 'حالة المراجعة', width: 140 },
    { header: 'تاريخ المراجعة', width: 125 },
  ],
  CATEGORIES: [
    'طعام',
    'رمل قطط',
    'مستلزمات وإكسسوارات',
    'نظافة وعناية',
    'لوازم أسماك الزينة والمعدات',
    'أسماك وكائنات حية',
    'نباتات',
    'طيور زينة حية',
    'نباتات زينة خضراء',
  ],
  AVAILABILITY: ['متوفر', 'غير متوفر'],
  DATA_ROWS: 500,
  COLORS: {
    TEAL: '#0F766E',
    TEAL_DARK: '#134E4A',
    LIGHT_TEAL: '#CCFBF1',
    BORDER: '#CBD5E1',
    DARK_TEXT: '#1F2937',
    MUTED: '#475569',
    RED_BG: '#FEE2E2',
    RED_TEXT: '#B91C1C',
    GREEN_BG: '#DCFCE7',
    GREEN_TEXT: '#166534',
    AMBER_BG: '#FDE68A',
    AMBER_TEXT: '#92400E',
    BANDING: '#F1F5F9',
  },
};

const EXAMPLE_ROWS = [
  ['نيو لايف سبكترا 100 مل', 'طعام', 85, 'متوفر', 'أقراص تغذية يومية لأسماك الزينة', '2027-06-30', 0, '', '', '', '100 مل - أقراص', 'سبكترا، نيو لايف سبكترا، طعام أسماك', '', '', '', 'أقراص متوسطة تطفو ببطء', 'تغذية يومية متوازنة لأسماك الزينة', 'أسماك الزينة المجتمعية', 'لا تزيد عن الكمية اليومية الموصى بها', 'ملصق العبوة', 'معتمد', '2026-12-01'],
  ['جوبي', 'أسماك وكائنات حية', 15, 'متوفر', '', '', 0, '', '', '', 'سمكة صغيرة - مناسبة للأحواض المجتمعية', 'سمك جوبي، جوبي', '', '', '', '', '', '', '', '', '', ''],
  ['سخان حوض 100 واط', 'لوازم أسماك الزينة والمعدات', 450, 'غير متوفر', '', '', 0, '', '', '', '100 واط - مناسب حتى 120 لتر', 'سخان، هيتر', '', '', '', '', '', '', '', '', '', ''],
  ['رمل قطط 5 كجم', 'رمل قطط', 120, 'متوفر', 'رمل متكتل لقطط', '2027-12-31', 0, '', '', '', '5 كجم', 'رمل لقطط، رمل قطط', '', '', '', '', '', '', '', '', '', ''],
  ['طعام قطط 1 كجم', 'طعام', 180, 'متوفر', 'طعام جاف للقطط', '2027-03-15', 0, '', '', '', '1 كجم - دجاج', 'دراي قطط، أكل قطط، طعام قطط', '', '', '', '', '', '', '', '', '', ''],
];

const LIST_NOTES = [
  'أضف أي قسم جديد في العمود A (حتى الصف 100) وسيظهر تلقائياً في القائمة المنسدلة بتبويب «المخزون».',
  'اكتب اسم الصنف الثابت في «المنتج»، والأسماء المتداولة في «أسماء بديلة» مفصولة بفواصل (مثل: دراي قطط، أكل قطط، طعام قطط).',
  'اكتب نوع الحيوان بجانب كل طعام في اسم الصنف أو الملاحظات أو الأسماء البديلة (مثل: لأسماك الزينة، للقطط، للكلاب، للطيور) حتى يعرض البوت طعام النوع المطلوب فقط.',
  'اكتب حالة التوفر «متوفر» أو «غير متوفر» فقط؛ أي صيغة أخرى تُعتبر «غير محدد» ولن تظهر في «إظهار المتوفر فقط».',
  'أعمدة «مميزات / فوائد / يناسب / حدود وتنبيهات» تظهر للعميل فقط إذا كانت «حالة المراجعة» فارغة أو «معتمد»؛ اكتب «قيد المراجعة» أو «مسودة» لإخفائها مؤقتاً.',
  'لا تكتب في حقول معلومات المنتج إلا ما هو موثق من ملصق العبوة الرسمي أو موقع المصنّع/الموزع الرسمي أو كتالوج المورد أو مواد المتجر المعتمدة؛ لا تخمين ولا منتديات.',
];

const INSTRUCTION_ROWS = [
  ['title', 'قالب مخزون محل «سوق الزينة»'],
  ['blank', ''],
  ['heading', 'الخطوات السريعة'],
  ['normal', '1) أدخل الأصناف في تبويب «المخزون»: صف واحد لكل صنف، ولا تضع أي عنوان فوق صف العناوين.'],
  ['normal', '2) احتفظ بأسماء الأعمدة كما هي بالضبط، ولا تدمج خلايا في تبويب «المخزون».'],
  ['normal', '3) انشر تبويب «المخزون» بصيغة CSV ثم ضع الرابط في SHEET_CSV_URL:'],
  ['sub', '• من Google Sheets: File ← Share ← Publish to web ← اختر تبويب «المخزون» ← CSV ← Copy link.'],
  ['sub', '• أو استخدم رابط التصدير: https://docs.google.com/spreadsheets/d/<SPREADSHEET_ID>/export?format=csv&gid=<GID> مع مشاركة الجدول «أي شخص لديه الرابط - عارض».'],
  ['sub', '• رقم gid تجده في رابط الجدول بعد فتح تبويب «المخزون» (بعد #gid=).'],
  ['normal', '4) ضع الرابط في .streamlit/secrets.toml أو متغيرات البيئة ثم أعد تشغيل التطبيق. التطبيق يقرأ الشيت تلقائياً كل ~30 ثانية، وزر «تحديث القائمة» يحدّثه فوراً.'],
  ['blank', ''],
  ['heading', 'شرح الأعمدة'],
  ['normal', '• المنتج (إلزامي): اسم تجاري واضح وفريد، ويفضل ذكر الحجم/الوزن/القدرة للتمييز (مثال: نيو لايف سبكترا 100 مل).'],
  ['normal', '• القسم: اختر من القائمة المنسدلة: طعام (للقطط والكلاب والطيور والأسماك)، رمل قطط، مستلزمات وإكسسوارات، نظافة وعناية، لوازم أسماك الزينة والمعدات، أسماك وكائنات حية، نباتات، طيور زينة حية، نباتات زينة خضراء. أضف أقساماً جديدة من تبويب «القوائم».'],
  ['normal', '• السعر: رقم فقط (مثال: 120 أو 120.50). اتركه فارغاً إذا كان السعر عند الطلب. السعر النصي غير المفهوم يُعرض كـ «تواصل للسعر».'],
  ['normal', '• التوفر: «متوفر» أو «غير متوفر» فقط. أي صيغة أخرى تُعتبر «غير محدد» ولن تظهر في «إظهار المتوفر فقط».'],
  ['normal', '• ملاحظات: نص قصير اختياري يظهر بجانب الصنف.'],
  ['normal', '• تاريخ الانتهاء: بصيغة YYYY-MM-DD (مثال: 2027-06-30) أو DD/MM/YYYY. اتركه فارغاً للأصناف غير المنتهية. الأصناف المنتهية تُستبعد تلقائياً، والتاريخ غير الصالح يُحفظ مع تحذير في السجل.'],
  ['normal', '• عدد الطلبات: اتركه 0 أو فارغاً؛ يُستخدم لترتيب «الأكثر طلباً».'],
  ['normal', '• رابط الصورة (و رابط الصورة 2 و 3): الصق رابط صورة (أو من قائمة «🖼️ صور المنتجات» ← «إضافة صور للمنتج المحدد...» لرفع حتى 3 صور من جهازك تلقائياً).'],
  ['sub', '• عند الرفع تُحفظ الصور في مجلد «صور المنتجات» على Google Drive، وتُكتب روابطها في أعمدة «رابط الصورة» و«رابط الصورة 2» و«رابط الصورة 3»، وتظهر داخل خلايا «صورة المنتج» و«صورة المنتج 2» و«صورة المنتج 3» تلقائياً، ويرسلها البوت للعميل عند السؤال عن المنتج.'],
  ['sub', '• يمكن لصق أكثر من رابط في خلية واحدة مفصولة بسطر جديد أو فاصلة؛ يوزّعها السكربت على خانات الصور الثلاث تلقائياً (وما زاد عن 3 صور يبقى في الخلية الثالثة ويقرأه البوت أيضاً).'],
  ['sub', '• لا تستخدم Insert ← Image في Google Sheets للصور التي يقرأها البوت؛ لأنها لا تكتب روابط نصية في خلايا «رابط الصورة». استخدم القائمة أو الصق الروابط مباشرة.'],
  ['sub', '• يمكنك لصق رابط مشاركة Google Drive عادي وسيحوّله السكربت تلقائياً إلى رابط مباشر للعرض.'],
  ['sub', '• أعمدة «صورة المنتج» و«2» و«3» للمعاينة فقط؛ لا تحذفها ولا تغيّر أسماءها (وتُستخدم كاحتياطي إذا كانت خلايا الروابط فارغة). لتجهيز الصور القديمة وأعمدة الصور الإضافية دفعة واحدة استخدم «تفعيل معاينة الصور لكل التبويبات».'],
  ['normal', '• مواصفات الغلاف: وصف مختصر (مقاس، واط، مناسب لحوض...).'],
  ['normal', '• أسماء بديلة: أسماء السوق المتداولة مفصولة بفواصل (مثال: سبكترا، نيو لايف سبكترا — أو لطعام القطط: دراي قطط، أكل قطط، طعام قطط). البوت يطابق سؤال العميل بها ويعرض اسم المنتج الرسمي وسعره، بينما يبقى اسم الصنف في «المنتج» ثابتاً.'],
  ['normal', '• نوع الطعام: اكتب نوع الحيوان بجانب كل طعام في اسم الصنف أو الملاحظات أو الأسماء البديلة (مثال: لأسماك الزينة، للقطط، للكلاب، للطيور) حتى يعرض البوت طعام النوع المسؤول عنه فقط ولا يذكر بقية الأنواع.'],
  ['heading', 'معلومات المنتج الموثقة (مميزات / فوائد / مواصفات)'],
  ['normal', '• مميزات / فوائد / يناسب / حدود وتنبيهات: حقول اختيارية موثقة يعرضها البوت للعميل عند سؤاله عن مميزات المنتج أو فوائده أو مواصفاته أو ما يناسبه، بدلاً من التخمين.'],
  ['sub', '• لا تكتب فيها إلا ما هو موثق من مصدر موثوق: ملصق العبوة الرسمي، ثم موقع المصنّع/الموزع الرسمي، ثم كتالوج المورد، ثم مواد المتجر المعتمدة. ممنوع التخمين أو المنتديات أو آراء غير موثقة.'],
  ['sub', '• «مصدر المعلومات»: اذكر المصدر الفعلي لكل معلومة (مثال: ملصق العبوة، موقع المصنّع)؛ و«تاريخ المراجعة» بصيغة YYYY-MM-DD.'],
  ['sub', '• «حالة المراجعة»: اتركها فارغة أو اكتب «معتمد» ليظهر ما سبق للعملاء. اكتب «قيد المراجعة» أو «مسودة» لإخفائه عن العملاء مؤقتاً حتى تراجعه. أي قيمة أخرى غير معتمدة تُخفي الحقول تلقائياً.'],
  ['sub', '• من صور المنتجات عبر واتساب (للمدير فقط): أرسل صورة العبوة مع تعليق يبدأ بكلمة «منتج» ثم اسم المنتج (مثال: منتج نيو لايف سبكترا 100 مل). يقرأ البوت ما هو مطبوع على الصورة فقط، ويحفظه في صف المنتج المطابق بحالة «قيد المراجعة» دون إنشاء صنف جديد؛ راجع الحقول واعتمدها بكتابة «معتمد».'],
  ['heading', 'الصور داخل الخلايا (حتى 3 صور للمنتج)'],
  ['normal', '• الطريقة الأسهل: حدّد أي خلية في صف المنتج (في تبويب المخزون أو العروض أو المخزون والعروض) ثم من القائمة العلوية «🖼️ صور المنتجات» ← «إضافة صور للمنتج المحدد...».'],
  ['sub', '• اختر صورة أو أكثر (حتى 3 صور إجمالاً للمنتج) أو اسحبها وأفلتها أو الصقها بـ Ctrl+V، ثم اضغط «رفع وحفظ الصور». تُحفظ في مجلد «صور المنتجات» على Google Drive وتظهر فوراً داخل خلايا «صورة المنتج» و«صورة المنتج 2» و«صورة المنتج 3» في نفس الصف.'],
  ['sub', '• يمكنك إضافة صور جديدة لصف به صور سابقة حتى يكتمل العدد (3 صور)، أو اختيار «استبدال الصور الحالية» لاستبدالها كلها.'],
  ['sub', '• أو الصق رابط صورة مباشراً (أو أكثر من رابط مفصولاً بسطر) في خلايا «رابط الصورة» / «رابط الصورة 2» / «رابط الصورة 3»؛ تظهر تلقائياً في خلايا المعاينة ويتم ضبط ارتفاع الصف.'],
  ['sub', '• لا تستخدم Insert ← Image للصور التي يقرأها البوت؛ الصورة المدرجة من قائمة إدراج لا تُكتب كروابط نصية في خلايا «رابط الصورة» فلا يراها البوت في CSV.'],
  ['sub', '• لتفعيل أعمدة الصور والمعاينة في كل التبويبات الموجودة سابقاً دفعة واحدة: «🖼️ صور المنتجات» ← «تفعيل معاينة الصور لكل التبويبات» (يضيف أي أعمدة صور ناقصة دون حذف البيانات).'],
  ['sub', '• لمسح كل صور صف: حدّد خلية في الصف ثم «🖼️ صور المنتجات» ← «مسح صور الصف المحدد» (يمسح الروابط والمعاينات فقط ولا يحذف الملفات من Drive).'],
  ['normal', '• أعمدة «رابط الصورة» و«رابط الصورة 2» و«رابط الصورة 3» تبقى كما هي ليقرأها التطبيق والبوت من CSV؛ أعمدة «صورة المنتج» و«2» و«3» للمعاينة فقط. عند السؤال عن المنتج يرسل البوت أول 3 صور كحد أقصى مع ترقيم (1/N) عند تعدد الصور (والصورة المفردة بدون ترقيم)، وعند طلب «صور تانية» يرسل ما بعد الثالثة إن وُجد وإلا يرد بأنه لا توجد صور إضافية. بعد حفظ السكربت في Apps Script أعد تحميل صفحة الجدول (F5) لتظهر القائمة.'],
  ['blank', ''],
  ['heading', 'ملاحظات مهمة'],
  ['normal', '• صف واحد لكل صنف، وبدون صفوف فارغة في المنتصف، وبدون تكرار نفس المنتج.'],
  ['normal', '• «المخزون» هو التبويب الأول حتى يكون هو المُصدَّر افتراضياً عند استخدام رابط export?format=csv بدون gid.'],
  ['normal', '• أي قسم يحتوي كلمة: عرض / عروض / باقة / باقات / توفير يُعامل تلقائياً كعرض في التطبيق.'],
  ['normal', '• لتحديث قائمة الأقسام في جدول موجود مسبقاً دون حذف البيانات: من القائمة «قالب المخزون» ← «تحديث قائمة الأقسام فقط (بدون حذف البيانات)». وهذه الدالة تضيف أيضاً أعمدة «أسماء بديلة» وأعمدة معلومات المنتج الجديدة الناقصة في رأس الجدول دون المساس بالبيانات القائمة.'],
  ['normal', '• راجع تبويب «أمثلة» لرؤية نماذج إدخال صحيحة.'],
];

/**
 * يضيف قائمة مخصصة عند فتح الجدول (اختياري).
 */
function onOpen() {
  try {
    const ui = SpreadsheetApp.getUi();
    ui.createMenu('🖼️ صور المنتجات')
      .addItem('إضافة صور للمنتج المحدد...', 'openProductImageDialog')
      .addItem('تفعيل معاينة الصور لكل التبويبات', 'setupProductImagePreview')
      .addItem('مسح صور الصف المحدد', 'clearSelectedProductImage')
      .addToUi();
    ui.createMenu('قالب المخزون')
      .addItem('🖼️ إضافة صور للمنتج المحدد...', 'openProductImageDialog')
      .addSeparator()
      .addItem('بناء / إعادة بناء القالب', 'buildInventoryTemplate')
      .addSeparator()
      .addItem('تحديث قائمة الأقسام فقط (بدون حذف البيانات)', 'updateInventoryCategories')
      .addToUi();
  } catch (err) {
    // نتجاهل الخطأ عند التشغيل بدون واجهة
  }
}

/**
 * الدالة الرئيسية: تبني قالب المخزون كاملاً داخل الجدول الحالي.
 */
function buildInventoryTemplate() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const names = TEMPLATE_CONFIG.SHEETS;

  // حماية من استبدال بيانات موجودة بالخطأ
  const templateNames = [names.INVENTORY, names.LISTS, names.EXAMPLES, names.INSTRUCTIONS];
  const hasExistingData = templateNames.some(function (name) {
    const sh = ss.getSheetByName(name);
    return sh && sh.getLastRow() > 1;
  });
  if (hasExistingData) {
    try {
      const ui = SpreadsheetApp.getUi();
      const answer = ui.alert(
        'تنبيه',
        'أحد تبويبات القالب (المخزون / القوائم / أمثلة / تعليمات) يحتوي على بيانات وسيتم استبداله بالكامل. هل تريد المتابعة؟',
        ui.Button.YES_NO
      );
      if (answer !== ui.Button.YES) {
        return;
      }
    } catch (err) {
      throw new Error('أحد تبويبات القالب يحتوي على بيانات. شغّل السكربت من محرر Apps Script لتأكيد الاستبدال.');
    }
  }

  const inv = prepareSheet_(ss, names.INVENTORY);
  const lists = prepareSheet_(ss, names.LISTS);
  const ex = prepareSheet_(ss, names.EXAMPLES);
  const ins = prepareSheet_(ss, names.INSTRUCTIONS);

  buildInventorySheet_(inv);
  buildListsSheet_(lists);
  buildExamplesSheet_(ex);
  buildInstructionsSheet_(ins);

  // ترتيب التبويبات: المخزون أولاً
  const ordered = [inv, lists, ex, ins];
  ordered.forEach(function (sheet, index) {
    ss.setActiveSheet(sheet);
    ss.moveActiveSheet(index + 1);
  });

  // حذف التبويب الافتراضي الفارغ إن وجد
  ss.getSheets().slice().forEach(function (sheet) {
    if (templateNames.indexOf(sheet.getName()) !== -1) return;
    const lastRow = sheet.getLastRow();
    const lastCol = sheet.getLastColumn();
    const isEmpty =
      lastRow === 0 ||
      (lastRow === 1 && lastCol <= 1 && sheet.getRange('A1').isBlank());
    if (isEmpty) {
      ss.deleteSheet(sheet);
    }
  });

  ss.setActiveSheet(inv);
  inv.getRange('A2').activate();
  ss.toast('تم بناء القالب بنجاح: المخزون، القوائم، أمثلة، تعليمات.', 'قالب المخزون', 6);
}

/**
 * تحديث قائمة الأقسام والقوائم المنسدلة في الجدول الحالي دون حذف أي بيانات.
 * يحدّث تبويب «القوائم» بالعمود A، ويطبّق القائمة المنسدلة على كل تبويب
 * يحتوي عمود «القسم» (المخزون / المخزون والعروض / العروض...).
 * كما يضيف عمود «أسماء بديلة» وأعمدة معلومات المنتج (مميزات/فوائد/يناسب/حدود وتنبيهات/
 * مصدر المعلومات/حالة المراجعة/تاريخ المراجعة) إلى رأس الجدول إن لم تكن موجودة.
 */
function updateInventoryCategories() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const cfg = TEMPLATE_CONFIG;
  const names = cfg.SHEETS;
  const categories = cfg.CATEGORIES;

  let lists = ss.getSheetByName(names.LISTS);
  if (!lists) {
    lists = ss.insertSheet(names.LISTS);
  }

  if (lists.getMaxRows() < Math.max(categories.length + 1, 100)) {
    lists.insertRowsAfter(
      lists.getMaxRows(),
      Math.max(categories.length + 1, 100) - lists.getMaxRows()
    );
  }

  const currentA1 = String(lists.getRange('A1').getValue() || '').trim();
  if (!currentA1) {
    lists.getRange(1, 1, 1, 3).setValues([['الأقسام', 'حالات التوفر', 'ملاحظات']]);
    styleHeader_(lists.getRange(1, 1, 1, 3));
    lists.setRowHeight(1, 32);
    lists.setFrozenRows(1);
    lists.setColumnWidth(1, 180);
    lists.setColumnWidth(2, 160);
    lists.setColumnWidth(3, 560);
  }

  // إعادة كتابة عمود الأقسام فقط مع الإبقاء على بقية الأعمدة والملاحظات.
  const oldRows = Math.max(lists.getLastRow() - 1, 0);
  const rowsToClear = Math.max(oldRows, categories.length);
  if (rowsToClear > 0) {
    lists.getRange(2, 1, rowsToClear, 1).clearContent();
  }
  lists.getRange(2, 1, categories.length, 1).setValues(
    categories.map(function (c) { return [c]; })
  );
  lists.getRange(2, 1, categories.length, 1)
    .setFontFamily('Arial')
    .setFontSize(11)
    .setFontColor(cfg.COLORS.DARK_TEXT)
    .setHorizontalAlignment('right')
    .setVerticalAlignment('middle')
    .setBorder(
      true, true, true, true, true, true,
      cfg.COLORS.BORDER,
      SpreadsheetApp.BorderStyle.SOLID
    );

  // التأكد من وجود حالات التوفر إذا كان التبويب جديداً أو فارغاً.
  if (!String(lists.getRange('B2').getValue() || '').trim()) {
    const availability = cfg.AVAILABILITY.map(function (a) { return [a]; });
    lists.getRange(2, 2, availability.length, 1).setValues(availability);
  }

  const categoriesRange = lists.getRange('A2:A100');
  const skipNames = [names.LISTS, names.EXAMPLES, names.INSTRUCTIONS];
  let updatedSheets = 0;

  ss.getSheets().forEach(function (sheet) {
    const sheetName = sheet.getName();
    if (skipNames.indexOf(sheetName) !== -1) return;
    if (sheetName.indexOf('فواتير') !== -1) return;
    if (sheet.getMaxRows() < 1 || sheet.getMaxColumns() < 1) return;

    const lastCol = Math.max(sheet.getLastColumn(), 1);
    const headers = sheet.getRange(1, 1, 1, lastCol).getValues()[0];
    let categoryCol = -1;
    let lastHeaderCol = 0;
    const presentHeaders = {};

    for (let i = 0; i < headers.length; i++) {
      const header = String(headers[i] || '').trim();
      if (header) {
        lastHeaderCol = i + 1;
        presentHeaders[header] = true;
      }
      if (header === 'القسم') categoryCol = i + 1;
    }
    if (categoryCol === -1) return;

    // إضافة أعمدة «أسماء بديلة» ومعلومات المنتج الناقصة دون المساس بالأعمدة القائمة.
    const infoCols = [{ header: 'أسماء بديلة', width: 230 }].concat(
      cfg.PRODUCT_INFO_COLUMNS || []
    );
    infoCols.forEach(function (colDef) {
      if (presentHeaders[colDef.header]) return;
      const newCol = Math.max(lastHeaderCol, 1) + 1;
      if (sheet.getMaxColumns() < newCol) {
        sheet.insertColumnsAfter(
          sheet.getMaxColumns(),
          newCol - sheet.getMaxColumns()
        );
      }
      const headerCell = sheet.getRange(1, newCol);
      if (!String(headerCell.getValue() || '').trim()) {
        headerCell.setValue(colDef.header);
        try {
          sheet.getRange(1, categoryCol).copyTo(headerCell, { formatOnly: true });
        } catch (copyErr) {}
      }
      if (colDef.width) sheet.setColumnWidth(newCol, colDef.width);
      presentHeaders[colDef.header] = true;
      lastHeaderCol = newCol;
    });

    const categoryRule = SpreadsheetApp.newDataValidation()
      .requireValueInRange(categoriesRange, true)
      .setAllowInvalid(false)
      .setHelpText('اختر القسم من القائمة المنسدلة.')
      .build();
    const maxRows = Math.max(sheet.getMaxRows(), 2);
    sheet.getRange(2, categoryCol, maxRows - 1, 1).setDataValidation(categoryRule);
    updatedSheets++;
  });

  if (typeof ss.toast === 'function') {
    ss.toast(
      'تم تحديث قائمة الأقسام (' + categories.length + ' أقسام) في ' +
      updatedSheets + ' تبويب دون حذف أي بيانات.',
      'قالب المخزون',
      6
    );
  }
}

/**
 * يحضر التبويب (ينشئه أو ينظفه بالكامل) مع اتجاه من اليمين لليسار.
 */
function prepareSheet_(ss, name) {
  let sheet = ss.getSheetByName(name);
  if (!sheet) {
    sheet = ss.insertSheet(name);
  }
  if (sheet.getFilter()) {
    sheet.getFilter().remove();
  }
  sheet.clear();
  sheet.clearConditionalFormatRules();
  sheet.clearNotes();
  sheet.getRange(1, 1, sheet.getMaxRows(), sheet.getMaxColumns()).clearDataValidations();
  sheet.setFrozenRows(0);
  sheet.setFrozenColumns(0);
  sheet.setRightToLeft(true);

  // التأكد من كفاية الصفوف والأعمدة للقالب (عدد الأعمدة من HEADERS)
  const minRows = TEMPLATE_CONFIG.DATA_ROWS + 1;
  const minCols = TEMPLATE_CONFIG.HEADERS.length;
  if (sheet.getMaxRows() < minRows) {
    sheet.insertRowsAfter(sheet.getMaxRows(), minRows - sheet.getMaxRows());
  }
  if (sheet.getMaxColumns() < minCols) {
    sheet.insertColumnsAfter(sheet.getMaxColumns(), minCols - sheet.getMaxColumns());
  }
  return sheet;
}

/**
 * تنسيق صف العناوين.
 */
function styleHeader_(range) {
  range
    .setBackground(TEMPLATE_CONFIG.COLORS.TEAL)
    .setFontColor('#FFFFFF')
    .setFontWeight('bold')
    .setFontFamily('Arial')
    .setFontSize(11)
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle')
    .setWrap(true)
    .setBorder(
      true, true, true, true, true, true,
      TEMPLATE_CONFIG.COLORS.BORDER,
      SpreadsheetApp.BorderStyle.SOLID
    );
}

/**
 * تنسيق خلايا البيانات الأساسي (خط + حدود + محاذاة).
 */
function styleDataRange_(range, centerColumns) {
  const colors = TEMPLATE_CONFIG.COLORS;
  range
    .setFontFamily('Arial')
    .setFontSize(11)
    .setFontColor(colors.DARK_TEXT)
    .setVerticalAlignment('middle')
    .setHorizontalAlignment('right')
    .setBorder(
      true, true, true, true, true, true,
      colors.BORDER,
      SpreadsheetApp.BorderStyle.SOLID
    );

  centerColumns.forEach(function (col) {
    range.getSheet().getRange(range.getRow(), col, range.getNumRows(), 1)
      .setHorizontalAlignment('center');
  });
}

/**
 * يبني تبويب «المخزون».
 */
function buildInventorySheet_(sheet) {
  const cfg = TEMPLATE_CONFIG;
  const colors = cfg.COLORS;
  const rows = cfg.DATA_ROWS;
  const totalCols = cfg.HEADERS.length;

  sheet.getRange(1, 1, 1, totalCols).setValues([cfg.HEADERS]);
  styleHeader_(sheet.getRange(1, 1, 1, totalCols));
  sheet.setRowHeight(1, 34);

  cfg.WIDTHS.forEach(function (width, idx) {
    sheet.setColumnWidth(idx + 1, width);
  });

  sheet.setFrozenRows(1);
  sheet.setFrozenColumns(0);

  // أعمدة صور المنتجات والمعاينة داخل الخلايا: =IMAGE(...)
  const imgInfo = ensureProductImageColumns_(sheet);
  const centerCols = [2, 3, 4, 6, 7];
  if (imgInfo) {
    for (let p = 0; p < imgInfo.previewCols.length; p++) {
      centerCols.push(imgInfo.previewCols[p]);
    }
  }

  const dataRange = sheet.getRange(2, 1, rows, totalCols);
  styleDataRange_(dataRange, centerCols);

  if (imgInfo) {
    for (let p = 0; p < imgInfo.previewCols.length; p++) {
      const previewCol = imgInfo.previewCols[p];
      const urlColLetter = columnLetter_(imgInfo.urlCols[p]);
      const previewFormulas = [];
      for (let r = 2; r <= rows + 1; r++) {
        previewFormulas.push([buildProductPreviewFormula_(urlColLetter + r)]);
      }
      const previewRange = sheet.getRange(2, previewCol, rows, 1);
      previewRange.setFormulas(previewFormulas);
      previewRange
        .setHorizontalAlignment('center')
        .setVerticalAlignment('middle');
      sheet.setColumnWidth(previewCol, cfg.IMAGE.PREVIEW_COL_WIDTH);
    }
  }

  // تنسيقات الأرقام والتواريخ
  sheet.getRange(2, 3, rows, 1).setNumberFormat('#,##0.00');
  sheet.getRange(2, 6, rows, 1).setNumberFormat('yyyy-mm-dd');
  sheet.getRange(2, 7, rows, 1).setNumberFormat('0');

  // القوائم المنسدلة والتحقق من المدخلات
  const listsSheet = sheet.getParent().getSheetByName(cfg.SHEETS.LISTS);
  const categoryRule = SpreadsheetApp.newDataValidation()
    .requireValueInRange(listsSheet.getRange('A2:A100'), true)
    .setAllowInvalid(false)
    .setHelpText('اختر القسم من القائمة المنسدلة، أو أضف قسماً جديداً في تبويب «القوائم».')
    .build();
  sheet.getRange(2, 2, rows, 1).setDataValidation(categoryRule);

  const availabilityRule = SpreadsheetApp.newDataValidation()
    .requireValueInRange(listsSheet.getRange('B2:B3'), true)
    .setAllowInvalid(false)
    .setHelpText('اختر: متوفر أو غير متوفر.')
    .build();
  sheet.getRange(2, 4, rows, 1).setDataValidation(availabilityRule);

  const priceRule = SpreadsheetApp.newDataValidation()
    .requireNumberBetween(0, 1000000000)
    .setAllowInvalid(false)
    .setHelpText('رقم فقط بدون عملة (مثال: 120 أو 120.50). اتركه فارغاً إذا كان السعر عند الطلب.')
    .build();
  sheet.getRange(2, 3, rows, 1).setDataValidation(priceRule);

  const expiryRule = SpreadsheetApp.newDataValidation()
    .requireDateAfter(new Date(2019, 11, 31))
    .setAllowInvalid(false)
    .setHelpText('اكتب التاريخ بصيغة YYYY-MM-DD (مثال: 2027-06-30) أو اتركه فارغاً.')
    .build();
  sheet.getRange(2, 6, rows, 1).setDataValidation(expiryRule);

  const ordersRule = SpreadsheetApp.newDataValidation()
    .requireNumberBetween(0, 1000000)
    .setAllowInvalid(false)
    .setHelpText('عدد صحيح 0 أو أكثر، أو اتركه فارغاً.')
    .build();
  sheet.getRange(2, 7, rows, 1).setDataValidation(ordersRule);

  // التنسيقات الشرطية (الأولوية للقواعد الأولى)
  const rules = [
    SpreadsheetApp.newConditionalFormatRule()
      .whenTextEqualTo('غير متوفر')
      .setBackground(colors.RED_BG)
      .setFontColor(colors.RED_TEXT)
      .setBold(true)
      .setRanges([sheet.getRange(2, 4, rows, 1)])
      .build(),
    SpreadsheetApp.newConditionalFormatRule()
      .whenTextEqualTo('متوفر')
      .setBackground(colors.GREEN_BG)
      .setFontColor(colors.GREEN_TEXT)
      .setBold(true)
      .setRanges([sheet.getRange(2, 4, rows, 1)])
      .build(),
    SpreadsheetApp.newConditionalFormatRule()
      .whenFormulaSatisfied('=AND($F2<>"",$F2<TODAY())')
      .setBackground(colors.AMBER_BG)
      .setFontColor(colors.AMBER_TEXT)
      .setBold(true)
      .setRanges([sheet.getRange(2, 6, rows, 1)])
      .build(),
    SpreadsheetApp.newConditionalFormatRule()
      .whenFormulaSatisfied('=MOD(ROW(),2)=0')
      .setBackground(colors.BANDING)
      .setRanges([sheet.getRange(2, 1, rows, totalCols)])
      .build(),
  ];
  sheet.setConditionalFormatRules(rules);

  // فلتر على صف العناوين
  sheet.getRange(1, 1, rows + 1, totalCols).createFilter();
}

/**
 * يبني تبويب «القوائم».
 */
function buildListsSheet_(sheet) {
  const cfg = TEMPLATE_CONFIG;
  const colors = cfg.COLORS;

  sheet.getRange(1, 1, 1, 3).setValues([['الأقسام', 'حالات التوفر', 'ملاحظات']]);
  styleHeader_(sheet.getRange(1, 1, 1, 3));
  sheet.setRowHeight(1, 32);
  sheet.setColumnWidth(1, 180);
  sheet.setColumnWidth(2, 160);
  sheet.setColumnWidth(3, 560);
  sheet.setFrozenRows(1);

  // الأقسام
  const categories = cfg.CATEGORIES.map(function (c) { return [c]; });
  sheet.getRange(2, 1, categories.length, 1).setValues(categories);
  sheet.getRange(2, 1, categories.length, 1)
    .setFontFamily('Arial')
    .setFontSize(11)
    .setFontColor(colors.DARK_TEXT)
    .setHorizontalAlignment('right')
    .setVerticalAlignment('middle')
    .setBorder(true, true, true, true, true, true, colors.BORDER, SpreadsheetApp.BorderStyle.SOLID);

  // حالات التوفر
  const availability = cfg.AVAILABILITY.map(function (a) { return [a]; });
  sheet.getRange(2, 2, availability.length, 1).setValues(availability);
  sheet.getRange(2, 2, availability.length, 1)
    .setFontFamily('Arial')
    .setFontSize(11)
    .setFontColor(colors.DARK_TEXT)
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle')
    .setBorder(true, true, true, true, true, true, colors.BORDER, SpreadsheetApp.BorderStyle.SOLID);

  // ملاحظات
  const notes = LIST_NOTES.map(function (n) { return [n]; });
  sheet.getRange(2, 3, notes.length, 1).setValues(notes);
  sheet.getRange(2, 3, notes.length, 1)
    .setFontFamily('Arial')
    .setFontSize(10)
    .setFontColor(colors.MUTED)
    .setHorizontalAlignment('right')
    .setVerticalAlignment('top')
    .setWrap(true);
  for (let i = 0; i < notes.length; i++) {
    sheet.setRowHeight(2 + i, 34);
  }
}

/**
 * يبني تبويب «أمثلة».
 */
function buildExamplesSheet_(sheet) {
  const cfg = TEMPLATE_CONFIG;
  const totalCols = cfg.HEADERS.length;

  sheet.getRange(1, 1, 1, totalCols).setValues([cfg.HEADERS]);
  styleHeader_(sheet.getRange(1, 1, 1, totalCols));
  sheet.setRowHeight(1, 34);
  cfg.WIDTHS.forEach(function (width, idx) {
    sheet.setColumnWidth(idx + 1, width);
  });
  sheet.setFrozenRows(1);

  sheet.getRange(2, 1, EXAMPLE_ROWS.length, totalCols).setValues(EXAMPLE_ROWS);
  const dataRange = sheet.getRange(2, 1, EXAMPLE_ROWS.length, totalCols);
  styleDataRange_(dataRange, [2, 3, 4, 6, 7]);
  sheet.getRange(2, 3, EXAMPLE_ROWS.length, 1).setNumberFormat('#,##0.00');
  sheet.getRange(2, 6, EXAMPLE_ROWS.length, 1).setNumberFormat('yyyy-mm-dd');
  sheet.getRange(2, 7, EXAMPLE_ROWS.length, 1).setNumberFormat('0');

  // ملاحظة خارج عمود «المنتج» حتى لا يقرأها النظام كصنف
  const noteCell = sheet.getRange(8, 3);
  noteCell.setValue('هذه الصفوف للتوضيح فقط — أدخل أصنافك الحقيقية في تبويب «المخزون».');
  noteCell.setFontFamily('Arial').setFontSize(10).setFontStyle('italic').setFontColor(cfg.COLORS.MUTED);

  sheet.getRange(1, 1, EXAMPLE_ROWS.length + 1, totalCols).createFilter();
}

/**
 * يبني تبويب «تعليمات».
 */
function buildInstructionsSheet_(sheet) {
  const colors = TEMPLATE_CONFIG.COLORS;
  sheet.setColumnWidth(1, 580);

  INSTRUCTION_ROWS.forEach(function (entry, idx) {
    const row = idx + 1;
    const kind = entry[0];
    const text = entry[1];
    const cell = sheet.getRange(row, 1);
    if (!text) {
      sheet.setRowHeight(row, 10);
      return;
    }
    cell.setValue(text);
    cell.setFontFamily('Arial');
    cell.setHorizontalAlignment('right');
    cell.setVerticalAlignment('top');
    cell.setWrap(true);

    if (kind === 'title') {
      cell.setFontSize(16).setFontWeight('bold').setFontColor(colors.TEAL_DARK);
      sheet.setRowHeight(row, 30);
    } else if (kind === 'heading') {
      cell.setFontSize(12).setFontWeight('bold').setFontColor(colors.TEAL);
      cell.setBackground(colors.LIGHT_TEAL).setVerticalAlignment('middle');
      sheet.setRowHeight(row, 26);
    } else if (kind === 'sub') {
      cell.setFontSize(10).setFontColor(colors.MUTED);
      sheet.setRowHeight(row, Math.max(18, Math.ceil(text.length / 80) * 16 + 4));
    } else {
      cell.setFontSize(11).setFontColor(colors.DARK_TEXT);
      sheet.setRowHeight(row, Math.max(20, Math.ceil(text.length / 85) * 18 + 4));
    }
  });
}

// ==========================================
// صور المنتجات داخل الخلايا (المخزون والعروض)
// ==========================================

/**
 * عند كتابة/لصق رابط صورة في أي من أعمدة «رابط الصورة» و«رابط الصورة 2/3»:
 * - يحوّل روابط مشاركة Google Drive إلى روابط مباشرة للعرض.
 * - يوزّع الروابط المتعددة في الخلية الواحدة على خانات الصور الثلاث.
 * - ينشئ أعمدة الصور والمعاينة الناقصة تلقائياً إن لم تكن موجودة.
 * - يكتب صيغ =IMAGE() داخل خلايا المعاينة ويضبط ارتفاع الصف.
 */
function onEdit(e) {
  try {
    if (!e || !e.range) return;
    const sheet = e.range.getSheet();
    const cfg = TEMPLATE_CONFIG;
    const name = sheet.getName();
    if (
      name === cfg.SHEETS.LISTS ||
      name === cfg.SHEETS.EXAMPLES ||
      name === cfg.SHEETS.INSTRUCTIONS ||
      name.indexOf('فواتير') !== -1
    ) {
      return;
    }
    if (findHeaderCol_(sheet, cfg.IMAGE.URL_HEADER) === -1) return;

    const startCol = e.range.getColumn();
    const endCol = startCol + e.range.getNumColumns() - 1;
    let touchesImageUrl = false;
    for (let i = 0; i < cfg.IMAGE.URL_HEADERS.length; i++) {
      const col = findHeaderCol_(sheet, cfg.IMAGE.URL_HEADERS[i]);
      if (col !== -1 && col >= startCol && col <= endCol) {
        touchesImageUrl = true;
        break;
      }
    }
    if (!touchesImageUrl) return;

    const editStartRow = e.range.getRow();
    const editEndRow = editStartRow + e.range.getNumRows() - 1;
    const startRow = Math.max(editStartRow, 2);
    if (editEndRow < startRow) return;

    const info = ensureProductImageColumns_(sheet);
    if (!info) return;
    normalizeProductImageRows_(sheet, info, startRow, editEndRow - startRow + 1);
  } catch (err) {
    // لا نُفشل التعديل اليدوي بسبب خطأ في المعاينة
  }
}

/**
 * يفتح نافذة اختيار/لصق صورة أو أكثر (حتى 3 صور) لصف المنتج المحدد حالياً.
 */
function openProductImageDialog() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getActiveSheet();
  const cfg = TEMPLATE_CONFIG;
  const ui = SpreadsheetApp.getUi();

  if (findHeaderCol_(sheet, cfg.IMAGE.URL_HEADER) === -1) {
    ui.alert(
      'صور المنتجات',
      'تبويب «' + sheet.getName() + '» لا يحتوي على عمود «' + cfg.IMAGE.URL_HEADER + '».',
      ui.Button.OK
    );
    return;
  }

  const active = sheet.getActiveRange();
  const row = active ? active.getRow() : 0;
  if (!row || row < 2) {
    ui.alert(
      'صور المنتجات',
      'حدّد أولاً خلية داخل صف المنتج المطلوب (وليس صف العناوين) ثم أعد فتح القائمة.',
      ui.Button.OK
    );
    return;
  }

  const infoCols = ensureProductImageColumns_(sheet);
  const productCol = findHeaderCol_(sheet, 'المنتج');
  let product = '';
  if (productCol !== -1) {
    product = String(sheet.getRange(row, productCol).getValue() || '').trim();
  }
  const currentUrls = readRowImageUrls_(sheet, row, infoCols.urlCols);

  const info = {
    sheetName: sheet.getName(),
    row: row,
    product: product,
    currentUrls: currentUrls,
    maxImages: cfg.IMAGE.MAX_IMAGES,
  };
  const output = HtmlService.createHtmlOutput(buildProductImageDialogHtml_(info))
    .setWidth(560)
    .setHeight(740);
  ui.showModalDialog(output, 'إدراج صور المنتج');
}

/**
 * يرفع الصور المختارة من نافذة الحوار إلى Drive ويكتب روابطها وصيغ عرضها في الصف.
 */
function uploadProductImageFromDialog(payload) {
  try {
    payload = payload || {};
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const cfg = TEMPLATE_CONFIG;
    const imgCfg = cfg.IMAGE;

    const sheetName = String(payload.sheetName || '').trim();
    const sheet = sheetName ? ss.getSheetByName(sheetName) : null;
    if (!sheet) return { ok: false, error: 'تعذر العثور على التبويب المطلوب.' };

    const row = parseInt(payload.row, 10);
    if (!row || row < 2) return { ok: false, error: 'لم يتم تحديد صف صالح.' };

    const info = ensureProductImageColumns_(sheet);
    if (!info) {
      return { ok: false, error: 'لم يُعثر على عمود «' + imgCfg.URL_HEADER + '» في التبويب.' };
    }

    const filesPayload = Array.isArray(payload.images) ? payload.images : [];
    if (!filesPayload.length && payload.base64) {
      filesPayload.push({
        base64: payload.base64,
        mimeType: payload.mimeType,
        fileName: payload.fileName,
      });
    }
    if (!filesPayload.length) return { ok: false, error: 'لم يتم استلام أي صورة.' };

    let existingUrls = readRowImageUrls_(sheet, row, info.urlCols);
    if (payload.replaceExisting === true) existingUrls = [];
    const availableSlots = Math.max(0, imgCfg.MAX_IMAGES - existingUrls.length);
    if (availableSlots === 0) {
      return {
        ok: false,
        error:
          'هذا الصف يحتوي بالفعل على ' + imgCfg.MAX_IMAGES +
          ' صور؛ فعّل خيار «استبدال الصور الحالية» لاستبدالها.',
      };
    }
    if (filesPayload.length > availableSlots) {
      return {
        ok: false,
        error:
          'المتبقي لهذا المنتج ' + availableSlots + ' صورة فقط من أصل ' + imgCfg.MAX_IMAGES +
          '؛ اختر عدداً أقل أو فعّل «استبدال الصور الحالية».',
      };
    }

    // التحقق من جميع الملفات أولاً قبل رفع أي منها حتى لا يُرفع جزء فقط عند وجود خطأ.
    const prepared = [];
    for (let i = 0; i < filesPayload.length; i++) {
      const item = filesPayload[i] || {};
      const mime = String(item.mimeType || 'image/jpeg').toLowerCase();
      if (mime.indexOf('image/') !== 0) {
        return { ok: false, error: 'نوع أحد الملفات غير مدعوم؛ اختر صور JPG أو PNG أو WebP.' };
      }
      const base64 = String(item.base64 || '')
        .replace(/^data:[^;]+;base64,/i, '')
        .replace(/\s+/g, '');
      if (!base64) {
        return { ok: false, error: 'ملف الصورة رقم ' + (i + 1) + ' فارغ.' };
      }
      let bytes;
      try {
        bytes = Utilities.base64Decode(base64);
      } catch (decodeErr) {
        return { ok: false, error: 'تعذر فك ترميز الصورة رقم ' + (i + 1) + '.' };
      }
      if (!bytes || !bytes.length) {
        return { ok: false, error: 'ملف الصورة رقم ' + (i + 1) + ' فارغ.' };
      }
      if (bytes.length > imgCfg.MAX_UPLOAD_BYTES) {
        return {
          ok: false,
          error: 'حجم الصورة رقم ' + (i + 1) + ' أكبر من الحد المسموح (8 ميجابايت).',
        };
      }
      const ext =
        mime.indexOf('png') !== -1
          ? 'png'
          : (mime.indexOf('webp') !== -1 ? 'webp' : 'jpg');
      prepared.push({ bytes: bytes, mime: mime, ext: ext });
    }

    const productCol = findHeaderCol_(sheet, 'المنتج');
    const product = productCol !== -1
      ? String(sheet.getRange(row, productCol).getValue() || '').trim()
      : '';
    const safeName = safeImageFileName_(product || ('منتج_صف_' + row));
    const timeZone = ss.getSpreadsheetTimeZone() || Session.getScriptTimeZone();
    const stamp = Utilities.formatDate(new Date(), timeZone, 'yyyyMMdd_HHmmss');
    const folder = getProductImagesFolder_(ss);

    const newUrls = [];
    let warning = '';
    for (let i = 0; i < prepared.length; i++) {
      const entry = prepared[i];
      const file = folder.createFile(
        Utilities.newBlob(
          entry.bytes,
          entry.mime,
          'صورة_' + safeName + '_' + stamp + '_' + (i + 1) + '.' + entry.ext
        )
      );
      try {
        file.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
      } catch (shareErr) {
        warning =
          'تم حفظ الصور، لكن تعذر ضبط المشاركة العامة تلقائياً؛ ' +
          'شارك مجلد «' + imgCfg.FOLDER_NAME + '» يدوياً بصلاحية «أي شخص لديه الرابط - عارض».';
      }
      newUrls.push('https://drive.google.com/thumbnail?id=' + file.getId() + '&sz=w1000');
    }

    const allUrls = writeRowImageUrls_(sheet, row, info, existingUrls.concat(newUrls));
    try {
      ss.toast(
        'تم حفظ ' + newUrls.length + ' صورة للمنتج في الصف ' + row +
          ' (الإجمالي: ' + allUrls.length + ').',
        'صور المنتجات',
        5
      );
    } catch (toastErr) {}

    return {
      ok: true,
      urls: allUrls,
      added: newUrls.length,
      total: allUrls.length,
      warning: warning,
    };
  } catch (err) {
    return { ok: false, error: err && err.message ? err.message : String(err) };
  }
}

/**
 * يجهّز/يحدّث أعمدة الصور (رابط الصورة 2/3) وأعمدة المعاينة وصيغها لكل التبويبات
 * التي تحتوي «رابط الصورة» (مثل المخزون، المخزون والعروض، العروض) دون حذف أي بيانات.
 */
function setupProductImagePreview() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const cfg = TEMPLATE_CONFIG;
  const imgCfg = cfg.IMAGE;
  let sheetsCount = 0;
  let rowsWithImages = 0;
  let addedColumns = 0;

  ss.getSheets().forEach(function (sheet) {
    const name = sheet.getName();
    if (
      name === cfg.SHEETS.LISTS ||
      name === cfg.SHEETS.EXAMPLES ||
      name === cfg.SHEETS.INSTRUCTIONS ||
      name.indexOf('فواتير') !== -1
    ) {
      return;
    }
    if (findHeaderCol_(sheet, imgCfg.URL_HEADER) === -1) return;

    const beforeLastCol = Math.max(sheet.getLastColumn(), 0);
    const info = ensureProductImageColumns_(sheet);
    if (!info) return;
    addedColumns += Math.max(0, sheet.getLastColumn() - beforeLastCol);

    const lastRow = Math.max(sheet.getLastRow(), 2);
    const count = Math.max(lastRow - 1, 1);
    normalizeProductImageRows_(sheet, info, 2, count);

    const urlValues = sheet.getRange(2, info.urlCols[0], count, 1).getValues();
    for (let i = 0; i < count; i++) {
      if (String(urlValues[i][0] || '').trim()) rowsWithImages++;
    }
    for (let p = 0; p < info.previewCols.length; p++) {
      sheet.setColumnWidth(info.previewCols[p], imgCfg.PREVIEW_COL_WIDTH);
    }
    sheetsCount++;
  });

  const msg = sheetsCount
    ? 'تم تفعيل معاينة الصور في ' + sheetsCount + ' تبويب — ' + rowsWithImages + ' صف يحتوي صور' +
      (addedColumns ? ' (أُضيف ' + addedColumns + ' عمود صور/معاينة).' : '.')
    : 'لم يُعثر على أي تبويب يحتوي عمود «' + imgCfg.URL_HEADER + '».';
  try {
    ss.toast(msg, 'صور المنتجات', 7);
  } catch (toastErr) {}
  return msg;
}

/**
 * يمسح كل صور الصف المحدد (روابط الصور والمعاينات فقط، دون حذف الملفات من Drive).
 */
function clearSelectedProductImage() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getActiveSheet();
  const cfg = TEMPLATE_CONFIG;
  const ui = SpreadsheetApp.getUi();

  if (findHeaderCol_(sheet, cfg.IMAGE.URL_HEADER) === -1) {
    ui.alert(
      'مسح صور المنتج',
      'تبويب «' + sheet.getName() + '» لا يحتوي على عمود «' + cfg.IMAGE.URL_HEADER + '».',
      ui.Button.OK
    );
    return;
  }
  const active = sheet.getActiveRange();
  const row = active ? active.getRow() : 0;
  if (!row || row < 2) {
    ui.alert('مسح صور المنتج', 'حدّد خلية داخل صف المنتج المطلوب أولاً.', ui.Button.OK);
    return;
  }
  const info = ensureProductImageColumns_(sheet);
  if (!info) return;
  const productCol = findHeaderCol_(sheet, 'المنتج');
  const product = productCol !== -1
    ? String(sheet.getRange(row, productCol).getValue() || '').trim()
    : '';
  const label = product || ('الصف ' + row);
  const existingUrls = readRowImageUrls_(sheet, row, info.urlCols);
  if (!existingUrls.length) {
    ui.alert('مسح صور المنتج', 'لا توجد صور محفوظة لـ «' + label + '».', ui.Button.OK);
    return;
  }
  const answer = ui.alert(
    'مسح صور المنتج',
    'هل تريد مسح كل صور «' + label + '» (' + existingUrls.length + ' صورة) من الخلايا المخصصة؟\n' +
      '(لن تُحذف ملفات الصور من Google Drive)',
    ui.Button.YES_NO
  );
  if (answer !== ui.Button.YES) return;

  writeRowImageUrls_(sheet, row, info, []);
  try {
    ss.toast('تم مسح صور «' + label + '».', 'صور المنتجات', 4);
  } catch (toastErr) {}
}

/**
 * يستخرج الرابط من صيغة =IMAGE("...") إن كانت الخلية تحتوي عليها.
 */
function extractUrlFromImageFormula_(formula) {
  const text = String(formula || '').trim();
  if (!text || text.charAt(0) !== '=') return '';
  const match = text.match(/^=\s*(?:IMAGE|HYPERLINK)\s*\(\s*["']([^"']+)["']/i);
  return match && match[1] ? String(match[1]).trim() : '';
}

/**
 * يرجع رابط الصورة المباشر إذا كان رابط Google Drive عادياً (مشاركة/فتح/تحميل).
 */
function normalizeProductImageUrl_(value) {
  const url = String(value || '').trim();
  if (!url) return '';
  if (/drive\.google\.com/i.test(url)) {
    const match =
      url.match(/\/file\/d\/([a-zA-Z0-9_-]{20,})/i) ||
      url.match(/\/d\/([a-zA-Z0-9_-]{20,})/i) ||
      url.match(/[?&]id=([a-zA-Z0-9_-]{20,})/i);
    if (match && match[1]) {
      return 'https://drive.google.com/thumbnail?id=' + match[1] + '&sz=w1000';
    }
  }
  return url;
}

/**
 * يستخرج كل روابط الصور الصالحة من قيمة خلية (رابط واحد أو أكثر مفصولة بسطر/فاصلة/مسافة)
 * أو من صيغة =IMAGE("..."). يوحّد روابط Google Drive ويحذف التكرار مع الحفاظ على الترتيب.
 */
function extractImageUrls_(value) {
  const text = value === null || value === undefined ? '' : String(value).trim();
  if (!text) return [];
  const urls = [];
  const seen = {};
  const add = function (raw) {
    const normalized = normalizeProductImageUrl_(raw);
    if (!normalized || !/^https?:\/\//i.test(normalized)) return;
    if (seen[normalized]) return;
    seen[normalized] = true;
    urls.push(normalized);
  };
  if (text.charAt(0) === '=') {
    const fromFormula = extractUrlFromImageFormula_(text);
    if (fromFormula) add(fromFormula);
    return urls;
  }
  const matches = text.match(/https?:\/\/[^\s,;،؛|"'<>()]+/gi) || [];
  for (let i = 0; i < matches.length; i++) add(matches[i]);
  return urls;
}

function normalizeImageUrlList_(urls) {
  const out = [];
  const seen = {};
  const list = Array.isArray(urls) ? urls : [urls];
  for (let i = 0; i < list.length; i++) {
    const found = extractImageUrls_(list[i]);
    for (let j = 0; j < found.length; j++) {
      if (seen[found[j]]) continue;
      seen[found[j]] = true;
      out.push(found[j]);
    }
  }
  return out;
}

/**
 * يوزّع الروابط على خانات الصور: الأولى والثانية منفردتين، وما زاد عن الحد
 * (3 صور) يُحفظ في الخانة الأخيرة مفصولاً بسطر جديد ليقرأه البوت أيضاً.
 */
function splitImageUrlsForCells_(urls, maxImages) {
  const list = normalizeImageUrlList_(urls || []);
  const limit = Math.max(1, maxImages || TEMPLATE_CONFIG.IMAGE.MAX_IMAGES);
  const cells = [];
  for (let i = 0; i < limit; i++) {
    if (i === limit - 1) {
      cells.push(list.slice(i).join('\n'));
    } else {
      cells.push(list[i] || '');
    }
  }
  return cells;
}

function extractCellImageUrls_(value, formula) {
  const formulaText = String(formula || '').trim();
  if (formulaText.charAt(0) === '=') {
    return extractImageUrls_(formulaText);
  }
  return extractImageUrls_(value);
}

/**
 * صيغة عرض الصورة داخل خلية «صورة المنتج» (تظهر فارغة إذا لم يوجد رابط).
 */
function buildProductPreviewFormula_(urlCellA1) {
  const size = TEMPLATE_CONFIG.IMAGE.PREVIEW_SIZE_PX;
  return '=IF(' + urlCellA1 + '="","",IFERROR(IMAGE(' + urlCellA1 + ',4,' + size + ',' + size + '),""))';
}

function setPreviewFormulaForRow_(sheet, row, urlCol, previewCol) {
  const previewCell = sheet.getRange(row, previewCol);
  previewCell.setFormula(buildProductPreviewFormula_(columnLetter_(urlCol) + row));
  previewCell
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle');
}

/**
 * يضيف عموداً بعنوان محدد في نهاية أعمدة العناوين إن لم يكن موجوداً (دون حذف بيانات).
 */
function ensureImageColumnByHeader_(sheet, header, styleSourceCol, width) {
  let col = findHeaderCol_(sheet, header);
  if (col !== -1) return col;
  const lastCol = Math.max(sheet.getLastColumn(), 1);
  const headers = sheet.getRange(1, 1, 1, lastCol).getValues()[0];
  let lastHeaderCol = 0;
  for (let i = 0; i < headers.length; i++) {
    if (String(headers[i] || '').trim() !== '') lastHeaderCol = i + 1;
  }
  col = Math.max(lastHeaderCol, 1) + 1;
  if (sheet.getMaxColumns() < col) {
    sheet.insertColumnsAfter(sheet.getMaxColumns(), col - sheet.getMaxColumns());
  }
  const headerCell = sheet.getRange(1, col);
  headerCell.setValue(header);
  if (styleSourceCol && styleSourceCol > 0) {
    try {
      sheet.getRange(1, styleSourceCol).copyTo(headerCell, { formatOnly: true });
    } catch (copyErr) {}
  }
  if (width) sheet.setColumnWidth(col, width);
  return col;
}

function columnLetter_(col) {
  let n = Number(col);
  let letters = '';
  while (n > 0) {
    const rem = (n - 1) % 26;
    letters = String.fromCharCode(65 + rem) + letters;
    n = Math.floor((n - 1) / 26);
  }
  return letters;
}

function findHeaderCol_(sheet, header) {
  const lastCol = Math.max(sheet.getLastColumn(), 1);
  const headers = sheet.getRange(1, 1, 1, lastCol).getValues()[0];
  const target = String(header || '').trim();
  for (let i = 0; i < headers.length; i++) {
    if (String(headers[i] || '').trim() === target) return i + 1;
  }
  return -1;
}

/**
 * يضمن وجود أعمدة روابط الصور الثلاثة وأعمدة المعاينة الثلاثة في التبويب،
 * ويعيد أرقام الأعمدة بالترتيب (روابط 1/2/3 ثم معاينات 1/2/3).
 */
function ensureProductImageColumns_(sheet) {
  const cfg = TEMPLATE_CONFIG.IMAGE;
  const baseUrlCol = findHeaderCol_(sheet, cfg.URL_HEADER);
  if (baseUrlCol === -1) return null;

  const urlCols = [];
  for (let i = 0; i < cfg.URL_HEADERS.length; i++) {
    let col = findHeaderCol_(sheet, cfg.URL_HEADERS[i]);
    if (col === -1 && i > 0) {
      col = ensureImageColumnByHeader_(sheet, cfg.URL_HEADERS[i], baseUrlCol, 220);
    }
    if (col === -1) return null;
    urlCols.push(col);
  }

  const previewCols = [];
  for (let p = 0; p < cfg.PREVIEW_HEADERS.length; p++) {
    let col = findHeaderCol_(sheet, cfg.PREVIEW_HEADERS[p]);
    if (col === -1) {
      col = ensureImageColumnByHeader_(
        sheet,
        cfg.PREVIEW_HEADERS[p],
        baseUrlCol,
        cfg.PREVIEW_COL_WIDTH
      );
    }
    previewCols.push(col);
  }
  return { urlCols: urlCols, previewCols: previewCols };
}

/**
 * يقرأ كل روابط الصور المحفوظة في صف (من الأعمدة الثلاثة، بما فيها الروابط
 * الإضافية المفصولة بسطر داخل الخانة الثالثة).
 */
function readRowImageUrls_(sheet, row, urlCols) {
  const urls = [];
  const seen = {};
  for (let i = 0; i < (urlCols || []).length; i++) {
    const cell = sheet.getRange(row, urlCols[i]);
    const found = extractCellImageUrls_(cell.getValue(), cell.getFormula());
    for (let j = 0; j < found.length; j++) {
      if (seen[found[j]]) continue;
      seen[found[j]] = true;
      urls.push(found[j]);
    }
  }
  return urls;
}

/**
 * يكتب روابط الصور في أعمدة الصور الموزّعة، ويحدّث صيغ المعاينة الثلاث وارتفاع الصف.
 */
function writeRowImageUrls_(sheet, row, info, urls) {
  if (!info || !info.urlCols || !info.urlCols.length) return [];
  const normalized = normalizeImageUrlList_(urls || []);
  const cells = splitImageUrlsForCells_(normalized, info.urlCols.length);
  for (let i = 0; i < info.urlCols.length; i++) {
    sheet.getRange(row, info.urlCols[i]).setValue(cells[i]);
  }
  for (let p = 0; p < info.previewCols.length; p++) {
    setPreviewFormulaForRow_(sheet, row, info.urlCols[p], info.previewCols[p]);
  }
  try {
    sheet.setRowHeight(
      row,
      normalized.length
        ? TEMPLATE_CONFIG.IMAGE.ROW_HEIGHT
        : TEMPLATE_CONFIG.IMAGE.DEFAULT_ROW_HEIGHT
    );
  } catch (heightErr) {}
  return normalized;
}

/**
 * يوحّد روابط الصور في نطاق صفوف (بعد التعديل/اللصق): يحوّل روابط Drive،
 * يوزّع الروابط المتعددة على خانات الصور الثلاث، ويحدّث صيغ المعاينة وارتفاعات الصفوف.
 */
function normalizeProductImageRows_(sheet, info, startRow, numRows) {
  if (!info || !info.urlCols || !info.urlCols.length) return;
  const count = Math.max(0, numRows);
  if (!count) return;
  const cols = info.urlCols;
  const valuesByCol = [];
  const formulasByCol = [];
  for (let i = 0; i < cols.length; i++) {
    const range = sheet.getRange(startRow, cols[i], count, 1);
    valuesByCol.push(range.getValues());
    formulasByCol.push(range.getFormulas());
  }
  const outputByCol = [];
  for (let i = 0; i < cols.length; i++) outputByCol.push([]);
  const hasImageFlags = [];

  for (let r = 0; r < count; r++) {
    const rowUrls = [];
    const seen = {};
    for (let c = 0; c < cols.length; c++) {
      const found = extractCellImageUrls_(
        valuesByCol[c][r][0],
        formulasByCol[c][r][0]
      );
      for (let j = 0; j < found.length; j++) {
        if (seen[found[j]]) continue;
        seen[found[j]] = true;
        rowUrls.push(found[j]);
      }
    }
    if (rowUrls.length > 0) {
      const cells = splitImageUrlsForCells_(rowUrls, cols.length);
      for (let c = 0; c < cols.length; c++) {
        outputByCol[c].push([cells[c]]);
      }
    } else {
      // لا تمسح نصاً يدوياً غير رابط؛ اكتفِ بتصفير المعاينة والارتفاع.
      for (let c = 0; c < cols.length; c++) {
        const raw = valuesByCol[c][r][0];
        outputByCol[c].push([
          raw === null || raw === undefined ? '' : String(raw),
        ]);
      }
    }
    hasImageFlags.push(rowUrls.length > 0);
  }

  for (let c = 0; c < cols.length; c++) {
    sheet.getRange(startRow, cols[c], count, 1).setValues(outputByCol[c]);
  }

  for (let p = 0; p < info.previewCols.length; p++) {
    const previewCol = info.previewCols[p];
    const urlColLetter = columnLetter_(cols[p]);
    const formulas = [];
    for (let r = 0; r < count; r++) {
      formulas.push([buildProductPreviewFormula_(urlColLetter + (startRow + r))]);
    }
    const previewRange = sheet.getRange(startRow, previewCol, count, 1);
    previewRange.setFormulas(formulas);
    previewRange
      .setHorizontalAlignment('center')
      .setVerticalAlignment('middle');
    sheet.setColumnWidth(previewCol, TEMPLATE_CONFIG.IMAGE.PREVIEW_COL_WIDTH);
  }

  applyImageRowHeights_(sheet, startRow, hasImageFlags, true);
}

/**
 * يضبط ارتفاعات الصفوف: الصفوف التي تحتوي صورة إلى 88px، وعند التعديل الفردي يعيد
 * الصفوف الفارغة إلى الارتفاع الافتراضي.
 */
function applyImageRowHeights_(sheet, startRow, hasImageFlags, allowResetEmpty) {
  const cfg = TEMPLATE_CONFIG.IMAGE;
  const count = hasImageFlags.length;
  let runStart = -1;
  for (let i = 0; i <= count; i++) {
    const hasImage = i < count && hasImageFlags[i] === true;
    if (hasImage && runStart === -1) {
      runStart = i;
    } else if (!hasImage && runStart !== -1) {
      sheet.setRowHeights(startRow + runStart, i - runStart, cfg.ROW_HEIGHT);
      runStart = -1;
    }
  }
  if (allowResetEmpty) {
    for (let j = 0; j < count; j++) {
      if (hasImageFlags[j]) continue;
      try {
        const row = startRow + j;
        if (sheet.getRowHeight(row) === cfg.ROW_HEIGHT) {
          sheet.setRowHeight(row, cfg.DEFAULT_ROW_HEIGHT);
        }
      } catch (heightErr) {
        // تجاهل
      }
    }
  }
}

function getProductImagesFolder_(ss) {
  let parent = null;
  try {
    const parents = DriveApp.getFileById(ss.getId()).getParents();
    if (parents.hasNext()) parent = parents.next();
  } catch (parentErr) {
    parent = null;
  }
  if (!parent) parent = DriveApp.getRootFolder();
  const name = TEMPLATE_CONFIG.IMAGE.FOLDER_NAME;
  const existing = parent.getFoldersByName(name);
  if (existing.hasNext()) return existing.next();
  return parent.createFolder(name);
}

function safeImageFileName_(value) {
  const cleaned = String(value || '')
    .replace(/[\\/:*?"<>|#%&{}$!'@+`=\s]+/g, '_')
    .replace(/_+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 40);
  return cleaned || 'منتج';
}

/**
 * يبني صفحة نافذة اختيار صورة أو أكثر (حتى 3 صور للمنتج) داخلية حتى لا تحتاج
 * ملف HTML منفصل في Apps Script.
 */
function buildProductImageDialogHtml_(info) {
  const json = JSON.stringify(info || {})
    .replace(/</g, '\\u003c')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');

  const html = [
    '<!DOCTYPE html>',
    '<html dir="rtl" lang="ar">',
    '<head>',
    '<base target="_top">',
    '<meta charset="utf-8">',
    '<style>',
    '  * { box-sizing: border-box; }',
    '  body { margin:0; padding:14px; font-family: Arial, Tahoma, sans-serif; background:#f8fafc; color:#1f2937; }',
    '  .card { background:#ffffff; border:1px solid #cbd5e1; border-radius:12px; padding:14px; margin-bottom:12px; }',
    '  .title { font-size:15px; font-weight:bold; color:#0f766e; margin-bottom:8px; }',
    '  .meta { font-size:13px; color:#475569; line-height:1.8; }',
    '  .meta b { color:#1f2937; }',
    '  .current { margin-top:10px; text-align:center; }',
    '  .current-label, .selected-label { font-size:11.5px; color:#64748b; margin-bottom:6px; }',
    '  .thumb-grid { display:flex; flex-wrap:wrap; gap:8px; justify-content:center; }',
    '  .thumb-grid img { max-height:74px; max-width:110px; border-radius:8px; border:1px solid #cbd5e1; object-fit:cover; }',
    '  .thumb-item { display:flex; flex-direction:column; align-items:center; width:132px; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:6px; }',
    '  .thumb-item img { max-height:100px; max-width:118px; border-radius:8px; border:1px solid #cbd5e1; object-fit:cover; }',
    '  .thumb-name { font-size:10.5px; color:#475569; margin-top:4px; word-break:break-all; text-align:center; line-height:1.5; }',
    '  .thumb-remove { margin-top:4px; border:none; background:#fee2e2; color:#b91c1c; border-radius:6px; padding:3px 8px; font-size:11px; cursor:pointer; font-family:inherit; }',
    '  .drop { border:2px dashed #0f766e; border-radius:12px; background:#f0fdfa; padding:16px 12px; text-align:center; cursor:pointer; transition:background .15s; }',
    '  .drop.drag { background:#ccfbf1; }',
    '  .drop-icon { font-size:28px; margin-bottom:6px; }',
    '  .drop-text { font-size:13px; color:#134e4a; line-height:1.9; }',
    '  .hint { font-size:11px; color:#64748b; margin-top:6px; line-height:1.7; }',
    '  .replace-row { display:none; align-items:center; gap:8px; font-size:12.5px; color:#334155; margin-top:10px; cursor:pointer; }',
    '  #selectedWrap { display:none; margin-top:12px; text-align:center; }',
    '  .btn { width:100%; padding:10px 14px; border:none; border-radius:10px; font-size:14px; font-weight:bold; cursor:pointer; font-family:inherit; }',
    '  .btn-main { background:#0f766e; color:#ffffff; }',
    '  .btn-main:disabled { background:#94a3b8; cursor:not-allowed; }',
    '  .btn-ghost { background:#e2e8f0; color:#334155; margin-top:8px; }',
    '  .status { font-size:12.5px; line-height:1.8; margin-top:10px; padding:8px 10px; border-radius:8px; display:none; white-space:pre-line; }',
    '  .status.info { display:block; background:#e0f2fe; color:#075985; }',
    '  .status.ok { display:block; background:#dcfce7; color:#166534; }',
    '  .status.warn { display:block; background:#fef3c7; color:#92400e; }',
    '  .status.err { display:block; background:#fee2e2; color:#b91c1c; }',
    '</style>',
    '</head>',
    '<body>',
    '  <div class="card">',
    '    <div class="title">🖼️ إدراج صور المنتج</div>',
    '    <div class="meta">',
    '      التبويب: <b id="mSheet"></b><br>',
    '      الصف: <b id="mRow"></b><br>',
    '      المنتج: <b id="mProduct"></b>',
    '    </div>',
    '    <div id="currentWrap" class="current" style="display:none">',
    '      <div class="current-label" id="currentLabel"></div>',
    '      <div id="currentGrid" class="thumb-grid"></div>',
    '    </div>',
    '  </div>',
    '  <div class="card">',
    '    <div id="drop" class="drop" tabindex="0">',
    '      <div class="drop-icon">📷</div>',
    '      <div class="drop-text">اضغط لاختيار صورة أو أكثر من الجهاز<br>أو اسحب الصور وأفلتها هنا<br>أو الصق صورة بـ Ctrl + V</div>',
    '      <div class="hint">JPG / PNG / WebP — تُضغط الصور تلقائياً قبل رفعها</div>',
    '      <div class="hint" id="capacityHint"></div>',
    '    </div>',
    '    <input id="fileInput" type="file" accept="image/*" multiple style="display:none">',
    '    <label id="replaceWrap" class="replace-row"><input id="replaceExisting" type="checkbox"> استبدال الصور الحالية بالكامل</label>',
    '    <div id="selectedWrap">',
    '      <div class="selected-label" id="selectedLabel"></div>',
    '      <div id="selectedGrid" class="thumb-grid"></div>',
    '    </div>',
    '    <button id="uploadBtn" class="btn btn-main" style="margin-top:12px" disabled>رفع وحفظ الصور</button>',
    '    <button id="closeBtn" class="btn btn-ghost">إغلاق</button>',
    '    <div id="status" class="status"></div>',
    '  </div>',
    '<script>',
    '(function(){',
    '  var INFO = ' + json + ';',
    '  var MAX_IMAGES = Math.max(1, parseInt(INFO.maxImages, 10) || 3);',
    '  var currentUrls = Array.isArray(INFO.currentUrls) ? INFO.currentUrls.slice() : [];',
    '  if (!currentUrls.length && INFO.currentUrl) currentUrls = [INFO.currentUrl];',
    '  var selected = [];',
    '  function $(id){ return document.getElementById(id); }',
    '  $("mSheet").textContent = INFO.sheetName || "";',
    '  $("mRow").textContent = INFO.row || "";',
    '  $("mProduct").textContent = INFO.product || ("(بدون اسم — الصف " + (INFO.row || "") + ")");',
    '  var replaceBox = $("replaceExisting");',
    '  function replacing(){ return currentUrls.length > 0 && replaceBox.checked; }',
    '  function capacity(){ return replacing() ? MAX_IMAGES : Math.max(0, MAX_IMAGES - currentUrls.length); }',
    '  function setStatus(msg, type){',
    '    var el = $("status");',
    '    el.textContent = msg || "";',
    '    el.className = "status " + (msg ? (type || "info") : "");',
    '  }',
    '  function renderCurrent(){',
    '    var grid = $("currentGrid");',
    '    grid.innerHTML = "";',
    '    if (!currentUrls.length) { $("currentWrap").style.display = "none"; $("replaceWrap").style.display = "none"; return; }',
    '    $("currentWrap").style.display = "block";',
    '    $("replaceWrap").style.display = "flex";',
    '    $("currentLabel").textContent = "الصور الحالية (" + currentUrls.length + ")";',
    '    currentUrls.forEach(function(url){',
    '      var img = document.createElement("img");',
    '      img.src = url;',
    '      img.alt = "صورة حالية";',
    '      img.onerror = function(){ if (img.parentNode) img.parentNode.removeChild(img); };',
    '      grid.appendChild(img);',
    '    });',
    '  }',
    '  function updateCapacityHint(){',
    '    var el = $("capacityHint");',
    '    var remaining = capacity();',
    '    if (currentUrls.length && replaceBox.checked) {',
    '      el.textContent = "سيتم استبدال " + currentUrls.length + " صورة حالية؛ اختر حتى " + MAX_IMAGES + " صور جديدة.";',
    '    } else if (remaining <= 0) {',
    '      el.textContent = "اكتمل الحد الأقصى (" + MAX_IMAGES + " صور). فعّل «استبدال الصور الحالية» لإضافة صور جديدة.";',
    '    } else if (currentUrls.length) {',
    '      el.textContent = "المتبقي لهذا المنتج: " + remaining + " صورة من أصل " + MAX_IMAGES + ".";',
    '    } else {',
    '      el.textContent = "يمكنك اختيار حتى " + MAX_IMAGES + " صور للمنتج.";',
    '    }',
    '  }',
    '  function updateUploadState(){',
    '    var btn = $("uploadBtn");',
    '    var remaining = capacity();',
    '    if (remaining <= 0) {',
    '      btn.disabled = true;',
    '      btn.textContent = "لا توجد مساحة لصور جديدة";',
    '      return;',
    '    }',
    '    if (!selected.length) {',
    '      btn.disabled = true;',
    '      btn.textContent = "رفع وحفظ الصور";',
    '      return;',
    '    }',
    '    btn.disabled = false;',
    '    btn.textContent = "رفع وحفظ " + selected.length + " صورة";',
    '  }',
    '  function renderSelected(){',
    '    var grid = $("selectedGrid");',
    '    grid.innerHTML = "";',
    '    if (!selected.length) {',
    '      $("selectedWrap").style.display = "none";',
    '      $("selectedLabel").textContent = "";',
    '      updateUploadState();',
    '      return;',
    '    }',
    '    $("selectedWrap").style.display = "block";',
    '    $("selectedLabel").textContent = "الصور المختارة (" + selected.length + " من أصل " + capacity() + ")";',
    '    selected.forEach(function(item, idx){',
    '      var wrap = document.createElement("div");',
    '      wrap.className = "thumb-item";',
    '      var img = document.createElement("img");',
    '      img.src = item.dataUrl;',
    '      img.alt = item.fileName || "صورة";',
    '      var name = document.createElement("div");',
    '      name.className = "thumb-name";',
    '      name.textContent = (idx + 1) + ") " + (item.fileName || "صورة") + " — " + item.sizeKb + " KB";',
    '      var remove = document.createElement("button");',
    '      remove.type = "button";',
    '      remove.className = "thumb-remove";',
    '      remove.textContent = "إزالة";',
    '      remove.addEventListener("click", function(){',
    '        selected.splice(idx, 1);',
    '        renderSelected();',
    '        setStatus("", "");',
    '      });',
    '      wrap.appendChild(img);',
    '      wrap.appendChild(name);',
    '      wrap.appendChild(remove);',
    '      grid.appendChild(wrap);',
    '    });',
    '    updateUploadState();',
    '  }',
    '  function processFile(file, done){',
    '    if (!file) { done("لم يتم اختيار ملف."); return; }',
    '    if (!/^image\\//i.test(file.type || "")) {',
    '      done("الملف «" + (file.name || "") + "» ليس صورة. اختر JPG أو PNG أو WebP.");',
    '      return;',
    '    }',
    '    var reader = new FileReader();',
    '    reader.onerror = function(){ done("تعذر قراءة الملف «" + (file.name || "") + "»."); };',
    '    reader.onload = function(ev){',
    '      var img = new Image();',
    '      img.onload = function(){',
    '        try {',
    '          var maxSide = 1000;',
    '          var w = img.naturalWidth || img.width;',
    '          var h = img.naturalHeight || img.height;',
    '          var scale = Math.min(1, maxSide / Math.max(w, h));',
    '          var cw = Math.max(1, Math.round(w * scale));',
    '          var ch = Math.max(1, Math.round(h * scale));',
    '          var canvas = document.createElement("canvas");',
    '          canvas.width = cw; canvas.height = ch;',
    '          var ctx = canvas.getContext("2d");',
    '          ctx.fillStyle = "#ffffff";',
    '          ctx.fillRect(0, 0, cw, ch);',
    '          ctx.drawImage(img, 0, 0, cw, ch);',
    '          var dataUrl = canvas.toDataURL("image/jpeg", 0.85);',
    '          var base64 = dataUrl.split(",")[1] || "";',
    '          done(null, {',
    '            base64: base64,',
    '            mimeType: "image/jpeg",',
    '            fileName: file.name || "صورة.jpg",',
    '            dataUrl: dataUrl,',
    '            sizeKb: Math.max(1, Math.round(base64.length * 0.75 / 1024))',
    '          });',
    '        } catch (err) {',
    '          done("تعذر تجهيز الصورة «" + (file.name || "") + "»: " + (err && err.message ? err.message : err));',
    '        }',
    '      };',
    '      img.onerror = function(){ done("تعذر فتح الصورة «" + (file.name || "") + "». جرّب صورة JPG أو PNG أخرى."); };',
    '      img.src = ev.target.result;',
    '    };',
    '    reader.readAsDataURL(file);',
    '  }',
    '  function pickFiles(fileList){',
    '    var files = [];',
    '    for (var i = 0; i < (fileList ? fileList.length : 0); i++) files.push(fileList[i]);',
    '    if (!files.length) return;',
    '    var limit = capacity();',
    '    if (limit <= 0) {',
    '      setStatus("هذا الصف يحتوي على الحد الأقصى للصور (" + MAX_IMAGES + "). فعّل «استبدال الصور الحالية» لإضافة صور جديدة.", "warn");',
    '      return;',
    '    }',
    '    var skippedMessages = [];',
    '    var imageFiles = [];',
    '    files.forEach(function(file){',
    '      if (file && /^image\\//i.test(file.type || "")) imageFiles.push(file);',
    '      else skippedMessages.push("الملف «" + ((file && file.name) || "") + "» ليس صورة.");',
    '    });',
    '    if (!imageFiles.length) {',
    '      selected = [];',
    '      renderSelected();',
    '      setStatus(skippedMessages.join("\\n") || "اختر صور JPG أو PNG أو WebP.", "err");',
    '      return;',
    '    }',
    '    var accepted = imageFiles.slice(0, limit);',
    '    var truncated = imageFiles.length > limit;',
    '    selected = [];',
    '    renderSelected();',
    '    setStatus("جارٍ تجهيز " + accepted.length + " صورة...", "info");',
    '    var index = 0;',
    '    function next(){',
    '      if (index >= accepted.length) {',
    '        if (!selected.length) {',
    '          setStatus(skippedMessages.join("\\n") || "تعذر تجهيز الصور المختارة.", "err");',
    '        } else if (truncated || skippedMessages.length) {',
    '          var msg = skippedMessages.slice();',
    '          if (truncated) msg.push("تم قبول أول " + limit + " صورة فقط من أصل " + imageFiles.length + " (الحد الأقصى " + MAX_IMAGES + " للمنتج).");',
    '          setStatus("⚠️ " + msg.join("\\n"), "warn");',
    '        } else {',
    '          setStatus("", "");',
    '        }',
    '        renderSelected();',
    '        return;',
    '      }',
    '      var file = accepted[index++];',
    '      processFile(file, function(err, item){',
    '        if (err) skippedMessages.push(err);',
    '        else selected.push(item);',
    '        next();',
    '      });',
    '    }',
    '    next();',
    '  }',
    '  $("drop").addEventListener("click", function(){',
    '    if (capacity() <= 0) {',
    '      setStatus("اكتمل الحد الأقصى للصور. فعّل «استبدال الصور الحالية» أولاً.", "warn");',
    '      return;',
    '    }',
    '    $("fileInput").click();',
    '  });',
    '  $("fileInput").addEventListener("change", function(e){',
    '    pickFiles(e.target.files);',
    '    e.target.value = "";',
    '  });',
    '  replaceBox.addEventListener("change", function(){',
    '    selected = [];',
    '    renderSelected();',
    '    updateCapacityHint();',
    '    setStatus("", "");',
    '  });',
    '  ["dragenter", "dragover"].forEach(function(ev){',
    '    $("drop").addEventListener(ev, function(e){ e.preventDefault(); e.stopPropagation(); $("drop").classList.add("drag"); });',
    '  });',
    '  ["dragleave", "drop"].forEach(function(ev){',
    '    $("drop").addEventListener(ev, function(e){ e.preventDefault(); e.stopPropagation(); $("drop").classList.remove("drag"); });',
    '  });',
    '  $("drop").addEventListener("drop", function(e){',
    '    var dt = e.dataTransfer;',
    '    if (dt && dt.files && dt.files.length) pickFiles(dt.files);',
    '  });',
    '  document.addEventListener("paste", function(e){',
    '    var items = (e.clipboardData && e.clipboardData.items) || [];',
    '    var files = [];',
    '    for (var i = 0; i < items.length; i++) {',
    '      if (items[i].type && items[i].type.indexOf("image/") === 0) {',
    '        var f = items[i].getAsFile();',
    '        if (f) files.push(f);',
    '      }',
    '    }',
    '    if (files.length) {',
    '      e.preventDefault();',
    '      pickFiles(files);',
    '    }',
    '  });',
    '  $("uploadBtn").addEventListener("click", function(){',
    '    if (!selected.length) return;',
    '    var btn = $("uploadBtn");',
    '    btn.disabled = true;',
    '    btn.textContent = "جارٍ رفع " + selected.length + " صورة إلى Google Drive...";',
    '    setStatus("يتم رفع الصور وحفظها في صف المنتج...", "info");',
    '    var imagesPayload = selected.map(function(item){',
    '      return { base64: item.base64, mimeType: item.mimeType, fileName: item.fileName };',
    '    });',
    '    google.script.run',
    '      .withSuccessHandler(function(res){',
    '        if (res && res.ok) {',
    '          var doneMsg = "✅ تم حفظ " + (res.added || 0) + " صورة للمنتج (الإجمالي: " + (res.total || 0) + ").";',
    '          if (res.warning) {',
    '            setStatus("⚠️ " + doneMsg + "\\n" + res.warning, "warn");',
    '            btn.textContent = "تم الحفظ";',
    '            setTimeout(function(){ google.script.host.close(); }, 4500);',
    '          } else {',
    '            setStatus(doneMsg, "ok");',
    '            btn.textContent = "تم الحفظ";',
    '            setTimeout(function(){ google.script.host.close(); }, 1400);',
    '          }',
    '        } else {',
    '          btn.disabled = false;',
    '          btn.textContent = "إعادة المحاولة";',
    '          setStatus("❌ " + ((res && res.error) || "تعذر حفظ الصور."), "err");',
    '        }',
    '      })',
    '      .withFailureHandler(function(err){',
    '        btn.disabled = false;',
    '        btn.textContent = "إعادة المحاولة";',
    '        setStatus("❌ تعذر الاتصال بالسكربت: " + (err && err.message ? err.message : err), "err");',
    '      })',
    '      .uploadProductImageFromDialog({',
    '        sheetName: INFO.sheetName,',
    '        row: INFO.row,',
    '        images: imagesPayload,',
    '        replaceExisting: replacing()',
    '      });',
    '  });',
    '  $("closeBtn").addEventListener("click", function(){ google.script.host.close(); });',
    '  renderCurrent();',
    '  renderSelected();',
    '  updateCapacityHint();',
    '  updateUploadState();',
    '})();',
    '</script>',
    '</body>',
    '</html>',
  ];
  return html.join('\n');
}
