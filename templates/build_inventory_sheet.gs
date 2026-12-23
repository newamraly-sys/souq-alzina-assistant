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
    'مواصفات الغلاف',
    'أسماء بديلة',
    'صورة المنتج',
  ],
  WIDTHS: [220, 130, 95, 115, 220, 125, 105, 220, 210, 230, 112],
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
  ['نيو لايف سبكترا 100 مل', 'طعام', 85, 'متوفر', 'أقراص تغذية يومية لأسماك الزينة', '2027-06-30', 0, '', '100 مل - أقراص', 'سبكترا، نيو لايف سبكترا، طعام أسماك', ''],
  ['جوبي', 'أسماك وكائنات حية', 15, 'متوفر', '', '', 0, '', 'سمكة صغيرة - مناسبة للأحواض المجتمعية', 'سمك جوبي، جوبي', ''],
  ['سخان حوض 100 واط', 'لوازم أسماك الزينة والمعدات', 450, 'غير متوفر', '', '', 0, '', '100 واط - مناسب حتى 120 لتر', 'سخان، هيتر', ''],
  ['رمل قطط 5 كجم', 'رمل قطط', 120, 'متوفر', 'رمل متكتل لقطط', '2027-12-31', 0, '', '5 كجم', 'رمل لقطط، رمل قطط', ''],
  ['طعام قطط 1 كجم', 'طعام', 180, 'متوفر', 'طعام جاف للقطط', '2027-03-15', 0, '', '1 كجم - دجاج', 'دراي قطط، أكل قطط، طعام قطط', ''],
];

const LIST_NOTES = [
  'أضف أي قسم جديد في العمود A (حتى الصف 100) وسيظهر تلقائياً في القائمة المنسدلة بتبويب «المخزون».',
  'اكتب اسم الصنف الثابت في «المنتج»، والأسماء المتداولة في «أسماء بديلة» مفصولة بفواصل (مثل: دراي قطط، أكل قطط، طعام قطط).',
  'اكتب نوع الحيوان بجانب كل طعام في اسم الصنف أو الملاحظات أو الأسماء البديلة (مثل: لأسماك الزينة، للقطط، للكلاب، للطيور) حتى يعرض البوت طعام النوع المطلوب فقط.',
  'اكتب حالة التوفر «متوفر» أو «غير متوفر» فقط؛ أي صيغة أخرى تُعتبر «غير محدد» ولن تظهر في «إظهار المتوفر فقط».',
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
  ['normal', '• رابط الصورة: الصق رابط صورة (أو من قائمة «🖼️ صور المنتجات» ← «إضافة صورة للمنتج المحدد...» لرفع صورة من جهازك تلقائياً).'],
  ['sub', '• عند الرفع تُحفظ الصورة في مجلد «صور المنتجات» على Google Drive، ويُكتب رابطها في عمود «رابط الصورة»، وتظهر داخل خلية «صورة المنتج» تلقائياً، ويرسلها البوت للعميل عند السؤال عن المنتج.'],
  ['sub', '• لا تستخدم Insert ← Image في Google Sheets للصور التي يقرأها البوت؛ لأنها لا تكتب رابطاً نصياً في خلية «رابط الصورة». استخدم القائمة أو الصق الرابط مباشرة.'],
  ['sub', '• يمكنك لصق رابط مشاركة Google Drive عادي وسيحوّله السكربت تلقائياً إلى رابط مباشر للعرض.'],
  ['sub', '• عمود «صورة المنتج» للمعاينة فقط؛ لا تحذفه ولا تغيّر اسمه (ويُستخدم كاحتياطي إذا كانت خلية «رابط الصورة» فارغة). لتجهيز الصور القديمة دفعة واحدة استخدم «تفعيل معاينة الصور لكل التبويبات».'],
  ['normal', '• مواصفات الغلاف: وصف مختصر (مقاس، واط، مناسب لحوض...).'],
  ['normal', '• أسماء بديلة: أسماء السوق المتداولة مفصولة بفواصل (مثال: سبكترا، نيو لايف سبكترا — أو لطعام القطط: دراي قطط، أكل قطط، طعام قطط). البوت يطابق سؤال العميل بها ويعرض اسم المنتج الرسمي وسعره، بينما يبقى اسم الصنف في «المنتج» ثابتاً.'],
  ['normal', '• نوع الطعام: اكتب نوع الحيوان بجانب كل طعام في اسم الصنف أو الملاحظات أو الأسماء البديلة (مثال: لأسماك الزينة، للقطط، للكلاب، للطيور) حتى يعرض البوت طعام النوع المسؤول عنه فقط ولا يذكر بقية الأنواع.'],
  ['heading', 'الصور داخل الخلايا'],
  ['normal', '• الطريقة الأسهل: حدّد أي خلية في صف المنتج (في تبويب المخزون أو العروض أو المخزون والعروض) ثم من القائمة العلوية «🖼️ صور المنتجات» ← «إضافة صورة للمنتج المحدد...».'],
  ['sub', '• اختر صورة من جهازك أو اسحبها وأفلتها أو الصقها بـ Ctrl+V، ثم اضغط «رفع وحفظ الصورة». تُحفظ في مجلد «صور المنتجات» على Google Drive وتظهر فوراً داخل خلية «صورة المنتج» في نفس الصف.'],
  ['sub', '• أو الصق رابط صورة مباشراً في خلية «رابط الصورة»؛ يظهر تلقائياً في خلية «صورة المنتج» ويتم ضبط ارتفاع الصف.'],
  ['sub', '• لا تستخدم Insert ← Image للصور التي يقرأها البوت؛ الصورة المدرجة من قائمة إدراج لا تُكتب كرابط نصي في «رابط الصورة» فلا يراها البوت في CSV.'],
  ['sub', '• لتفعيل عمود «صورة المنتج» في كل التبويبات الموجودة سابقاً دفعة واحدة: «🖼️ صور المنتجات» ← «تفعيل معاينة الصور لكل التبويبات».'],
  ['sub', '• لمسح صورة صف: حدّد خلية في الصف ثم «🖼️ صور المنتجات» ← «مسح صورة الصف المحدد» (يمسح الرابط والمعاينة فقط ولا يحذف الملف من Drive).'],
  ['normal', '• «رابط الصورة» يبقى كما هو ليقرأه التطبيق والبوت من CSV؛ «صورة المنتج» عمود عرض إضافي فقط. بعد حفظ السكربت في Apps Script أعد تحميل صفحة الجدول (F5) لتظهر القائمة.'],
  ['blank', ''],
  ['heading', 'ملاحظات مهمة'],
  ['normal', '• صف واحد لكل صنف، وبدون صفوف فارغة في المنتصف، وبدون تكرار نفس المنتج.'],
  ['normal', '• «المخزون» هو التبويب الأول حتى يكون هو المُصدَّر افتراضياً عند استخدام رابط export?format=csv بدون gid.'],
  ['normal', '• أي قسم يحتوي كلمة: عرض / عروض / باقة / باقات / توفير يُعامل تلقائياً كعرض في التطبيق.'],
  ['normal', '• لتحديث قائمة الأقسام في جدول موجود مسبقاً دون حذف البيانات: من القائمة «قالب المخزون» ← «تحديث قائمة الأقسام فقط (بدون حذف البيانات)».'],
  ['normal', '• راجع تبويب «أمثلة» لرؤية نماذج إدخال صحيحة.'],
];

/**
 * يضيف قائمة مخصصة عند فتح الجدول (اختياري).
 */
function onOpen() {
  try {
    const ui = SpreadsheetApp.getUi();
    ui.createMenu('🖼️ صور المنتجات')
      .addItem('إضافة صورة للمنتج المحدد...', 'openProductImageDialog')
      .addItem('تفعيل معاينة الصور لكل التبويبات', 'setupProductImagePreview')
      .addItem('مسح صورة الصف المحدد', 'clearSelectedProductImage')
      .addToUi();
    ui.createMenu('قالب المخزون')
      .addItem('🖼️ إضافة صورة للمنتج المحدد...', 'openProductImageDialog')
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
 * كما يضيف عمود «أسماء بديلة» إلى رأس الجدول إن لم يكن موجوداً.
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
    let hasAliases = false;
    let lastHeaderCol = 0;

    for (let i = 0; i < headers.length; i++) {
      const header = String(headers[i] || '').trim();
      if (header) lastHeaderCol = i + 1;
      if (header === 'القسم') categoryCol = i + 1;
      if (header === 'أسماء بديلة') hasAliases = true;
    }
    if (categoryCol === -1) return;

    // إضافة عمود «أسماء بديلة» إن لم يكن موجوداً دون المساس بالأعمدة القائمة.
    if (!hasAliases) {
      const newCol = Math.max(lastHeaderCol, 1) + 1;
      if (sheet.getMaxColumns() < newCol) {
        sheet.insertColumnsAfter(
          sheet.getMaxColumns(),
          newCol - sheet.getMaxColumns()
        );
      }
      const headerCell = sheet.getRange(1, newCol);
      if (!String(headerCell.getValue() || '').trim()) {
        headerCell.setValue('أسماء بديلة');
      }
    }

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

  // التأكد من كفاية الصفوف والأعمدة للقالب (المخزون يحتاج 501 صف × 11 عموداً)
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

  const urlCol = cfg.HEADERS.indexOf(cfg.IMAGE.URL_HEADER) + 1;
  const previewCol = cfg.HEADERS.indexOf(cfg.IMAGE.PREVIEW_HEADER) + 1;
  const centerCols = [2, 3, 4, 6, 7];
  if (previewCol > 0) centerCols.push(previewCol);

  const dataRange = sheet.getRange(2, 1, rows, totalCols);
  styleDataRange_(dataRange, centerCols);

  // عمود معاينة الصور داخل الخلايا: =IMAGE(رابط الصورة)
  if (urlCol > 0 && previewCol > 0) {
    const previewFormulas = [];
    for (let r = 2; r <= rows + 1; r++) {
      previewFormulas.push([buildProductPreviewFormula_(columnLetter_(urlCol) + r)]);
    }
    const previewRange = sheet.getRange(2, previewCol, rows, 1);
    previewRange.setFormulas(previewFormulas);
    previewRange
      .setHorizontalAlignment('center')
      .setVerticalAlignment('middle');
    sheet.setColumnWidth(previewCol, cfg.IMAGE.PREVIEW_COL_WIDTH);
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
 * عند كتابة/لصق رابط صورة في عمود «رابط الصورة»:
 * - يحوّل روابط مشاركة Google Drive إلى رابط مباشر للعرض.
 * - ينشئ عمود «صورة المنتج» تلقائياً إن لم يكن موجوداً.
 * - يكتب صيغة =IMAGE() داخل خلية المعاينة ويضبط ارتفاع الصف.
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
    const urlCol = findHeaderCol_(sheet, cfg.IMAGE.URL_HEADER);
    if (urlCol === -1) return;
    const startCol = e.range.getColumn();
    const endCol = startCol + e.range.getNumColumns() - 1;
    if (urlCol < startCol || urlCol > endCol) return;

    const editStartRow = e.range.getRow();
    const editEndRow = editStartRow + e.range.getNumRows() - 1;
    const startRow = Math.max(editStartRow, 2);
    if (editEndRow < startRow) return;

    const info = ensurePreviewColumn_(sheet, urlCol);
    const previewCol = info.previewCol;
    const numRows = editEndRow - startRow + 1;
    const urlRange = sheet.getRange(startRow, urlCol, numRows, 1);
    const values = urlRange.getValues();
    const cellFormulas = urlRange.getFormulas();
    const formulas = [];
    const hasImageFlags = [];
    const changedLinks = [];

    for (let i = 0; i < numRows; i++) {
      const row = startRow + i;
      let raw = values[i][0] === null || values[i][0] === undefined ? '' : String(values[i][0]).trim();
      const formulaText = cellFormulas[i][0] || '';
      let extracted = '';
      if (formulaText) {
        extracted = extractUrlFromImageFormula_(formulaText);
      }
      if (extracted) {
        const normalizedFormulaUrl = normalizeProductImageUrl_(extracted);
        changedLinks.push({ row: row, value: normalizedFormulaUrl });
        raw = normalizedFormulaUrl;
      } else if (raw && raw.charAt(0) !== '=') {
        const normalized = normalizeProductImageUrl_(raw);
        if (normalized && normalized !== raw) {
          changedLinks.push({ row: row, value: normalized });
          raw = normalized;
        }
      }
      formulas.push([buildProductPreviewFormula_(columnLetter_(urlCol) + row)]);
      hasImageFlags.push(raw !== '');
    }

    changedLinks.forEach(function (item) {
      sheet.getRange(item.row, urlCol).setValue(item.value);
    });

    const previewRange = sheet.getRange(startRow, previewCol, numRows, 1);
    previewRange.setFormulas(formulas);
    previewRange
      .setHorizontalAlignment('center')
      .setVerticalAlignment('middle');
    if (info.created) sheet.setColumnWidth(previewCol, cfg.IMAGE.PREVIEW_COL_WIDTH);

    applyImageRowHeights_(sheet, startRow, hasImageFlags, numRows <= 30);
  } catch (err) {
    // لا نُفشل التعديل اليدوي بسبب خطأ في المعاينة
  }
}

/**
 * يفتح نافذة اختيار/لصق صورة لصف المنتج المحدد حالياً.
 */
function openProductImageDialog() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getActiveSheet();
  const cfg = TEMPLATE_CONFIG;
  const ui = SpreadsheetApp.getUi();

  const urlCol = findHeaderCol_(sheet, cfg.IMAGE.URL_HEADER);
  if (urlCol === -1) {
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

  const productCol = findHeaderCol_(sheet, 'المنتج');
  let product = '';
  if (productCol !== -1) {
    product = String(sheet.getRange(row, productCol).getValue() || '').trim();
  }
  let currentUrl = String(sheet.getRange(row, urlCol).getValue() || '').trim();
  if (currentUrl && currentUrl.charAt(0) === '=') currentUrl = '';

  const info = {
    sheetName: sheet.getName(),
    row: row,
    product: product,
    currentUrl: normalizeProductImageUrl_(currentUrl),
  };
  const output = HtmlService.createHtmlOutput(buildProductImageDialogHtml_(info))
    .setWidth(470)
    .setHeight(610);
  ui.showModalDialog(output, 'إدراج صورة المنتج');
}

/**
 * يرفع الصورة المختارة من نافذة الحوار إلى Drive ويكتب رابطها وصيغة عرضها في الصف.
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

    const urlCol = findHeaderCol_(sheet, imgCfg.URL_HEADER);
    if (urlCol === -1) {
      return { ok: false, error: 'لم يُعثر على عمود «' + imgCfg.URL_HEADER + '» في التبويب.' };
    }

    const mime = String(payload.mimeType || 'image/jpeg').toLowerCase();
    if (mime.indexOf('image/') !== 0) {
      return { ok: false, error: 'نوع الملف غير مدعوم؛ اختر صورة JPG أو PNG أو WebP.' };
    }

    const base64 = String(payload.base64 || '')
      .replace(/^data:[^;]+;base64,/i, '')
      .replace(/\s+/g, '');
    if (!base64) return { ok: false, error: 'لم يتم استلام صورة.' };

    let bytes;
    try {
      bytes = Utilities.base64Decode(base64);
    } catch (decodeErr) {
      return { ok: false, error: 'تعذر فك ترميز الصورة.' };
    }
    if (!bytes || !bytes.length) return { ok: false, error: 'ملف الصورة فارغ.' };
    if (bytes.length > imgCfg.MAX_UPLOAD_BYTES) {
      return { ok: false, error: 'حجم الصورة أكبر من الحد المسموح (8 ميجابايت).' };
    }

    const productCol = findHeaderCol_(sheet, 'المنتج');
    let product = productCol !== -1 ? String(sheet.getRange(row, productCol).getValue() || '').trim() : '';
    const safeName = safeImageFileName_(product || ('منتج_صف_' + row));
    const timeZone = ss.getSpreadsheetTimeZone() || Session.getScriptTimeZone();
    const stamp = Utilities.formatDate(new Date(), timeZone, 'yyyyMMdd_HHmmss');
    const ext = mime.indexOf('png') !== -1 ? 'png' : (mime.indexOf('webp') !== -1 ? 'webp' : 'jpg');

    const folder = getProductImagesFolder_(ss);
    const file = folder.createFile(
      Utilities.newBlob(bytes, mime, 'صورة_' + safeName + '_' + stamp + '.' + ext)
    );

    let warning = '';
    try {
      file.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
    } catch (shareErr) {
      warning =
        'تم حفظ الصورة، لكن تعذر ضبط المشاركة العامة تلقائياً؛ ' +
        'شارك مجلد «' + imgCfg.FOLDER_NAME + '» يدوياً بصلاحية «أي شخص لديه الرابط - عارض».';
    }

    const url = 'https://drive.google.com/thumbnail?id=' + file.getId() + '&sz=w1000';
    const previewInfo = ensurePreviewColumn_(sheet, urlCol);
    sheet.getRange(row, urlCol).setValue(url);
    setPreviewFormulaForRow_(sheet, row, urlCol, previewInfo.previewCol);
    sheet.setRowHeight(row, imgCfg.ROW_HEIGHT);

    try {
      ss.toast('تم إدراج صورة المنتج في الصف ' + row + ' بنجاح.', 'صور المنتجات', 5);
    } catch (toastErr) {}

    return { ok: true, url: url, warning: warning };
  } catch (err) {
    return { ok: false, error: err && err.message ? err.message : String(err) };
  }
}

/**
 * يجهّز/يحدّث عمود «صورة المنتج» وصيغ المعاينة لكل التبويبات التي تحتوي «رابط الصورة»
 * (مثل المخزون، المخزون والعروض، العروض) دون حذف أي بيانات.
 */
function setupProductImagePreview() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const cfg = TEMPLATE_CONFIG;
  const imgCfg = cfg.IMAGE;
  let sheetsCount = 0;
  let rowsWithImages = 0;
  let changedLinks = 0;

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
    const urlCol = findHeaderCol_(sheet, imgCfg.URL_HEADER);
    if (urlCol === -1) return;

    const info = ensurePreviewColumn_(sheet, urlCol);
    const previewCol = info.previewCol;
    const lastRow = Math.max(sheet.getLastRow(), 2);
    const count = Math.max(lastRow - 1, 1);
    const urlRange = sheet.getRange(2, urlCol, count, 1);
    const urlValues = urlRange.getValues();
    const urlFormulas = urlRange.getFormulas();
    const previewFormulas = [];
    const filledRows = [];
    const changedCells = [];

    for (let i = 0; i < count; i++) {
      const row = i + 2;
      let raw = urlValues[i][0] === null || urlValues[i][0] === undefined ? '' : String(urlValues[i][0]).trim();
      const formulaText = urlFormulas[i][0] || '';
      let extracted = '';
      if (formulaText) {
        extracted = extractUrlFromImageFormula_(formulaText);
      }
      if (extracted) {
        const normalizedFormulaUrl = normalizeProductImageUrl_(extracted);
        changedCells.push({ row: row, value: normalizedFormulaUrl });
        raw = normalizedFormulaUrl;
        changedLinks++;
      } else if (raw && raw.charAt(0) !== '=') {
        const normalized = normalizeProductImageUrl_(raw);
        if (normalized && normalized !== raw) {
          changedCells.push({ row: row, value: normalized });
          raw = normalized;
          changedLinks++;
        }
      }
      previewFormulas.push([buildProductPreviewFormula_(columnLetter_(urlCol) + row)]);
      if (raw) {
        filledRows.push(row);
        rowsWithImages++;
      }
    }

    changedCells.forEach(function (item) {
      sheet.getRange(item.row, urlCol).setValue(item.value);
    });

    const previewRange = sheet.getRange(2, previewCol, count, 1);
    previewRange.setFormulas(previewFormulas);
    previewRange
      .setHorizontalAlignment('center')
      .setVerticalAlignment('middle');
    sheet.setColumnWidth(previewCol, imgCfg.PREVIEW_COL_WIDTH);

    if (filledRows.length) {
      let runStart = filledRows[0];
      let prev = filledRows[0];
      for (let j = 1; j < filledRows.length; j++) {
        const r = filledRows[j];
        if (r === prev + 1) {
          prev = r;
          continue;
        }
        sheet.setRowHeights(runStart, prev - runStart + 1, imgCfg.ROW_HEIGHT);
        runStart = r;
        prev = r;
      }
      sheet.setRowHeights(runStart, prev - runStart + 1, imgCfg.ROW_HEIGHT);
    }
    sheetsCount++;
  });

  const msg = sheetsCount
    ? 'تم تفعيل معاينة الصور في ' + sheetsCount + ' تبويب — ' + rowsWithImages + ' صف يحتوي صورة' +
      (changedLinks ? ' (حُوّل ' + changedLinks + ' رابط Drive إلى رابط مباشر).' : '.')
    : 'لم يُعثر على أي تبويب يحتوي عمود «' + imgCfg.URL_HEADER + '».';
  try {
    ss.toast(msg, 'صور المنتجات', 7);
  } catch (toastErr) {}
  return msg;
}

/**
 * يمسح صورة الصف المحدد (الرابط والمعاينة فقط، دون حذف الملف من Drive).
 */
function clearSelectedProductImage() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getActiveSheet();
  const cfg = TEMPLATE_CONFIG;
  const ui = SpreadsheetApp.getUi();

  const urlCol = findHeaderCol_(sheet, cfg.IMAGE.URL_HEADER);
  if (urlCol === -1) {
    ui.alert('مسح صورة المنتج', 'تبويب «' + sheet.getName() + '» لا يحتوي على عمود «' + cfg.IMAGE.URL_HEADER + '».', ui.Button.OK);
    return;
  }
  const active = sheet.getActiveRange();
  const row = active ? active.getRow() : 0;
  if (!row || row < 2) {
    ui.alert('مسح صورة المنتج', 'حدّد خلية داخل صف المنتج المطلوب أولاً.', ui.Button.OK);
    return;
  }
  const productCol = findHeaderCol_(sheet, 'المنتج');
  const product = productCol !== -1 ? String(sheet.getRange(row, productCol).getValue() || '').trim() : '';
  const label = product || ('الصف ' + row);
  const answer = ui.alert(
    'مسح صورة المنتج',
    'هل تريد مسح صورة «' + label + '» من الخلية المخصصة؟\n(لن يُحذف ملف الصورة من Google Drive)',
    ui.Button.YES_NO
  );
  if (answer !== ui.Button.YES) return;

  const previewInfo = ensurePreviewColumn_(sheet, urlCol);
  sheet.getRange(row, urlCol).clearContent();
  setPreviewFormulaForRow_(sheet, row, urlCol, previewInfo.previewCol);
  sheet.setRowHeight(row, cfg.IMAGE.DEFAULT_ROW_HEIGHT);
  try {
    ss.toast('تم مسح صورة «' + label + '».', 'صور المنتجات', 4);
  } catch (toastErr) {}
}

/**
 * يستخرج الرابط من صيغة =IMAGE("...") إن كانت الخلية تحتوي عليها.
 */
function extractUrlFromImageFormula_(formula) {
  const text = String(formula || '').trim();
  if (!text || text.charAt(0) !== '=') return '';
  const match = text.match(/^=\s*IMAGE\s*\(\s*["']([^"']+)["']/i);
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

function ensurePreviewColumn_(sheet, urlCol) {
  const cfg = TEMPLATE_CONFIG.IMAGE;
  let previewCol = findHeaderCol_(sheet, cfg.PREVIEW_HEADER);
  if (previewCol !== -1) return { previewCol: previewCol, created: false };

  const lastCol = Math.max(sheet.getLastColumn(), 1);
  const headers = sheet.getRange(1, 1, 1, lastCol).getValues()[0];
  let lastHeaderCol = 0;
  for (let i = 0; i < headers.length; i++) {
    if (String(headers[i] || '').trim() !== '') lastHeaderCol = i + 1;
  }
  previewCol = Math.max(lastHeaderCol, 1) + 1;
  if (sheet.getMaxColumns() < previewCol) {
    sheet.insertColumnsAfter(sheet.getMaxColumns(), previewCol - sheet.getMaxColumns());
  }
  const headerCell = sheet.getRange(1, previewCol);
  headerCell.setValue(cfg.PREVIEW_HEADER);
  try {
    sheet.getRange(1, urlCol).copyTo(headerCell, { formatOnly: true });
  } catch (copyErr) {}
  sheet.setColumnWidth(previewCol, cfg.PREVIEW_COL_WIDTH);
  return { previewCol: previewCol, created: true };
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
 * يبني صفحة نافذة اختيار الصورة (داخلية حتى لا تحتاج ملف HTML منفصل في Apps Script).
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
    '  .current-label { font-size:11px; color:#64748b; margin-bottom:4px; }',
    '  .current img { max-height:80px; max-width:100%; border-radius:8px; border:1px solid #cbd5e1; }',
    '  .drop { border:2px dashed #0f766e; border-radius:12px; background:#f0fdfa; padding:18px 12px; text-align:center; cursor:pointer; transition:background .15s; }',
    '  .drop.drag { background:#ccfbf1; }',
    '  .drop-icon { font-size:30px; margin-bottom:6px; }',
    '  .drop-text { font-size:13px; color:#134e4a; line-height:1.9; }',
    '  .hint { font-size:11px; color:#64748b; margin-top:6px; }',
    '  #previewWrap { display:none; text-align:center; margin-top:10px; }',
    '  #preview { max-width:100%; max-height:170px; border-radius:10px; border:1px solid #cbd5e1; }',
    '  .file-name { font-size:12px; color:#475569; margin-top:6px; word-break:break-all; }',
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
    '    <div class="title">🖼️ إدراج صورة المنتج</div>',
    '    <div class="meta">',
    '      التبويب: <b id="mSheet"></b><br>',
    '      الصف: <b id="mRow"></b><br>',
    '      المنتج: <b id="mProduct"></b>',
    '    </div>',
    '    <div id="currentWrap" class="current" style="display:none">',
    '      <div class="current-label">الصورة الحالية (سيتم استبدالها بالصورة الجديدة)</div>',
    '      <img id="currentImg" alt="">',
    '    </div>',
    '  </div>',
    '  <div class="card">',
    '    <div id="drop" class="drop" tabindex="0">',
    '      <div class="drop-icon">📷</div>',
    '      <div class="drop-text">اضغط لاختيار صورة من الجهاز<br>أو اسحب الصورة وأفلتها هنا<br>أو الصقها بـ Ctrl + V</div>',
    '      <div class="hint">JPG / PNG / WebP — تُضغط الصورة تلقائياً قبل رفعها</div>',
    '    </div>',
    '    <input id="fileInput" type="file" accept="image/*" style="display:none">',
    '    <div id="previewWrap">',
    '      <img id="preview" alt="معاينة">',
    '      <div id="fileName" class="file-name"></div>',
    '    </div>',
    '    <button id="uploadBtn" class="btn btn-main" style="margin-top:12px" disabled>رفع وحفظ الصورة في الخلية</button>',
    '    <button id="closeBtn" class="btn btn-ghost">إغلاق</button>',
    '    <div id="status" class="status"></div>',
    '  </div>',
    '<script>',
    '(function(){',
    '  var INFO = ' + json + ';',
    '  var selected = null;',
    '  function $(id){ return document.getElementById(id); }',
    '  $("mSheet").textContent = INFO.sheetName || "";',
    '  $("mRow").textContent = INFO.row || "";',
    '  $("mProduct").textContent = INFO.product || "(بدون اسم — الصف " + (INFO.row || "") + ")";',
    '  if (INFO.currentUrl) {',
    '    $("currentWrap").style.display = "block";',
    '    $("currentImg").src = INFO.currentUrl;',
    '    $("currentImg").onerror = function(){ $("currentWrap").style.display = "none"; };',
    '  }',
    '  function setStatus(msg, type) {',
    '    var el = $("status");',
    '    el.textContent = msg || "";',
    '    el.className = "status " + (msg ? (type || "info") : "");',
    '  }',
    '  function pickFile(file) {',
    '    if (!file) return;',
    '    if (!/^image\\//i.test(file.type || "")) {',
    '      setStatus("الملف المختار ليس صورة. اختر JPG أو PNG أو WebP.", "err");',
    '      return;',
    '    }',
    '    setStatus("جارٍ تجهيز الصورة...", "info");',
    '    var reader = new FileReader();',
    '    reader.onerror = function(){ setStatus("تعذر قراءة ملف الصورة.", "err"); };',
    '    reader.onload = function(ev) {',
    '      var img = new Image();',
    '      img.onload = function() {',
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
    '          selected = { base64: dataUrl.split(",")[1], mimeType: "image/jpeg", fileName: file.name || "صورة.jpg" };',
    '          $("preview").src = dataUrl;',
    '          $("previewWrap").style.display = "block";',
    '          $("fileName").textContent = (file.name || "صورة") + " — " + Math.max(1, Math.round(selected.base64.length * 0.75 / 1024)) + " KB تقريباً";',
    '          $("uploadBtn").disabled = false;',
    '          $("uploadBtn").textContent = "رفع وحفظ الصورة في الخلية";',
    '          setStatus("", "");',
    '        } catch (err) {',
    '          setStatus("تعذر تجهيز الصورة: " + (err && err.message ? err.message : err), "err");',
    '        }',
    '      };',
    '      img.onerror = function(){ setStatus("تعذر فتح الصورة. جرّب صورة JPG أو PNG أخرى.", "err"); };',
    '      img.src = ev.target.result;',
    '    };',
    '    reader.readAsDataURL(file);',
    '  }',
    '  $("drop").addEventListener("click", function(){ $("fileInput").click(); });',
    '  $("fileInput").addEventListener("change", function(e){ pickFile(e.target.files && e.target.files[0]); });',
    '  ["dragenter", "dragover"].forEach(function(ev){',
    '    $("drop").addEventListener(ev, function(e){ e.preventDefault(); e.stopPropagation(); $("drop").classList.add("drag"); });',
    '  });',
    '  ["dragleave", "drop"].forEach(function(ev){',
    '    $("drop").addEventListener(ev, function(e){ e.preventDefault(); e.stopPropagation(); $("drop").classList.remove("drag"); });',
    '  });',
    '  $("drop").addEventListener("drop", function(e){',
    '    var dt = e.dataTransfer;',
    '    if (dt && dt.files && dt.files.length) pickFile(dt.files[0]);',
    '  });',
    '  document.addEventListener("paste", function(e){',
    '    var items = (e.clipboardData && e.clipboardData.items) || [];',
    '    for (var i = 0; i < items.length; i++) {',
    '      if (items[i].type && items[i].type.indexOf("image/") === 0) {',
    '        pickFile(items[i].getAsFile());',
    '        e.preventDefault();',
    '        return;',
    '      }',
    '    }',
    '  });',
    '  $("uploadBtn").addEventListener("click", function(){',
    '    if (!selected) return;',
    '    var btn = $("uploadBtn");',
    '    btn.disabled = true;',
    '    btn.textContent = "جارٍ الرفع إلى Google Drive...";',
    '    setStatus("يتم رفع الصورة وحفظها في الخلية المخصصة...", "info");',
    '    google.script.run',
    '      .withSuccessHandler(function(res){',
    '        if (res && res.ok) {',
    '          if (res.warning) {',
    '            setStatus("⚠️ " + res.warning, "warn");',
    '            btn.textContent = "تم الحفظ";',
    '            setTimeout(function(){ google.script.host.close(); }, 4500);',
    '          } else {',
    '            setStatus("✅ تم حفظ الصورة بنجاح داخل خلية «صورة المنتج» للصف " + INFO.row + ".", "ok");',
    '            btn.textContent = "تم الحفظ";',
    '            setTimeout(function(){ google.script.host.close(); }, 1400);',
    '          }',
    '        } else {',
    '          btn.disabled = false;',
    '          btn.textContent = "إعادة المحاولة";',
    '          setStatus("❌ " + ((res && res.error) || "تعذر حفظ الصورة."), "err");',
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
    '        base64: selected.base64,',
    '        mimeType: selected.mimeType,',
    '        fileName: selected.fileName',
    '      });',
    '  });',
    '  $("closeBtn").addEventListener("click", function(){ google.script.host.close(); });',
    '})();',
    '</script>',
    '</body>',
    '</html>',
  ];
  return html.join('\n');
}
