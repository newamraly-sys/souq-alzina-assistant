import json
import re
from typing import Any, Dict, List, Optional
import requests


class InvoiceAndSalesEngine:
    def __init__(self, apps_script_url: str, timeout: int = 30):
        """
        apps_script_url: رابط النشر الخاص بـ Web App في Google Apps Script (Code.gs)
        """
        self.apps_script_url = apps_script_url.strip()
        self.timeout = timeout

    # -------------------------------------------------------------------------
    # 1. جلب المرجع وثوابت النظام من Code.gs (قراءة فقط)
    # -------------------------------------------------------------------------
    def fetch_reference_and_constants(self) -> Dict[str, Any]:
        resp = requests.get(
            self.apps_script_url,
            params={"action": "get_reference_for_bot"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"فشل جلب المرجع والثوابت: {data.get('error')}")
        return data

    # -------------------------------------------------------------------------
    # 2. تطبيع النصوص العربية وتضييق دائرة البحث بالماركة + السعر + القرائن والأسماء البديلة
    # -------------------------------------------------------------------------
    @staticmethod
    def normalize_arabic(text: Optional[str]) -> str:
        if not text:
            return ""
        s = str(text).lower()
        s = re.sub(r"[أإآ]", "ا", s)
        s = s.replace("ة", "ه").replace("ى", "ي")
        s = re.sub(r"[\u064B-\u065F]", "", s)  # إزالة التشكيل
        s = re.sub(r"[^\w\u0600-\u06FF0-9\s]", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    @classmethod
    def _tokenize(cls, norm_text: str) -> List[str]:
        return [t for t in cls.normalize_arabic(norm_text).split(" ") if t]

    def match_line_item(
        self,
        raw_name: str,
        invoice_price: float,
        reference_items: List[Dict[str, Any]],
        constants_list: List[Dict[str, Any]],
        price_tolerance: float = 0.5,
    ) -> Dict[str, Any]:
        """
        يضيق دائرة البحث بالماركة أولاً، ثم يطابق السعر المحدث في المرجع،
        ويستعين بالشكل التجاري والعدد التجاري والمواصفات والأسماء البديلة عند الحاجة.
        """
        constants_map = {c["code"].upper(): c for c in constants_list if c.get("code")}
        norm_raw = self.normalize_arabic(raw_name)
        raw_tokens = set(self._tokenize(norm_raw))

        # الخطوة 1: تضييق الدائرة بالماركة / المفتاح المرجعي
        brand_pool = []
        for ref in reference_items:
            brand_norm = self.normalize_arabic(ref.get("brand_key", ""))
            if brand_norm and brand_norm in norm_raw:
                brand_pool.append(ref)

        narrowed_by_brand = len(brand_pool) > 0
        search_pool = brand_pool if narrowed_by_brand else reference_items

        # الخطوة 2: مطابقة السعر في الفاتورة داخل الدائرة
        price_pool = []
        if invoice_price is not None and invoice_price > 0:
            for ref in search_pool:
                ref_price = float(ref.get("invoice_price") or 0)
                if abs(ref_price - float(invoice_price)) <= price_tolerance:
                    price_pool.append(ref)

        def get_section_name(item_code: str) -> str:
            if not item_code or "-" not in item_code:
                return ""
            prefix = item_code.split("-")[0].strip().upper()
            return constants_map.get(prefix, {}).get("name", "")

        # تطابق مباشر ومحدد بالماركة والسعر
        if len(price_pool) == 1:
            chosen = price_pool[0]
            return {
                "matched": True,
                "item_code": chosen.get("item_code", ""),
                "approved_name": chosen.get("approved_name", raw_name),
                "section": get_section_name(chosen.get("item_code", "")),
                "trade_count": float(chosen.get("trade_count") or 1),
                "retail_shape": chosen.get("retail_shape", ""),
                "retail_price": float(chosen.get("retail_price") or 0),
                "product_image_url": chosen.get("product_image_url", ""),
                "review_note": "" if narrowed_by_brand else "مطابقة بالسعر (يُفضّل مراجعة الاسم)",
            }

        # الخطوة 3: ترجيح القرائن (السعر + الماركة + المواصفات الأساسية + الشكل التجاري + الأسماء البديلة)
        scoring_pool = price_pool if len(price_pool) > 1 else search_pool
        scored = []
        for ref in scoring_pool:
            score = 0.0
            brand_norm = self.normalize_arabic(ref.get("brand_key", ""))
            ref_price = float(ref.get("invoice_price") or 0)

            if brand_norm and brand_norm in norm_raw:
                score += 40.0
            if invoice_price and invoice_price > 0 and abs(ref_price - float(invoice_price)) <= price_tolerance:
                score += 45.0

            aliases_val = ref.get("aliases", "")
            if isinstance(aliases_val, list):
                aliases_str = " ".join(str(a) for a in aliases_val)
            else:
                aliases_str = str(aliases_val or "")

            ref_text_tokens = set(
                self._tokenize(
                    " ".join([
                        str(ref.get("approved_name", "")),
                        aliases_str,
                        str(ref.get("specs", "")),
                        str(ref.get("trade_shape", "")),
                    ])
                )
            )
            overlap = [tok for tok in raw_tokens if len(tok) >= 2 and tok in ref_text_tokens]
            score += len(overlap) * 12.0
            scored.append((score, ref))

        scored.sort(key=lambda x: x[0], reverse=True)

        if scored and scored[0][0] >= 45.0:
            best_score, best_ref = scored[0]
            second_ref = scored[1][1] if len(scored) > 1 else None
            second_score = scored[1][0] if len(scored) > 1 else -1.0

            notes = []
            if second_ref and (best_score - second_score) < 15.0:
                notes.append(f"احتمال قريب مع ({second_ref.get('approved_name')}) - للمراجعة")
            if invoice_price and invoice_price > 0 and len(price_pool) == 0:
                notes.append(
                    f"فرق سعر عن المرجع (الفاتورة: {invoice_price} | المرجع: {best_ref.get('invoice_price')})"
                )

            return {
                "matched": True,
                "item_code": best_ref.get("item_code", ""),
                "approved_name": best_ref.get("approved_name", raw_name),
                "section": get_section_name(best_ref.get("item_code", "")),
                "trade_count": float(best_ref.get("trade_count") or 1),
                "retail_shape": best_ref.get("retail_shape", ""),
                "retail_price": float(best_ref.get("retail_price") or 0),
                "product_image_url": best_ref.get("product_image_url", ""),
                "review_note": " | ".join(notes),
            }

        # حالة نادرة غير محسومة: تُرحّل للمراجعة دون تخمين خاطئ
        return {
            "matched": False,
            "item_code": "REVIEW",
            "approved_name": raw_name,
            "section": "يحتاج تصنيف",
            "trade_count": 1.0,
            "retail_shape": "",
            "retail_price": 0.0,
            "product_image_url": "",
            "review_note": f"⚠️ يحتاج مراجعة: لم يُطابق صنفاً في المرجع ({raw_name} | سعر: {invoice_price})",
        }

    # -------------------------------------------------------------------------
    # 3. تجهيز وترحيل فاتورة الشراء إلى Code.gs (أعمدة A:K فقط بدون إجمالي)
    # -------------------------------------------------------------------------
    def prepare_and_submit_invoice(
        self,
        invoice_number: str,
        invoice_date: str,
        supplier: str,
        raw_items: List[Dict[str, Any]],
        image_url: str = "",
    ) -> Dict[str, Any]:
        """
        raw_items: قائمة عناصر مثل:
        [{"raw_name": "ألفا قطط 20 ك", "quantity": 2, "unit_price": 2150.0}, ...]
        """
        ref_bundle = self.fetch_reference_and_constants()
        reference_items = ref_bundle.get("reference", [])
        constants_list = ref_bundle.get("constants", [])

        prepared_items = []
        for it in raw_items:
            raw_name = str(it.get("raw_name") or it.get("name") or "").strip()
            qty = float(it.get("quantity") or 1)
            unit_price = float(it.get("unit_price") or 0)

            match = self.match_line_item(raw_name, unit_price, reference_items, constants_list)
            trade_count = match["trade_count"] if match["trade_count"] > 0 else 1.0
            unit_cost = round(unit_price / trade_count, 2) if unit_price > 0 else 0.0

            prepared_items.append({
                "raw_name": raw_name,
                "approved_name": match["approved_name"],
                "item_code": match["item_code"],
                "section": match["section"],
                "quantity": qty,
                "unit_price": unit_price,
                "unit_cost": unit_cost,
                "review_note": match["review_note"],
            })

        payload = {
            "action": "add_purchase_invoice",
            "invoice_number": invoice_number,
            "invoice_date": invoice_date,
            "supplier": supplier,
            "image_url": image_url,
            "items": prepared_items,
        }

        resp = requests.post(
            self.apps_script_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        result = resp.json()
        if not result.get("ok"):
            raise RuntimeError(f"فشل ترحيل الفاتورة: {result.get('error')}")
        return result

    # -------------------------------------------------------------------------
    # 4. مسار المبيعات للعميل (فصل صارم: الشكل المتداول والسعر المتداول وصورة المنتج فقط)
    # -------------------------------------------------------------------------
    def get_customer_catalog(self) -> List[Dict[str, Any]]:
        resp = requests.get(
            self.apps_script_url,
            params={"action": "get_catalog"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"فشل جلب كتالوج المبيعات: {data.get('error')}")

        # قصر البيانات المعروضة للعميل على الكود، الاسم، القسم، الشكل المتداول، السعر المتداول، التوفر، ورابط صورة المنتج
        safe_view = []
        for item in data.get("items", []):
            safe_view.append({
                "item_code": item.get("item_code", ""),
                "name": item.get("approved_name", ""),
                "section": item.get("section", ""),
                "retail_shape": item.get("retail_shape", ""),
                "retail_price": item.get("retail_price", 0),
                "specs": item.get("specs", ""),
                "availability": item.get("availability", ""),
                "product_image_url": item.get("product_image_url") or item.get("image_url", ""),
            })
        return safe_view

    def lookup_item_for_customer(self, query_text: str) -> Optional[Dict[str, Any]]:
        """
        يبحث للعميل بكود الصنف (مثل CD-001) أو بالاسم، ويعرض الشكل المتداول والسعر المتداول وصورة المنتج فقط.
        """
        q_norm = self.normalize_arabic(query_text).upper()
        catalog = self.get_customer_catalog()

        # 1. بحث مباشر بكود الصنف
        for item in catalog:
            code = str(item.get("item_code", "")).upper()
            if code and code in q_norm:
                return item

        # 2. بحث بالاسم أو المواصفات
        q_tokens = set(self._tokenize(query_text))
        best_item = None
        best_hits = 0
        for item in catalog:
            hay_tokens = set(self._tokenize(f"{item.get('name', '')} {item.get('specs', '')}"))
            hits = len(q_tokens & hay_tokens)
            if hits > best_hits:
                best_hits = hits
                best_item = item

        return best_item if best_hits > 0 else None


# ==================== مثال تشغيل سريع ====================
if __name__ == "__main__":
    APPS_SCRIPT_URL = "https://script.google.com/macros/s/YOUR_DEPLOYMENT_ID/exec"
    engine = InvoiceAndSalesEngine(APPS_SCRIPT_URL)

    # مثال ترحيل فاتورة شراء (بدون إجمالي، مع رابط الصورة في العمود J والتنبيه في K)
    sample_items = [
        {"raw_name": "ألفا دراي قطط 20 كجم", "quantity": 3, "unit_price": 2150.0},
    ]
    # res = engine.prepare_and_submit_invoice(
    #     invoice_number="INV-1001",
    #     invoice_date="2026-12-14",
    #     supplier="مورد ألفا",
    #     raw_items=sample_items,
    #     image_url="https://drive.google.com/file/d/EXAMPLE/view",
    # )
    # print(json.dumps(res, ensure_ascii=False, indent=2))
