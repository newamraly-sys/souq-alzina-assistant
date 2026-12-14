from typing import Any, Dict, List
from invoice_and_sales_engine import InvoiceAndSalesEngine


class BotSystemController:
    def __init__(self, apps_script_url: str):
        self.engine = InvoiceAndSalesEngine(apps_script_url=apps_script_url)

    def handle_purchase_invoice_message(
        self,
        invoice_number: str,
        invoice_date: str,
        supplier: str,
        items: List[Dict[str, Any]],
        invoice_image_url: str = "",
    ) -> str:
        """
        يُستخدم في مسار الإدارة/البوت عند وصول فاتورة شراء جديدة لترحيلها وتلخيص النتيجة.
        """
        result = self.engine.prepare_and_submit_invoice(
            invoice_number=invoice_number,
            invoice_date=invoice_date,
            supplier=supplier,
            raw_items=items,
            image_url=invoice_image_url,
        )

        lines = [
            f"✅ تم ترحيل الفاتورة رقم: *{result.get('invoice_number')}* (عدد البنود: {result.get('rows_added')})",
        ]

        review_alerts = []
        for it in result.get("items", []):
            code = it.get("item_code", "")
            name = it.get("approved_name", "")
            qty = it.get("quantity", 0)
            unit_cost = it.get("unit_cost", 0)
            note = it.get("review_note", "")

            lines.append(f"• `{code}` | {name} | كمية: {qty} | تكلفة الوحدة: {unit_cost}")
            if note:
                review_alerts.append(f"⚠️ *{name}* (`{code}`): {note}")

        if review_alerts:
            lines.append("\n📌 *بنود تحتاج مراجعة في عمود التنبيه (K):*")
            lines.extend(review_alerts)

        return "\n".join(lines)

    def handle_customer_query(self, query_text: str) -> Dict[str, Any]:
        """
        يُستخدم في مسار المبيعات للعميل؛ يُرجع نصاً آمناً ورابط صورة المنتج فقط عند توفره.
        """
        item = self.engine.lookup_item_for_customer(query_text)
        if not item:
            return {
                "found": False,
                "message": "لم أتمكن من العثور على صنف مطابق لطلبك حالياً. يمكنك إرسال كود الصنف أو اسمه بدقة.",
                "image_url": "",
            }

        code = item.get("item_code", "")
        name = item.get("name", "")
        section = item.get("section", "")
        retail_shape = item.get("retail_shape", "")
        retail_price = item.get("retail_price", "")
        availability = item.get("availability", "")
        image_url = item.get("product_image_url", "")

        msg_parts = [f"🛍️ *{name}* (`{code}`)"]
        if section:
            msg_parts.append(f"• القسم: {section}")
        if retail_shape:
            msg_parts.append(f"• الشكل المتداول: {retail_shape}")
        if retail_price != "":
            msg_parts.append(f"• السعر: {retail_price}")
        if availability:
            msg_parts.append(f"• التوفر: {availability}")

        return {
            "found": True,
            "message": "\n".join(msg_parts),
            "image_url": image_url,
        }
