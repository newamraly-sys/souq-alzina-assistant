"""منطق فواتير الشراء المشترك بين بوت Vercel (bot/api/index.py) وبوت Render (whatsapp_bot.py).

يشمل:
- قراءة صورة الفاتورة عبر Gemini وتحويلها إلى JSON منظم.
- إرسال الفاتورة إلى Google Apps Script (تبويب «فواتير الشراء»).
- فحص صحة الـ Webhook (GET) للاستخدام في الفحص الذاتي.
- صياغة الرد الصادق للمدير: لا يُعلن الترحيل إلا بعد نجاح مؤكد،
  ويعرض سبب الفشل وخطوات الإصلاح عند عدم الترحيل.

الاعتماديات القياسية فقط + google-genai (المستخدمة أصلاً في البوتين).
"""

from __future__ import annotations

import base64
import json
import re
import time
from urllib.request import Request, urlopen

try:  # pragma: no cover - يُدار في بيئة التشغيل الفعلية
    from google.genai import types as genai_types
except Exception:  # pragma: no cover
    genai_types = None

from shared_core import safe_error_summary


# النموذج المجاني المتاح حالياً أولاً، ثم بقية النماذج كاحتياطي سريع.
DEFAULT_VISION_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
)

# حدود زمنية صارمة حتى لا تتجاوز دالة Vercel مهلة maxDuration (60 ثانية)
# وتبقى هناك مساحة كافية للترحيل وإرسال الرد النهائي للمدير.
PARSE_TOTAL_BUDGET_SECONDS = 28.0
PER_MODEL_TIMEOUT_SECONDS = 18.0
FORWARD_TIMEOUT_SECONDS = 20.0


def build_gemini_http_options(timeout_seconds, attempts=1):
    """إعداد مهلة زمنية وعدد محاولات محدود لطلبات Gemini (بدون إعادة محاولات تلقائية طويلة)."""
    if genai_types is None:
        return None
    http_options_cls = getattr(genai_types, "HttpOptions", None)
    if http_options_cls is None:
        return None
    kwargs = {"timeout": max(1000, int(float(timeout_seconds) * 1000))}
    retry_cls = getattr(genai_types, "HttpRetryOptions", None)
    if retry_cls is not None:
        kwargs["retry_options"] = retry_cls(attempts=max(1, int(attempts)))
    try:
        return http_options_cls(**kwargs)
    except Exception:
        return None


INVOICE_INSTRUCTION = """
أنت مدقق حسابات ومخازن خبير لمحل «سوق الزينة».
اقرأ صورة الفاتورة المرفقة بدقة تامة واستخرج بنودها في كائن JSON مطابق تماماً للهيكل الآتي:
{{
  "invoice_number": "رقم الفاتورة أو فارغ",
  "date": "التاريخ بصيغة YYYY-MM-DD أو اليوم",
  "party": "اسم المورد أو الشركة",
  "items": [
    {{
      "supplier_code": "كود الصنف الإنجليزي إن وجد مثل mma13-301 أو فارغ",
      "raw_name": "اسم الصنف المطبوع بالفاتورة نصاً",
      "name_ar": "الاسم العربي التجاري الواضح المحدد لماهية الصنف",
      "brand_arabic": "النطق العربي للماركة مثل سوبو أو دودزي",
      "matched_existing_name": "اسم الصنف المطابق تماماً من دليل المحل أدناه إذا وجد تطابق وإلا فارغ",
      "qty": 1,
      "unit_price": 0.0,
      "total": 0.0,
      "detected_weight_kg": 0,
      "detected_wattage": 0,
      "category_guess": "أحد الأقسام التسعة: طعام، رمل قطط، مستلزمات وإكسسوارات، نظافة وعناية، لوازم أسماك الزينة والمعدات، أسماك وكائنات حية، نباتات، طيور زينة حية، نباتات زينة خضراء"
    }}
  ],
  "printed_total": 0.0
}}

القواعد الصارمة:
1. تجاهل أي شخبطة أو خطوط قلم جاف مارة فوق الأرقام والبنود.
2. اعزل كود المورد في supplier_code ولا تدمج ماركات مختلفة أبداً.
3. استخرج قدرة الواط (W) في detected_wattage إذا كان الصنف جهازاً كهربائياً (سخان، كشاف، فلتر).
4. فرّق بدقة بين أطعمة القطط والكلاب والطيور والأسماك.
5. لا تضع قيمة في matched_existing_name إلا إذا كان الصنف مطابقاً بوضوح لصنف في دليل المحل أدناه.
6. اجعل category_guess أحد الأقسام التسعة المذكورة في المثال فقط، واختر الأنسب لماهية الصنف.

دليل الأصناف المعتمدة حالياً للربط:
{catalog_context}
"""


def _clean_json_block(raw_text):
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _normalize_invoice_data(data):
    """توحيد أسماء البنود مع إبقاء الحقول الإضافية كما أرجعها النموذج."""
    if not isinstance(data, dict):
        return None

    items = data.get("items")
    if not isinstance(items, list):
        items = []

    normalized_items = []
    for it in items:
        if not isinstance(it, dict):
            continue
        item_copy = dict(it)
        name_val = str(
            item_copy.get("name_ar")
            or item_copy.get("name")
            or item_copy.get("raw_name")
            or ""
        ).strip()
        raw_val = str(item_copy.get("raw_name") or name_val).strip()
        if name_val:
            item_copy["name_ar"] = name_val
            item_copy["raw_name"] = raw_val
            item_copy.setdefault("name", name_val)
            normalized_items.append(item_copy)

    data["items"] = normalized_items
    return data


def parse_invoice_image(
    img_bytes,
    img_mime="image/jpeg",
    *,
    gemini_client=None,
    catalog_context="",
    vision_models=None,
    total_budget=None,
    per_model_timeout=None,
):
    """قراءة صورة الفاتورة عبر Gemini وإرجاع (data, error) ضمن ميزانية زمنية محددة."""
    if not gemini_client:
        return None, "مفتاح GEMINI_API_KEY غير مضبوط بالسيرفر."
    if genai_types is None:
        return None, "مكتبة google-genai غير متاحة في بيئة التشغيل."

    prompt = INVOICE_INSTRUCTION.format(
        catalog_context=(catalog_context or "لا توجد قائمة أصناف متاحة حالياً.")
    )

    models = tuple(dict.fromkeys(vision_models or DEFAULT_VISION_MODELS))
    budget = float(total_budget or PARSE_TOTAL_BUDGET_SECONDS)
    per_model_cap = float(per_model_timeout or PER_MODEL_TIMEOUT_SECONDS)
    deadline = time.monotonic() + max(2.0, budget)
    last_err = ""

    for model_name in models:
        remaining = deadline - time.monotonic()
        if remaining < 1.0:
            last_err = last_err or "انتهت المهلة المخصصة لقراءة الفاتورة."
            break

        attempt_timeout = min(per_model_cap, max(1.0, remaining))
        attempt_started = time.monotonic()
        try:
            parts = [
                genai_types.Part.from_text(text=prompt),
                genai_types.Part.from_bytes(
                    data=img_bytes, mime_type=img_mime or "image/jpeg"
                ),
            ]
            config_kwargs = {
                "response_mime_type": "application/json",
                "temperature": 0.0,
            }
            http_opts = build_gemini_http_options(attempt_timeout, attempts=1)
            if http_opts is not None:
                config_kwargs["http_options"] = http_opts
            try:
                gen_config = genai_types.GenerateContentConfig(**config_kwargs)
            except Exception:
                config_kwargs.pop("http_options", None)
                gen_config = genai_types.GenerateContentConfig(**config_kwargs)

            resp = gemini_client.models.generate_content(
                model=model_name,
                contents=[genai_types.Content(role="user", parts=parts)],
                config=gen_config,
            )
            raw_text = (resp.text or "").strip()
            if not raw_text:
                last_err = "رد فارغ من النموذج."
                print(
                    f"INVOICE_GEMINI_EMPTY model={model_name} "
                    f"elapsed={time.monotonic() - attempt_started:.2f}s",
                    flush=True,
                )
                continue

            clean_json = _clean_json_block(raw_text)
            data = json.loads(clean_json)
            normalized = _normalize_invoice_data(data)
            if normalized is not None:
                print(
                    f"INVOICE_GEMINI_OK model={model_name} "
                    f"elapsed={time.monotonic() - attempt_started:.2f}s "
                    f"items={len(normalized.get('items') or [])}",
                    flush=True,
                )
                return normalized, None
            last_err = "تعذر تطبيع بيانات الفاتورة."
        except Exception as e:
            last_err = safe_error_summary(e)
            print(
                f"INVOICE_OCR_ERROR ({model_name}) "
                f"elapsed={time.monotonic() - attempt_started:.2f}s: "
                f"{last_err}",
                flush=True,
            )
            if "429" in last_err:
                return (
                    None,
                    "⚠️ تم الوصول للحد المؤقت لطلبات فحص الصور المجاني. "
                    "برجاء الانتظار دقيقة واحدة وإعادة المحاولة.",
                )
            continue

    return None, f"تعذر قراءة الفاتورة بوضوح (السبب التقني: {last_err})"


def _forward_result(ok, message, *, rows_added=0, items_count=0, duplicate=False, raw="", sheet=""):
    return {
        "ok": bool(ok),
        "message": str(message or ""),
        "rows_added": int(rows_added or 0),
        "items_count": int(items_count or 0),
        "duplicate": bool(duplicate),
        "raw": str(raw or ""),
        "sheet": str(sheet or ""),
    }


def forward_invoice_to_apps_script(
    invoice_data,
    img_bytes,
    img_mime="image/jpeg",
    *,
    webhook_url=None,
    timeout=None,
):
    """إرسال الفاتورة إلى Apps Script وإرجاع نتيجة منظمة (ok, message, rows_added...)."""
    if not webhook_url:
        return _forward_result(False, "رابط ORDER_WEBHOOK_URL غير مضبوط في متغيرات البيئة.")

    inv_obj = invoice_data if isinstance(invoice_data, dict) else {}
    items = inv_obj.get("items") or []
    if not items:
        return _forward_result(False, "قائمة الأصناف المستخرجة (items) فارغة.")

    items_count = len(items)
    payload = json.dumps({
        "type": "purchase_invoice",
        "invoice": inv_obj,
        "image_base64": base64.b64encode(img_bytes).decode("utf-8") if img_bytes else "",
        "image_mime": img_mime or "image/jpeg",
    }).encode("utf-8")

    try:
        req = Request(
            webhook_url,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            method="POST",
        )
        effective_timeout = float(
            timeout if timeout is not None else FORWARD_TIMEOUT_SECONDS
        )
        with urlopen(req, timeout=max(2.0, effective_timeout)) as resp:
            body = resp.read().decode("utf-8", errors="replace").strip()
    except Exception as e:
        error_detail = safe_error_summary(e)
        if hasattr(e, "read"):
            try:
                error_detail += " | " + e.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
        print("APPS_SCRIPT_FORWARD_ERROR:", safe_error_summary(e), flush=True)
        return _forward_result(
            False, error_detail, items_count=items_count, raw=error_detail
        )

    print("APPS_SCRIPT_FWD_RES:", body, flush=True)

    try:
        parsed = json.loads(body) if body else None
    except Exception:
        parsed = None

    if not isinstance(parsed, dict):
        return _forward_result(
            False,
            f"رد غير صالح من Apps Script: {body[:160]}",
            items_count=items_count,
            raw=body,
        )

    if parsed.get("status") != "success":
        return _forward_result(
            False,
            parsed.get("message") or body[:160],
            items_count=items_count,
            raw=body,
        )

    duplicate = bool(parsed.get("duplicate"))
    rows_added = int(parsed.get("rows_added") or 0)
    server_items_count = int(parsed.get("items_count") or items_count)
    sheet = str(parsed.get("sheet") or "فواتير الشراء")

    if duplicate:
        return _forward_result(
            True,
            "الفاتورة مسجلة مسبقاً ولم تُضف صفوف جديدة.",
            rows_added=rows_added,
            items_count=server_items_count,
            duplicate=True,
            raw=body,
            sheet=sheet,
        )

    if rows_added <= 0:
        return _forward_result(
            False,
            "تم الاستلام لكن لم تُضف صفوف "
            f"(items_count={server_items_count}, rows_added={rows_added}).",
            rows_added=rows_added,
            items_count=server_items_count,
            raw=body,
            sheet=sheet,
        )

    return _forward_result(
        True,
        f"تمت إضافة {rows_added} صف إلى تبويب «{sheet}».",
        rows_added=rows_added,
        items_count=server_items_count,
        raw=body,
        sheet=sheet,
    )


def check_webhook_health(webhook_url, timeout=8):
    """فحص سريع لرابط Apps Script عبر GET (doGet) وإرجاع {ok, message, raw}."""
    if not webhook_url:
        return {"ok": False, "message": "ORDER_WEBHOOK_URL غير مضبوط.", "raw": ""}
    try:
        req = Request(webhook_url, headers={"User-Agent": "Mozilla/5.0"}, method="GET")
        with urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace").strip()
    except Exception as e:
        detail = safe_error_summary(e)
        if hasattr(e, "read"):
            try:
                detail += " | " + e.read().decode("utf-8", errors="replace")[:200]
            except Exception:
                pass
        return {"ok": False, "message": detail, "raw": ""}

    try:
        parsed = json.loads(body) if body else None
    except Exception:
        parsed = None

    if isinstance(parsed, dict):
        if parsed.get("status") == "success" or parsed.get("ok") is True:
            service = parsed.get("service") or "Apps Script"
            if parsed.get("status") == "success":
                message = f"Webhook يستجيب بنجاح ({service})."
            else:
                message = (
                    "Webhook يستجيب بنجاح (رد عام ok=true) — "
                    "تأكد من دعم purchase_invoice باختبار POST."
                )
            return {
                "ok": True,
                "message": message,
                "raw": body,
            }
        return {
            "ok": False,
            "message": parsed.get("message") or body[:160],
            "raw": body,
        }
    return {
        "ok": False,
        "message": f"رد غير متوقع من Webhook: {body[:160]}",
        "raw": body,
    }


def _to_float(val, default=0.0):
    if val is None or val == "":
        return default
    try:
        cleaned = str(val).translate(str.maketrans(
            "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"
        )).replace(",", "").strip()
        return float(cleaned)
    except (ValueError, TypeError):
        return default


def build_invoice_failure_help():
    """خطوات الإصلاح التي تُعرض للمدير عند فشل قراءة أو ترحيل الفاتورة."""
    return (
        "🛠 *خطوات الإصلاح:*\n"
        "1. تأكد من ضبط `ORDER_WEBHOOK_URL` في متغيرات بيئة الخادم (Vercel / Render) "
        "وأنه رابط `/exec` الخاص بنشر Web App.\n"
        "2. انشر سكربت `purchase_invoices_sheet.gs` عبر Deploy ← New deployment ← Web app "
        "(Execute as: Me | Who has access: Anyone)، وتأكد من وجود تبويب «فواتير الشراء».\n"
        "3. تأكد من ضبط `ADMIN_PHONE` ليطابق رقم واتساب المدير، وأن `GEMINI_API_KEY` صالح لقراءة صورة الفاتورة."
    )


def build_invoice_unexpected_error_reply(error):
    """رد احتياطي يرسل للمدير عند حدوث خطأ غير متوقع حتى لا يبقى دون نتيجة."""
    detail = (
        safe_error_summary(error, limit=300) if error is not None else "سبب غير معروف"
    )
    return (
        "❌ حدث خطأ غير متوقع أثناء معالجة الفاتورة ولم يتم ترحيلها.\n"
        f"السبب التقني: {detail}\n\n"
        f"{build_invoice_failure_help()}"
    )


def format_invoice_summary(inv, forward_result=None):
    """صياغة ملخص الفاتورة مع حالة ترحيل صادقة (لا تدّعي نجاحاً غير مؤكد)."""
    inv = inv if isinstance(inv, dict) else {}
    party = inv.get("party") or "مورد عام"
    inv_no = inv.get("invoice_number") or "بدون رقم"
    date = inv.get("date") or "اليوم"
    lines = [
        "🧾 *تم استلام وقراءة الفاتورة بنجاح*",
        f"🏢 *المورد:* {party} | *رقم:* {inv_no}",
        f"📅 *التاريخ:* {date}\n",
        "📋 *البنود المستخرجة:*",
    ]
    items = inv.get("items") or []
    total_calc = 0.0
    for idx, it in enumerate(items, 1):
        if not isinstance(it, dict):
            continue
        name = it.get("name_ar") or it.get("raw_name") or f"بند {idx}"
        qty = _to_float(it.get("qty"), 1.0)
        price = _to_float(it.get("unit_price"), 0.0)
        raw_tot = it.get("total")
        tot = _to_float(raw_tot, qty * price) if raw_tot not in (None, "") else (qty * price)
        total_calc += tot
        code_str = f" [كود: {it['supplier_code']}]" if it.get("supplier_code") else ""
        lines.append(
            f"{idx}. {name}{code_str}\n"
            f"   الكمية: {qty:g} | السعر: {price:.2f} ج | الإجمالي: {tot:.2f} ج"
        )

    lines.append(f"\n💰 *مجموع البنود المحسوب:* {total_calc:.2f} ج")
    printed_raw = inv.get("printed_total")
    if printed_raw not in (None, "", 0, "0"):
        printed_val = _to_float(printed_raw, 0.0)
        lines.append(f"📑 *الإجمالي المطبوع:* {printed_val:.2f} ج")
        if abs(total_calc - printed_val) > 0.5:
            lines.append(
                "⚠️ *تنبيه:* يوجد فرق بين مجموع البنود المحسوب والإجمالي المطبوع، "
                "يُرجى مراجعة الفاتورة."
            )

    if isinstance(forward_result, dict):
        if forward_result.get("ok"):
            if forward_result.get("duplicate"):
                lines.append(
                    "\n♻️ *الفاتورة مسجلة مسبقاً في تبويب «فواتير الشراء»* — لم تُضف صفوف جديدة."
                )
            else:
                rows_added = int(forward_result.get("rows_added") or 0)
                sheet_name = forward_result.get("sheet") or "فواتير الشراء"
                lines.append(
                    f"\n✅ تم ترحيل *{rows_added}* بند إلى تبويب «{sheet_name}»."
                )
                lines.append(
                    "💡 *يمكنك تعديل أي صنف في الشيت وسيتعلم النظام التسمية تلقائياً.*"
                )
        else:
            reason = forward_result.get("message") or "سبب غير معروف"
            lines.append(
                "\n❌ *لم يتم ترحيل الفاتورة إلى تبويب «فواتير الشراء».*\n"
                f"السبب: {reason}"
            )
            lines.append(build_invoice_failure_help())

    return "\n".join(lines)


def handle_purchase_invoice(
    img_bytes,
    img_mime="image/jpeg",
    *,
    gemini_client=None,
    webhook_url=None,
    catalog_context="",
    vision_models=None,
    deadline=None,
):
    """المسار الكامل: قراءة الفاتورة ثم ترحيلها ثم إرجاع نتيجة ورد جاهز للإرسال.

    deadline: وقت نهائي اختياري (من time.monotonic) لإنهاء القراءة والترحيل
    قبل انتهاء مهلة دالة Vercel، مع ترك مساحة لإرسال الرد النهائي.
    """
    started = time.monotonic()
    parse_budget = PARSE_TOTAL_BUDGET_SECONDS
    if deadline is not None:
        remaining = deadline - started
        if remaining <= 6.0:
            parse_budget = max(2.0, remaining - 3.0)
        else:
            parse_budget = max(
                4.0,
                min(PARSE_TOTAL_BUDGET_SECONDS, remaining - FORWARD_TIMEOUT_SECONDS),
            )

    invoice_json, err = parse_invoice_image(
        img_bytes,
        img_mime or "image/jpeg",
        gemini_client=gemini_client,
        catalog_context=catalog_context,
        vision_models=vision_models,
        total_budget=parse_budget,
    )
    if err or not invoice_json:
        error_text = err or "تعذر قراءة الفاتورة."
        reply = (
            f"❌ تعذر قراءة بيانات الفاتورة:\n{error_text}\n\n"
            f"{build_invoice_failure_help()}"
        )
        print(
            f"INVOICE_PARSE_FAILED elapsed={time.monotonic() - started:.2f}s "
            f"error={error_text[:160]}",
            flush=True,
        )
        return {
            "ok": False,
            "stage": "parse",
            "error": error_text,
            "reply": reply,
            "invoice": None,
            "forward": None,
        }

    forward_timeout = FORWARD_TIMEOUT_SECONDS
    if deadline is not None:
        remaining_after_parse = deadline - time.monotonic()
        forward_timeout = max(3.0, min(FORWARD_TIMEOUT_SECONDS, remaining_after_parse))

    forward_result = forward_invoice_to_apps_script(
        invoice_json,
        img_bytes,
        img_mime or "image/jpeg",
        webhook_url=webhook_url,
        timeout=forward_timeout,
    )
    reply = format_invoice_summary(invoice_json, forward_result)
    ok = bool(forward_result.get("ok"))
    print(
        f"INVOICE_DONE ok={ok} elapsed={time.monotonic() - started:.2f}s",
        flush=True,
    )
    return {
        "ok": ok,
        "stage": "forward",
        "error": "" if ok else forward_result.get("message", ""),
        "reply": reply,
        "invoice": invoice_json,
        "forward": forward_result,
    }
