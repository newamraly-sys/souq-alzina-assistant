/**
 * ورقة «فواتير الشراء» + Webhook موحّد لمحل «سوق الزينة» — Google Apps Script
 * -------------------------------------------------------------------------
 * ينشئ تبويب «فواتير الشراء» ويكتب فيه بنود الفواتير الواردة من بوت واتساب
 * (bot/api/index.py) مع الحفاظ على توافق كامل مع أنواع الطلبات الحالية:
 *   - purchase_invoice : كتابة الفاتورة في تبويب «فواتير الشراء»
 *   - product_info_draft : حفظ مسودة معلومات منتج (من صورة عبوة) في صف المخزون المطابق بحالة «قيد المراجعة»
 *   - question         : تسجيل السؤال في تبويب «أسئلة العملاء»
 *   - products         : تسجيل الطلب في تبويب «الطلبات» + زيادة «عدد الطلبات» بالمخزون
 *
 * المتطلبات المطابقة للبوت:
 *   - يرسل البوت POST بصيغة JSON إلى ORDER_WEBHOOK_URL.
 *   - يتوقع رد JSON فيه status = "success" و rows_added > 0 (لغير المكرر).
 *
 * طريقة الاستخدام المستقلة:
 *   1) Extensions ← Apps Script ← أنشئ ملفاً جديداً والصق هذا المحتوى.
 *   2) اضبط SPREADSHEET_ID أدناه إن لم يكن السكربت مرتبطاً بالجدول.
 *   3) شغّل الدالة buildPurchaseInvoicesSheet مرة واحدة (وافق على الصلاحيات).
 *   4) Deploy ← New deployment ← Web app:
 *        Execute as: Me
 *        Who has access: Anyone
 *   5) ضع رابط /exec في ORDER_WEBHOOK_URL وأعد نشر Vercel / Render / Streamlit.
 *
 * ملاحظة للدمج مع مشروع Apps Script موجود:
 *   - انسخ كل الدوال *ما عدا* doPost و doGet (الموجودتان في نهاية الملف)؛
 *     لأن المشروع القديم يحتوي doPost خاصاً به.
 *   - في بداية doPost القديم أضف:
 *       var body = JSON.parse(e.postData.contents);
 *       if (body && body.type === 'purchase_invoice') {
 *         return ContentService.createTextOutput(
 *           JSON.stringify(handlePurchaseInvoice_(body, e))
 *         ).setMimeType(ContentService.MimeType.JSON);
 *       }
 *   - لا تحتاج لتغيير ORDER_WEBHOOK_URL.
 */

const PI_CONFIG = {
  SHEETS: {
    INVOICES: 'فواتير الشراء',
    QUESTIONS: 'أسئلة العملاء',
    ORDERS: 'الطلبات',
    INVENTORY: 'المخزون',
  },

  // اتركه فارغاً إذا كان السكربت مرتبطاً بالجدول (Bound Script).
  // وإن كان السكربت مستقلاً ضع هنا معرف جدول البيانات (من رابط الجدول).
  SPREADSHEET_ID: '',

  ARCHIVE_IMAGES: true,
  IMAGE_FOLDER_NAME: 'صور فواتير الشراء',

  HEADERS: [
    'تاريخ التسجيل',
    'رقم الفاتورة',
    'تاريخ الفاتورة',
    'المورد',
    'كود الصنف لدى المورد',
    'اسم الصنف',
    'الاسم المطبوع بالفاتورة',
    'الماركة',
    'الصنف المطابق بالمخزون',
    'التصنيف المقترح',
    'الكمية',
    'سعر الوحدة',
    'إجمالي البند',
    'إجمالي الفاتورة المطبوع',
    'ملاحظات',
    'حالة المطابقة',
    'رابط صورة الفاتورة',
    'بصمة التكرار',
  ],

  WIDTHS: [150, 130, 110, 170, 145, 240, 240, 120, 210, 140, 90, 110, 120, 165, 300, 130, 250, 120],

  INVOICE_COL: {
    TIMESTAMP: 1,
    INVOICE_NUMBER: 2,
    INVOICE_DATE: 3,
    PARTY: 4,
    SUPPLIER_CODE: 5,
    NAME: 6,
    RAW_NAME: 7,
    BRAND: 8,
    MATCHED: 9,
    CATEGORY: 10,
    QTY: 11,
    UNIT_PRICE: 12,
    ITEM_TOTAL: 13,
    PRINTED_TOTAL: 14,
    NOTES: 15,
    STATUS: 16,
    IMAGE_URL: 17,
    FINGERPRINT: 18,
  },

  QUESTION_HEADERS: ['تاريخ التسجيل', 'التصنيف', 'السؤال', 'مرفق صورة'],
  QUESTION_WIDTHS: [150, 150, 520, 100],

  ORDER_HEADERS: ['تاريخ التسجيل', 'المنتجات المطلوبة', 'عدد الأصناف'],
  ORDER_WIDTHS: [150, 520, 110],

  COLORS: {
    TEAL: '#0F766E',
    BORDER: '#CBD5E1',
    DARK_TEXT: '#1F2937',
    MUTED: '#475569',
    RED_BG: '#FEE2E2',
    RED_TEXT: '#B91C1C',
    GREEN_BG: '#DCFCE7',
    GREEN_TEXT: '#166534',
    AMBER_BG: '#FDE68A',
    AMBER_TEXT: '#92400E',
  },
};

// ==========================================
// دوال التهيئة والبناء (تُشغَّل يدوياً مرة واحدة)
// ==========================================

/**
 * ينشئ / يهيئ تبويب «فواتير الشراء» داخل الجدول الحالي.
 * آمن عند إعادة التشغيل: لا يمسح البيانات الموجودة إذا كانت العناوين مطابقة.
 */
function buildPurchaseInvoicesSheet() {
  const ss = piGetSpreadsheet_();
  const name = PI_CONFIG.SHEETS.INVOICES;
  let sheet = ss.getSheetByName(name);

  if (!sheet) {
    sheet = ss.insertSheet(name);
    piBuildInvoiceSheet_(sheet);
  } else if (piSheetIsEmpty_(sheet)) {
    piBuildInvoiceSheet_(sheet);
  } else {
    piAssertInvoiceHeaders_(sheet);
    piFormatInvoiceSheet_(sheet);
  }

  try {
    ss.setActiveSheet(sheet);
  } catch (err) {
    // نتجاهل عند التشغيل بدون واجهة
  }
  return sheet.getName();
}

/**
 * ينشئ أوراق المتابعة المساندة (الأسئلة والطلبات) إن لم تكن موجودة.
 * اختيارية — تُنشأ تلقائياً عند أول استقبال لأي طلب من نوعها.
 */
function setupPurchaseInvoicesWorkbook() {
  const ss = piGetSpreadsheet_();
  buildPurchaseInvoicesSheet();
  piEnsureSimpleSheet_(
    ss,
    PI_CONFIG.SHEETS.QUESTIONS,
    PI_CONFIG.QUESTION_HEADERS,
    PI_CONFIG.QUESTION_WIDTHS
  );
  piEnsureSimpleSheet_(
    ss,
    PI_CONFIG.SHEETS.ORDERS,
    PI_CONFIG.ORDER_HEADERS,
    PI_CONFIG.ORDER_WIDTHS
  );
  return 'تم تجهيز أوراق: فواتير الشراء، أسئلة العملاء، الطلبات.';
}

// ==========================================
// نقاط دخول Web App (للاستخدام المستقل)
// ==========================================

function doGet() {
  return piJson_({
    status: 'success',
    service: 'souq-alzina-purchase-invoices',
    message: 'Webhook يعمل بشكل صحيح.',
  });
}

function doPost(e) {
  return piHandleWebhookRequest_(e);
}

/**
 * الموجّه الرئيسي للطلبات — يمكن استدعاؤه من doPost الموجود عند الدمج.
 */
function piHandleWebhookRequest_(e) {
  try {
    const raw = e && e.postData && e.postData.contents ? String(e.postData.contents) : '';
    if (!raw) {
      return piJson_({ status: 'error', message: 'الطلب فارغ.' });
    }

    let body;
    try {
      body = JSON.parse(raw);
    } catch (parseErr) {
      return piJson_({ status: 'error', message: 'صيغة JSON غير صالحة.' });
    }

    if (!body || typeof body !== 'object' || Array.isArray(body)) {
      return piJson_({ status: 'error', message: 'صيغة الطلب غير مدعومة.' });
    }

    const type = piToText_(body.type);

    if (type === 'purchase_invoice') {
      return piJson_(handlePurchaseInvoice_(body, e));
    }
    if (type === 'product_info_draft') {
      return piJson_(handleProductInfoDraft_(body));
    }
    if (type === 'question') {
      return piJson_(handleQuestionLog_(body));
    }
    if (type === 'products' || Array.isArray(body.products)) {
      return piJson_(handleProductOrders_(body));
    }
    // توافق إضافي: أي كائن يحتوي invoice.items يُعامل كفاتورة
    if (body.invoice && Array.isArray(body.invoice.items)) {
      return piJson_(handlePurchaseInvoice_(body, e));
    }

    return piJson_({
      status: 'error',
      message: 'نوع الطلب غير معروف: ' + (type || '(بدون نوع)'),
    });
  } catch (err) {
    console.error('PI_WEBHOOK_ERROR: ' + err);
    return piJson_({
      status: 'error',
      message: 'خطأ غير متوقع: ' + (err && err.message ? err.message : String(err)),
    });
  }
}

// ==========================================
// معالجة الفواتير
// ==========================================

/**
 * يستقبل جسم طلب purchase_invoice:
 * {
 *   type: 'purchase_invoice',
 *   invoice: { invoice_number, date, party, items: [...], printed_total },
 *   image_base64, image_mime
 * }
 * ويعيد: { status, rows_added, items_count, duplicate, ... }
 */
function handlePurchaseInvoice_(body, e) {
  try {
    body = body || {};
    const inv =
      body.invoice && typeof body.invoice === 'object' && !Array.isArray(body.invoice)
        ? body.invoice
        : {};
    const rawItems = Array.isArray(inv.items) ? inv.items : [];
    const items = rawItems.filter(function (it) {
      return it && typeof it === 'object' && !Array.isArray(it);
    });

    if (!items.length) {
      return { status: 'error', message: 'قائمة الأصناف (items) فارغة.' };
    }

    const ss = piGetSpreadsheet_();
    const sheet = piEnsureInvoicesSheet_(ss);

    const imageBase64 = piToText_(body.image_base64);
    const fingerprint = piInvoiceFingerprint_(inv, items, imageBase64);

    // منع التكرار: نفس الصورة/الفاتورة لا تُسجَّل مرتين
    const existingFingerprints = piReadFingerprints_(sheet);
    if (existingFingerprints.indexOf(fingerprint) !== -1) {
      return {
        status: 'success',
        rows_added: items.length, // البوت الحالي يعتبر rows_added = 0 فشلاً
        items_count: items.length,
        duplicate: true,
        message: 'الفاتورة مسجلة مسبقاً ولم تُضف صفوف جديدة.',
        sheet: sheet.getName(),
      };
    }

    let imageUrl = '';
    if (PI_CONFIG.ARCHIVE_IMAGES && imageBase64) {
      try {
        imageUrl = piArchiveInvoiceImage_(ss, body, inv, fingerprint);
      } catch (imgErr) {
        // فشل أرشفة الصورة لا يجب أن يمنع إدخال الفاتورة
        console.error('PI_IMAGE_ARCHIVE_ERROR: ' + imgErr);
      }
    }

    const invoiceNumber = piToText_(inv.invoice_number);
    const invoiceDate = piParseDate_(inv.date);
    const party = piToText_(inv.party);
    const printedTotalRaw = piHasValue_(inv.printed_total)
      ? piToNumber_(inv.printed_total, 0)
      : 0;
    // البوت يتجاهل القيمة 0 كإجمالي مطبوع (قد تكون القيمة الافتراضية عند عدم استخراجه)
    const printedTotal = printedTotalRaw !== 0 ? printedTotalRaw : null;

    const computedTotal = items.reduce(function (sum, it) {
      const qty = piToNumber_(it.qty, 1);
      const price = piToNumber_(it.unit_price, 0);
      const total = piHasValue_(it.total)
        ? piToNumber_(it.total, qty * price)
        : qty * price;
      return sum + total;
    }, 0);

    const totalMismatch =
      printedTotal !== null && Math.abs(computedTotal - printedTotal) > 0.5;
    const mismatchNote = totalMismatch
      ? '⚠️ فرق بين مجموع البنود (' +
        computedTotal.toFixed(2) +
        ') والإجمالي المطبوع (' +
        printedTotal.toFixed(2) +
        ')'
      : '';

    const now = new Date();

    const rows = items.map(function (it) {
      const name = piToText_(it.name_ar || it.name || it.raw_name);
      const rawName = piToText_(it.raw_name || name);
      const supplierCode = piToText_(it.supplier_code);
      const brand = piToText_(it.brand_arabic);
      const matched = piToText_(it.matched_existing_name);
      const category = piToText_(it.category_guess);
      const qty = piToNumber_(it.qty, 1);
      const unitPrice = piToNumber_(it.unit_price, 0);
      const itemTotal = piHasValue_(it.total)
        ? piToNumber_(it.total, qty * unitPrice)
        : qty * unitPrice;

      let status;
      if (!name) {
        status = 'يحتاج مراجعة';
      } else if (matched) {
        status = 'مطابق';
      } else {
        status = 'جديد';
      }

      const notes = [];
      if (mismatchNote) notes.push(mismatchNote);
      if (!matched) notes.push('غير مطابق لصنف مسجل بالمخزون — يحتاج مراجعة يدوية');
      if (!name) notes.push('اسم الصنف غير واضح');

      const weight = piToNumber_(it.detected_weight_kg, 0);
      const wattage = piToNumber_(it.detected_wattage, 0);
      if (weight > 0) notes.push('الوزن: ' + piFormatNumber_(weight) + ' كجم');
      if (wattage > 0) notes.push('القدرة: ' + piFormatNumber_(wattage) + ' واط');

      return [
        now,
        invoiceNumber,
        invoiceDate,
        party,
        supplierCode,
        name,
        rawName,
        brand,
        matched,
        category,
        qty,
        unitPrice,
        itemTotal,
        printedTotal === null ? '' : printedTotal,
        notes.join(' | '),
        status,
        imageUrl,
        fingerprint,
      ];
    });

    const startRow = sheet.getLastRow() + 1;
    const requiredRows = startRow + rows.length - 1;
    if (requiredRows > sheet.getMaxRows()) {
      sheet.insertRowsAfter(sheet.getMaxRows(), requiredRows - sheet.getMaxRows());
      piEnsureInvoiceFilter_(sheet);
    }

    sheet
      .getRange(startRow, 1, rows.length, PI_CONFIG.HEADERS.length)
      .setValues(rows);
    piStyleInvoiceDataRows_(sheet, startRow, rows.length);

    try {
      sheet.hideColumns(PI_CONFIG.INVOICE_COL.FINGERPRINT);
    } catch (hideErr) {
      // نتجاهل إن كانت مخفية بالفعل
    }

    return {
      status: 'success',
      rows_added: rows.length,
      items_count: rows.length,
      duplicate: false,
      invoice_number: invoiceNumber,
      sheet: sheet.getName(),
    };
  } catch (err) {
    console.error('PI_INVOICE_ERROR: ' + err);
    return {
      status: 'error',
      message: 'تعذر حفظ الفاتورة: ' + (err && err.message ? err.message : String(err)),
    };
  }
}

// ==========================================
// معالجة الأسئلة والطلبات (توافق مع البوت والتطبيق)
// ==========================================

function handleQuestionLog_(body) {
  try {
    body = body || {};
    const ss = piGetSpreadsheet_();
    const sheet = piEnsureSimpleSheet_(
      ss,
      PI_CONFIG.SHEETS.QUESTIONS,
      PI_CONFIG.QUESTION_HEADERS,
      PI_CONFIG.QUESTION_WIDTHS
    );

    const question = piToText_(body.question);
    if (!question) {
      return { status: 'success', logged: false };
    }

    const row = [
      new Date(),
      piToText_(body.category) || 'استفسار',
      question,
      body.has_image ? 'نعم' : 'لا',
    ];

    const startRow = sheet.getLastRow() + 1;
    if (startRow > sheet.getMaxRows()) {
      sheet.insertRowsAfter(sheet.getMaxRows(), 1);
    }
    sheet.getRange(startRow, 1, 1, row.length).setValues([row]);

    const range = sheet.getRange(startRow, 1, 1, row.length);
    range
      .setFontFamily('Arial')
      .setFontSize(11)
      .setFontColor(PI_CONFIG.COLORS.DARK_TEXT)
      .setVerticalAlignment('middle')
      .setHorizontalAlignment('right')
      .setWrap(true)
      .setBorder(
        true, true, true, true, true, true,
        PI_CONFIG.COLORS.BORDER,
        SpreadsheetApp.BorderStyle.SOLID
      );
    sheet.getRange(startRow, 1).setNumberFormat('yyyy-mm-dd hh:mm').setHorizontalAlignment('center');
    sheet.getRange(startRow, 4).setHorizontalAlignment('center');

    return { status: 'success', logged: true, sheet: sheet.getName() };
  } catch (err) {
    console.error('PI_QUESTION_ERROR: ' + err);
    return {
      status: 'error',
      message: 'تعذر تسجيل السؤال: ' + (err && err.message ? err.message : String(err)),
    };
  }
}

function handleProductOrders_(body) {
  try {
    body = body || {};
    const raw = Array.isArray(body.products)
      ? body.products
      : body.product
        ? [body.product]
        : [];
    const products = raw
      .map(function (p) { return piToText_(p); })
      .filter(function (p) { return !!p; });

    if (!products.length) {
      return { status: 'success', logged: false };
    }

    const ss = piGetSpreadsheet_();
    const sheet = piEnsureSimpleSheet_(
      ss,
      PI_CONFIG.SHEETS.ORDERS,
      PI_CONFIG.ORDER_HEADERS,
      PI_CONFIG.ORDER_WIDTHS
    );

    const startRow = sheet.getLastRow() + 1;
    if (startRow > sheet.getMaxRows()) {
      sheet.insertRowsAfter(sheet.getMaxRows(), 1);
    }
    const row = [new Date(), products.join('، '), products.length];
    sheet.getRange(startRow, 1, 1, row.length).setValues([row]);

    const range = sheet.getRange(startRow, 1, 1, row.length);
    range
      .setFontFamily('Arial')
      .setFontSize(11)
      .setFontColor(PI_CONFIG.COLORS.DARK_TEXT)
      .setVerticalAlignment('middle')
      .setHorizontalAlignment('right')
      .setWrap(true)
      .setBorder(
        true, true, true, true, true, true,
        PI_CONFIG.COLORS.BORDER,
        SpreadsheetApp.BorderStyle.SOLID
      );
    sheet.getRange(startRow, 1).setNumberFormat('yyyy-mm-dd hh:mm').setHorizontalAlignment('center');
    sheet.getRange(startRow, 3).setHorizontalAlignment('center');

    let inventoryUpdated = 0;
    try {
      inventoryUpdated = piIncrementInventoryOrders_(ss, products);
    } catch (invErr) {
      console.error('PI_INVENTORY_UPDATE_ERROR: ' + invErr);
    }

    return {
      status: 'success',
      logged: true,
      orders_logged: products.length,
      inventory_updated: inventoryUpdated,
      sheet: sheet.getName(),
    };
  } catch (err) {
    console.error('PI_ORDERS_ERROR: ' + err);
    return {
      status: 'error',
      message: 'تعذر تسجيل الطلب: ' + (err && err.message ? err.message : String(err)),
    };
  }
}

/**
 * يزيد عمود «عدد الطلبات» في تبويب «المخزون» للأصناف المطلوبة.
 */
function piIncrementInventoryOrders_(ss, products) {
  const sheet = ss.getSheetByName(PI_CONFIG.SHEETS.INVENTORY);
  if (!sheet) return 0;

  const lastRow = sheet.getLastRow();
  const lastCol = sheet.getLastColumn();
  if (lastRow < 2 || lastCol < 1) return 0;

  const values = sheet.getRange(1, 1, lastRow, lastCol).getValues();
  const headers = values[0].map(function (h) { return piToText_(h); });
  const productCol = headers.indexOf('المنتج');
  const ordersCol = headers.indexOf('عدد الطلبات');
  if (productCol === -1 || ordersCol === -1) return 0;

  const wanted = {};
  products.forEach(function (name) {
    wanted[name] = (wanted[name] || 0) + 1;
  });

  let updated = 0;
  for (let r = 1; r < values.length; r++) {
    const name = piToText_(values[r][productCol]);
    if (name && Object.prototype.hasOwnProperty.call(wanted, name)) {
      const current = piToNumber_(values[r][ordersCol], 0);
      values[r][ordersCol] = current + wanted[name];
      updated += wanted[name];
    }
  }

  if (updated > 0) {
    const counts = [];
    for (let r = 1; r < values.length; r++) {
      counts.push([values[r][ordersCol]]);
    }
    sheet.getRange(2, ordersCol + 1, counts.length, 1).setValues(counts);
  }
  return updated;
}

// ==========================================
// مسودة معلومات المنتج من صور العبوات (product_info_draft)
// ==========================================

/**
 * توحيد النص العربي للمطابقة بين اسم المنتج في تعليق الصورة واسمه في تبويب المخزون.
 */
function piNormArabicKey_(value) {
  let s = String(value || '').toLowerCase();
  s = s.replace(/[\u064B-\u0652\u0640]/g, '');
  s = s.replace(/[أإآٱ]/g, 'ا');
  s = s.replace(/ة/g, 'ه');
  s = s.replace(/ى/g, 'ي');
  s = s.replace(/[٠-٩]/g, function (d) {
    return String('٠١٢٣٤٥٦٧٨٩'.indexOf(d));
  });
  s = s.replace(/[^\u0621-\u064Aa-z0-9]+/g, ' ');
  return s.replace(/\s+/g, ' ').trim();
}

/**
 * يضمن وجود أعمدة معلومات المنتج (مميزات/فوائد/يناسب/حدود وتنبيهات/مصدر/حالة/تاريخ)
 * في رأس تبويب المخزون دون حذف أي بيانات، ويعيد خريطة (اسم العمود -> فهرس 0-based).
 */
function piEnsureInventoryInfoColumns_(sheet, headers, fieldDefs) {
  const map = {};
  let lastHeaderIndex = -1;
  for (let i = 0; i < headers.length; i++) {
    const header = piToText_(headers[i]);
    if (header) {
      map[header] = i;
      lastHeaderIndex = i;
    }
  }
  const styleCol = map['المنتج'] !== undefined ? map['المنتج'] + 1 : 1;
  const added = [];
  fieldDefs.forEach(function (def) {
    if (Object.prototype.hasOwnProperty.call(map, def.header)) return;
    lastHeaderIndex += 1;
    if (sheet.getMaxColumns() < lastHeaderIndex + 1) {
      sheet.insertColumnsAfter(
        sheet.getMaxColumns(),
        lastHeaderIndex + 1 - sheet.getMaxColumns()
      );
    }
    const headerCell = sheet.getRange(1, lastHeaderIndex + 1);
    headerCell.setValue(def.header);
    try {
      sheet.getRange(1, styleCol).copyTo(headerCell, { formatOnly: true });
    } catch (formatErr) {}
    if (def.width) sheet.setColumnWidth(lastHeaderIndex + 1, def.width);
    while (headers.length <= lastHeaderIndex) headers.push('');
    headers[lastHeaderIndex] = def.header;
    map[def.header] = lastHeaderIndex;
    added.push(def.header);
  });
  return { map: map, added: added };
}

/**
 * يستقبل طلب product_info_draft:
 * {
 *   type: 'product_info_draft',
 *   product_hint: 'اسم المنتج كما في تعليق المدير',
 *   info: { specs, features, benefits, suitable_for, limits, info_source, review_status, product_name_on_label },
 *   image_base64, image_mime
 * }
 * ويبحث عن صف المنتج المطابق في تبويب «المخزون» ويكتب الحقول المستخرجة بحالة «قيد المراجعة»
 * (لا ينشئ صف منتج جديداً، ولا يكتب فوق حقل فارغ غير مستخرج).
 */
function handleProductInfoDraft_(body) {
  try {
    body = body || {};
    const info =
      body.info && typeof body.info === 'object' && !Array.isArray(body.info)
        ? body.info
        : {};
    const hintRaw =
      piToText_(body.product_hint) ||
      piToText_(info.product_hint) ||
      piToText_(info.product_name_on_label);
    if (!hintRaw) {
      return {
        status: 'error',
        message: 'اسم المنتج غير محدد في الطلب (product_hint).',
      };
    }

    const ss = piGetSpreadsheet_();
    const sheet = ss.getSheetByName(PI_CONFIG.SHEETS.INVENTORY);
    if (!sheet) {
      return {
        status: 'error',
        message: 'تبويب «' + PI_CONFIG.SHEETS.INVENTORY + '» غير موجود في الجدول.',
      };
    }

    const lastRow = Math.max(sheet.getLastRow(), 1);
    const lastCol = Math.max(sheet.getLastColumn(), 1);
    const values = sheet.getRange(1, 1, lastRow, lastCol).getValues();
    const headers = values[0].map(function (h) { return piToText_(h); });
    const productCol = headers.indexOf('المنتج');
    if (productCol === -1) {
      return {
        status: 'error',
        message: 'عمود «المنتج» غير موجود في تبويب المخزون.',
      };
    }
    const aliasesCol = headers.indexOf('أسماء بديلة');
    const hintKey = piNormArabicKey_(hintRaw);
    if (!hintKey) {
      return { status: 'error', message: 'اسم المنتج في الطلب غير صالح.' };
    }

    const exact = [];
    const partial = [];
    for (let r = 1; r < values.length; r++) {
      const productName = piToText_(values[r][productCol]);
      if (!productName) continue;
      const keys = [piNormArabicKey_(productName)];
      if (aliasesCol !== -1) {
        piToText_(values[r][aliasesCol])
          .split(/[,،;؛\n]+/)
          .forEach(function (alias) {
            const key = piNormArabicKey_(alias);
            if (key) keys.push(key);
          });
      }
      let isExact = false;
      let isPartial = false;
      for (let k = 0; k < keys.length; k++) {
        const key = keys[k];
        if (!key) continue;
        if (key === hintKey) {
          isExact = true;
          break;
        }
        if (
          key.length >= 3 &&
          (hintKey.indexOf(key) !== -1 || key.indexOf(hintKey) !== -1)
        ) {
          isPartial = true;
        }
      }
      const entry = { row: r + 1, name: productName };
      if (isExact) exact.push(entry);
      else if (isPartial) partial.push(entry);
    }

    let match = null;
    if (exact.length === 1) {
      match = exact[0];
    } else if (exact.length > 1) {
      return {
        status: 'error',
        message:
          'يوجد أكثر من منتج مطابق لـ «' + hintRaw + '»: ' +
          exact.map(function (m) { return m.name; }).join('، ') +
          '. اكتب الاسم الأدق بعد كلمة «منتج».',
      };
    } else if (partial.length === 1) {
      match = partial[0];
    } else if (partial.length > 1) {
      return {
        status: 'error',
        message:
          'يوجد أكثر من منتج محتمل لـ «' + hintRaw + '»: ' +
          partial.slice(0, 6).map(function (m) { return m.name; }).join('، ') +
          '. اكتب الاسم الأدق بعد كلمة «منتج».',
      };
    }
    if (!match) {
      return {
        status: 'error',
        message:
          'لم يتم العثور على المنتج «' + hintRaw + '» في تبويب «المخزون». ' +
          'أضفه أولاً بنفس اسمه أو اكتب الاسم الصحيح بعد كلمة «منتج».',
      };
    }

    const fieldDefs = [
      { header: 'مواصفات الغلاف', key: 'specs', width: 210 },
      { header: 'مميزات', key: 'features', width: 280 },
      { header: 'فوائد', key: 'benefits', width: 280 },
      { header: 'يناسب', key: 'suitable_for', width: 220 },
      { header: 'حدود وتنبيهات', key: 'limits', width: 240 },
      { header: 'مصدر المعلومات', key: 'info_source', width: 190 },
      { header: 'حالة المراجعة', key: 'review_status', width: 140 },
      { header: 'تاريخ المراجعة', key: 'review_date', width: 125 },
    ];
    const colInfo = piEnsureInventoryInfoColumns_(sheet, headers, fieldDefs);
    const map = colInfo.map;

    const timezone =
      (typeof Session !== 'undefined' && Session.getScriptTimeZone && Session.getScriptTimeZone()) ||
      'Africa/Cairo';
    const today =
      typeof Utilities !== 'undefined' && Utilities.formatDate
        ? Utilities.formatDate(new Date(), timezone, 'yyyy-MM-dd')
        : '';

    const updated = [];
    fieldDefs.forEach(function (def) {
      let value = '';
      if (def.key === 'info_source') {
        value =
          piToText_(info.info_source) ||
          'ملصق العبوة (قراءة آلية - بانتظار مراجعة المدير)';
      } else if (def.key === 'review_status') {
        value = 'قيد المراجعة';
      } else if (def.key === 'review_date') {
        value = today;
      } else {
        value = piToText_(info[def.key]);
      }
      if (!value) return;
      const col = map[def.header];
      if (col === undefined) return;
      sheet.getRange(match.row, col + 1).setValue(value);
      updated.push(def.header);
    });

    return {
      status: 'success',
      matched_product: match.name,
      updated_fields: updated,
      review_status: 'قيد المراجعة',
      sheet: sheet.getName(),
      message:
        'تم حفظ مسودة معلومات المنتج في صف «' + match.name +
        '» بحالة «قيد المراجعة».',
    };
  } catch (err) {
    console.error('PI_PRODUCT_INFO_ERROR: ' + err);
    return {
      status: 'error',
      message:
        'تعذر حفظ مسودة معلومات المنتج: ' +
        (err && err.message ? err.message : String(err)),
    };
  }
}

// ==========================================
// تجهيز الأوراق والتنسيقات
// ==========================================

function piGetSpreadsheet_() {
  const id = piToText_(PI_CONFIG.SPREADSHEET_ID);
  if (id) {
    return SpreadsheetApp.openById(id);
  }
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  if (!ss) {
    throw new Error(
      'لم يتم العثور على جدول بيانات. اضبط SPREADSHEET_ID في إعدادات السكربت.'
    );
  }
  return ss;
}

function piSheetIsEmpty_(sheet) {
  const lastRow = sheet.getLastRow();
  const lastCol = sheet.getLastColumn();
  return (
    lastRow === 0 ||
    (lastRow === 1 && lastCol <= 1 && sheet.getRange('A1').isBlank())
  );
}

function piEnsureInvoicesSheet_(ss) {
  const name = PI_CONFIG.SHEETS.INVOICES;
  let sheet = ss.getSheetByName(name);
  if (!sheet) {
    sheet = ss.insertSheet(name);
    piBuildInvoiceSheet_(sheet);
    return sheet;
  }
  if (piSheetIsEmpty_(sheet)) {
    piBuildInvoiceSheet_(sheet);
    return sheet;
  }
  piAssertInvoiceHeaders_(sheet);
  return sheet;
}

function piAssertInvoiceHeaders_(sheet) {
  const name = sheet.getName();
  const totalCols = Math.max(PI_CONFIG.HEADERS.length, sheet.getLastColumn());
  const existing = sheet.getRange(1, 1, 1, totalCols).getValues()[0];
  let matches = true;
  for (let i = 0; i < PI_CONFIG.HEADERS.length; i++) {
    if (piToText_(existing[i]) !== PI_CONFIG.HEADERS[i]) {
      matches = false;
      break;
    }
  }
  if (!matches) {
    throw new Error(
      'تبويب «' +
        name +
        '» موجود بعناوين مختلفة. أعد تسميته أو احذفه ثم شغّل buildPurchaseInvoicesSheet لإنشاء تبويب متوافق.'
    );
  }
}

function piBuildInvoiceSheet_(sheet) {
  const cfg = PI_CONFIG;
  const totalCols = cfg.HEADERS.length;

  const existingFilter = sheet.getFilter();
  if (existingFilter) existingFilter.remove();

  sheet.clear();
  sheet.clearConditionalFormatRules();
  sheet.setRightToLeft(true);

  const minRows = Math.max(sheet.getMaxRows(), 500);
  if (sheet.getMaxRows() < minRows) {
    sheet.insertRowsAfter(sheet.getMaxRows(), minRows - sheet.getMaxRows());
  }
  if (sheet.getMaxColumns() < totalCols) {
    sheet.insertColumnsAfter(sheet.getMaxColumns(), totalCols - sheet.getMaxColumns());
  }

  sheet.getRange(1, 1, 1, totalCols).setValues([cfg.HEADERS]);
  piFormatInvoiceSheet_(sheet);
}

function piFormatInvoiceSheet_(sheet) {
  const cfg = PI_CONFIG;
  const totalCols = cfg.HEADERS.length;
  const maxRows = Math.max(sheet.getMaxRows(), 2);

  if (sheet.getMaxColumns() < totalCols) {
    sheet.insertColumnsAfter(sheet.getMaxColumns(), totalCols - sheet.getMaxColumns());
  }
  if (sheet.getMaxRows() < maxRows) {
    sheet.insertRowsAfter(sheet.getMaxRows(), maxRows - sheet.getMaxRows());
  }

  sheet.setRightToLeft(true);
  sheet.showColumns(PI_CONFIG.INVOICE_COL.FINGERPRINT, 1);

  piStyleHeader_(sheet.getRange(1, 1, 1, totalCols));
  sheet.setRowHeight(1, 36);

  cfg.WIDTHS.forEach(function (width, idx) {
    sheet.setColumnWidth(idx + 1, width);
  });

  sheet.setFrozenRows(1);
  sheet.setFrozenColumns(0);

  // تنسيق صفوف البيانات الفارغة/الموجودة
  const dataRows = maxRows - 1;
  if (dataRows > 0) {
    const dataRange = sheet.getRange(2, 1, dataRows, totalCols);
    dataRange
      .setFontFamily('Arial')
      .setFontSize(11)
      .setFontColor(cfg.COLORS.DARK_TEXT)
      .setVerticalAlignment('middle')
      .setHorizontalAlignment('right');

    sheet.getRange(2, 1, dataRows, 1)
      .setNumberFormat('yyyy-mm-dd hh:mm')
      .setHorizontalAlignment('center');
    sheet.getRange(2, 2, dataRows, 1).setNumberFormat('@');
    sheet.getRange(2, 3, dataRows, 1)
      .setNumberFormat('yyyy-mm-dd')
      .setHorizontalAlignment('center');
    sheet.getRange(2, 5, dataRows, 1)
      .setNumberFormat('@')
      .setHorizontalAlignment('center');
    sheet.getRange(2, 11, dataRows, 1)
      .setNumberFormat('0.###')
      .setHorizontalAlignment('center');
    sheet.getRange(2, 12, dataRows, 3).setNumberFormat('#,##0.00');
    sheet.getRange(2, 14, dataRows, 1).setNumberFormat('#,##0.00');
    sheet.getRange(2, 15, dataRows, 1).setWrap(true);
    sheet.getRange(2, 16, dataRows, 1)
      .setHorizontalAlignment('center')
      .setFontWeight('bold');
    sheet.getRange(2, 17, dataRows, 1).setWrap(true);
  }

  // تنسيقات شرطية لحالة المطابقة
  sheet.clearConditionalFormatRules();
  const statusRange = sheet.getRange(2, 16, dataRows, 1);
  const rules = [
    SpreadsheetApp.newConditionalFormatRule()
      .whenTextEqualTo('مطابق')
      .setBackground(cfg.COLORS.GREEN_BG)
      .setFontColor(cfg.COLORS.GREEN_TEXT)
      .setBold(true)
      .setRanges([statusRange])
      .build(),
    SpreadsheetApp.newConditionalFormatRule()
      .whenTextEqualTo('جديد')
      .setBackground(cfg.COLORS.AMBER_BG)
      .setFontColor(cfg.COLORS.AMBER_TEXT)
      .setBold(true)
      .setRanges([statusRange])
      .build(),
    SpreadsheetApp.newConditionalFormatRule()
      .whenTextEqualTo('يحتاج مراجعة')
      .setBackground(cfg.COLORS.RED_BG)
      .setFontColor(cfg.COLORS.RED_TEXT)
      .setBold(true)
      .setRanges([statusRange])
      .build(),
  ];
  sheet.setConditionalFormatRules(rules);

  piEnsureInvoiceFilter_(sheet);
  try {
    sheet.hideColumns(PI_CONFIG.INVOICE_COL.FINGERPRINT);
  } catch (hideErr) {
    // نتجاهل إن تعذر الإخفاء
  }
}

function piEnsureInvoiceFilter_(sheet) {
  try {
    const existing = sheet.getFilter();
    if (existing) existing.remove();
    sheet
      .getRange(1, 1, sheet.getMaxRows(), PI_CONFIG.HEADERS.length)
      .createFilter();
  } catch (err) {
    console.error('PI_FILTER_ERROR: ' + err);
  }
}

function piEnsureSimpleSheet_(ss, name, headers, widths) {
  let sheet = ss.getSheetByName(name);
  if (!sheet) {
    sheet = ss.insertSheet(name);
    piBuildSimpleSheet_(sheet, headers, widths);
    return sheet;
  }
  if (piSheetIsEmpty_(sheet)) {
    piBuildSimpleSheet_(sheet, headers, widths);
    return sheet;
  }

  const totalCols = Math.max(headers.length, sheet.getLastColumn());
  const existing = sheet.getRange(1, 1, 1, totalCols).getValues()[0];
  let matches = true;
  for (let i = 0; i < headers.length; i++) {
    if (piToText_(existing[i]) !== headers[i]) {
      matches = false;
      break;
    }
  }
  if (!matches) {
    throw new Error(
      'تبويب «' + name + '» موجود بعناوين مختلفة؛ أعد تسميته أو احذفه أولاً.'
    );
  }
  return sheet;
}

function piBuildSimpleSheet_(sheet, headers, widths) {
  const cfg = PI_CONFIG;
  const totalCols = headers.length;

  sheet.clear();
  sheet.setRightToLeft(true);
  if (sheet.getMaxColumns() < totalCols) {
    sheet.insertColumnsAfter(sheet.getMaxColumns(), totalCols - sheet.getMaxColumns());
  }

  sheet.getRange(1, 1, 1, totalCols).setValues([headers]);
  piStyleHeader_(sheet.getRange(1, 1, 1, totalCols));
  sheet.setRowHeight(1, 32);

  widths.forEach(function (width, idx) {
    sheet.setColumnWidth(idx + 1, width);
  });

  sheet.setFrozenRows(1);
  sheet.setFrozenColumns(0);
}

function piStyleHeader_(range) {
  const colors = PI_CONFIG.COLORS;
  range
    .setBackground(colors.TEAL)
    .setFontColor('#FFFFFF')
    .setFontWeight('bold')
    .setFontFamily('Arial')
    .setFontSize(11)
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle')
    .setWrap(true)
    .setBorder(
      true, true, true, true, true, true,
      colors.BORDER,
      SpreadsheetApp.BorderStyle.SOLID
    );
}

function piStyleInvoiceDataRows_(sheet, startRow, numRows) {
  if (numRows <= 0) return;
  const cfg = PI_CONFIG;
  const totalCols = cfg.HEADERS.length;
  const range = sheet.getRange(startRow, 1, numRows, totalCols);

  range
    .setFontFamily('Arial')
    .setFontSize(11)
    .setFontColor(cfg.COLORS.DARK_TEXT)
    .setVerticalAlignment('middle')
    .setHorizontalAlignment('right')
    .setBorder(
      true, true, true, true, true, true,
      cfg.COLORS.BORDER,
      SpreadsheetApp.BorderStyle.SOLID
    );

  // أعمدة تُوسَّط: التاريخ والكود والكمية والحالة
  [1, 3, 5, 11, 16].forEach(function (col) {
    sheet.getRange(startRow, col, numRows, 1).setHorizontalAlignment('center');
  });

  sheet.getRange(startRow, 1, numRows, 1).setNumberFormat('yyyy-mm-dd hh:mm');
  sheet.getRange(startRow, 2, numRows, 1).setNumberFormat('@');
  sheet.getRange(startRow, 3, numRows, 1).setNumberFormat('yyyy-mm-dd');
  sheet.getRange(startRow, 5, numRows, 1).setNumberFormat('@');
  sheet.getRange(startRow, 11, numRows, 1).setNumberFormat('0.###');
  sheet.getRange(startRow, 12, numRows, 3).setNumberFormat('#,##0.00');
  sheet.getRange(startRow, 14, numRows, 1).setNumberFormat('#,##0.00');
  sheet.getRange(startRow, 15, numRows, 1).setWrap(true);
  sheet.getRange(startRow, 16, numRows, 1).setFontWeight('bold');
  sheet.getRange(startRow, 17, numRows, 1).setWrap(true);
}

// ==========================================
// أدوات مساعدة للفواتير والصور
// ==========================================

function piReadFingerprints_(sheet) {
  const lastRow = sheet.getLastRow();
  if (lastRow < 2) return [];
  const col = PI_CONFIG.INVOICE_COL.FINGERPRINT;
  const values = sheet.getRange(2, col, lastRow - 1, 1).getValues();
  const out = [];
  for (let i = 0; i < values.length; i++) {
    const value = piToText_(values[i][0]);
    if (value) out.push(value);
  }
  return out;
}

function piInvoiceFingerprint_(inv, items, imageBase64) {
  if (imageBase64) {
    const clean = imageBase64
      .replace(/^data:[^;]+;base64,/i, '')
      .replace(/\s+/g, '');
    return 'img_' + piSha256Hex_(clean);
  }

  const parts = [
    piToText_(inv.invoice_number),
    piToText_(inv.date),
    piToText_(inv.party),
    piToText_(inv.printed_total),
  ];
  items.forEach(function (it) {
    parts.push([
      piToText_(it.supplier_code),
      piToText_(it.name_ar || it.name || it.raw_name),
      piToText_(it.qty),
      piToText_(it.unit_price),
      piToText_(it.total),
    ].join('~'));
  });
  return 'txt_' + piSha256Hex_(parts.join('|'));
}

function piSha256Hex_(value) {
  const bytes = Utilities.computeDigest(
    Utilities.DigestAlgorithm.SHA_256,
    String(value)
  );
  let hex = '';
  for (let i = 0; i < bytes.length; i++) {
    let b = bytes[i];
    if (b < 0) b += 256;
    const h = b.toString(16);
    hex += h.length === 1 ? '0' + h : h;
  }
  return hex;
}

function piArchiveInvoiceImage_(ss, body, inv, fingerprint) {
  const raw = piToText_(body.image_base64);
  if (!raw) return '';
  const base64 = raw
    .replace(/^data:[^;]+;base64,/i, '')
    .replace(/\s+/g, '');
  if (!base64) return '';

  const mime = piToText_(body.image_mime) || 'image/jpeg';
  const bytes = Utilities.base64Decode(base64);
  const ext = piExtFromMime_(mime);
  const folder = piGetImageFolder_(ss);

  const safeNo = piSafeFileName_(piToText_(inv.invoice_number) || 'بدون_رقم');
  const safeDate = piSafeFileName_(piToText_(inv.date) || 'بدون_تاريخ');
  const hashPart = fingerprint.replace(/^img_/, '').slice(0, 8);
  const fileName =
    'فاتورة_' + safeNo + '_' + safeDate + '_' + hashPart + '.' + ext;

  const blob = Utilities.newBlob(bytes, mime, fileName);
  const file = folder.createFile(blob);
  return file.getUrl();
}

function piGetImageFolder_(ss) {
  let parent = null;
  try {
    const parents = DriveApp.getFileById(ss.getId()).getParents();
    if (parents.hasNext()) parent = parents.next();
  } catch (err) {
    parent = null;
  }
  if (!parent) {
    parent = DriveApp.getRootFolder();
  }

  const name = PI_CONFIG.IMAGE_FOLDER_NAME;
  const existing = parent.getFoldersByName(name);
  if (existing.hasNext()) return existing.next();
  return parent.createFolder(name);
}

function piExtFromMime_(mime) {
  const m = String(mime || '').toLowerCase();
  if (m.indexOf('png') !== -1) return 'png';
  if (m.indexOf('webp') !== -1) return 'webp';
  if (m.indexOf('pdf') !== -1) return 'pdf';
  if (m.indexOf('heic') !== -1) return 'heic';
  return 'jpg';
}

function piSafeFileName_(value) {
  const cleaned = piToText_(value)
    .replace(/[\\/:*?"<>|#%&{}$!'@+`=\s]+/g, '_')
    .replace(/_+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 40);
  return cleaned || 'بدون';
}

// ==========================================
// أدوات تحويل عامة
// ==========================================

function piJson_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(
    ContentService.MimeType.JSON
  );
}

function piToText_(value) {
  if (value === null || value === undefined) return '';
  return String(value).trim();
}

function piHasValue_(value) {
  if (value === null || value === undefined) return false;
  if (typeof value === 'string') return value.trim() !== '';
  return true;
}

function piToNumber_(value, fallback) {
  if (!piHasValue_(value)) return fallback;
  const s = piToText_(value)
    .replace(/[٠-٩]/g, function (d) {
      return String('٠١٢٣٤٥٦٧٨٩'.indexOf(d));
    })
    .replace(/[۰-۹]/g, function (d) {
      return String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d));
    })
    .replace(/٫/g, '.')
    .replace(/[٬,]/g, '')
    .replace(/[^\d.\-]/g, '');
  const n = Number(s);
  return isFinite(n) ? n : fallback;
}

function piParseDate_(value) {
  const s = piToText_(value);
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (!m) return s;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return isNaN(d.getTime()) ? s : d;
}

function piFormatNumber_(value) {
  const n = Number(value);
  if (!isFinite(n)) return String(value);
  return String(Math.round(n * 1000) / 1000);
}
