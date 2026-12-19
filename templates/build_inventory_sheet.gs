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
  ],
  WIDTHS: [220, 130, 95, 115, 220, 125, 105, 220, 210, 230],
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
  ['نيو لايف سبكترا 100 مل', 'طعام', 85, 'متوفر', 'أقراص تغذية يومية لأسماك الزينة', '2027-06-30', 0, '', '100 مل - أقراص', 'سبكترا، نيو لايف سبكترا، طعام أسماك'],
  ['جوبي', 'أسماك وكائنات حية', 15, 'متوفر', '', '', 0, '', 'سمكة صغيرة - مناسبة للأحواض المجتمعية', 'سمك جوبي، جوبي'],
  ['سخان حوض 100 واط', 'لوازم أسماك الزينة والمعدات', 450, 'غير متوفر', '', '', 0, '', '100 واط - مناسب حتى 120 لتر', 'سخان، هيتر'],
  ['رمل قطط 5 كجم', 'رمل قطط', 120, 'متوفر', 'رمل متكتل لقطط', '2027-12-31', 0, '', '5 كجم', 'رمل لقطط، رمل قطط'],
  ['طعام قطط 1 كجم', 'طعام', 180, 'متوفر', 'طعام جاف للقطط', '2027-03-15', 0, '', '1 كجم - دجاج', 'دراي قطط، أكل قطط، طعام قطط'],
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
  ['normal', '• رابط الصورة: اختياري حالياً.'],
  ['normal', '• مواصفات الغلاف: وصف مختصر (مقاس، واط، مناسب لحوض...).'],
  ['normal', '• أسماء بديلة: أسماء السوق المتداولة مفصولة بفواصل (مثال: سبكترا، نيو لايف سبكترا — أو لطعام القطط: دراي قطط، أكل قطط، طعام قطط). البوت يطابق سؤال العميل بها ويعرض اسم المنتج الرسمي وسعره، بينما يبقى اسم الصنف في «المنتج» ثابتاً.'],
  ['normal', '• نوع الطعام: اكتب نوع الحيوان بجانب كل طعام في اسم الصنف أو الملاحظات أو الأسماء البديلة (مثال: لأسماك الزينة، للقطط، للكلاب، للطيور) حتى يعرض البوت طعام النوع المسؤول عنه فقط ولا يذكر بقية الأنواع.'],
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
    SpreadsheetApp.getUi()
      .createMenu('قالب المخزون')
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

  // التأكد من كفاية الصفوف والأعمدة للقالب (المخزون يحتاج 501 صف × 10 أعمدة)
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

  const dataRange = sheet.getRange(2, 1, rows, totalCols);
  styleDataRange_(dataRange, [2, 3, 4, 6, 7]);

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
