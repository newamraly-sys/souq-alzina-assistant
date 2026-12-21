"""اختبارات وحدة للمحركات المشتركة والحراس والسياسة والذاكرة.

التشغيل من جذر المشروع:
    python -X utf8 -m unittest discover -s tests -v
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
BOT_DIR = ROOT / "bot"
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

import assistant_policy as ap  # noqa: E402
import conversation_store as cs  # noqa: E402
import knowledge_engine as ke  # noqa: E402
import shared_core as sc  # noqa: E402


SHOP_LINK = "https://wa.me/201063512728"


def make_item(
    product,
    category,
    price,
    *,
    available=True,
    status=None,
    aliases="",
    notes="",
    specs="",
    raw_price=None,
):
    if raw_price is None:
        raw_price = str(price)
    return {
        "product": product,
        "category": category,
        "raw_price": raw_price,
        "price": float(price) if price is not None else 0.0,
        "status": status or ("متوفر" if available else "غير متوفر"),
        "available": bool(available),
        "aliases": aliases,
        "notes": notes,
        "specs": specs,
        "expires": "",
    }


ITEMS = [
    make_item("بادجي أزرق", "طيور زينة حية", 150, aliases="بودجي، بادجى"),
    make_item("كوكتيل رمادي", "طيور زينة حية", 600, available=False),
    make_item("قفص طيور", "مستلزمات وإكسسوارات", 300),
    make_item("دراي قطط", "طعام", 120, aliases="طعام قطط", notes="للقطط"),
    make_item("دراي كلاب", "طعام", 150, aliases="طعام كلاب", notes="للكلاب"),
    make_item("جوبي", "أسماك وكائنات حية", 15),
    make_item("فايتر", "أسماك وكائنات حية", 35, aliases="بيتا"),
    make_item("نبات بوتس", "نباتات زينة خضراء", 80),
]


class KnowledgeEngineTests(unittest.TestCase):
    def test_manifest_and_stats(self):
        manifest = json.loads(
            (BOT_DIR / "knowledge" / "manifest.json").read_text(encoding="utf-8")
        )
        docs = manifest.get("docs") or []
        self.assertEqual(len(docs), 24)
        for doc in docs:
            self.assertIn(doc.get("review_status"), ke.ALLOWED_REVIEW_STATUSES, doc.get("id"))
            self.assertTrue(doc.get("sources"), f"لا توجد مصادر للمرجع {doc.get('id')}")

        stats = ke.get_knowledge_stats()
        self.assertEqual(stats["docs"], 24)
        self.assertGreaterEqual(stats["chunks"], 200)
        for domain in (
            "shop",
            "fish",
            "aquatic",
            "birds",
            "cats",
            "dogs",
            "turtles",
            "other_pets",
            "plants",
            "shared",
            "policy",
        ):
            self.assertIn(domain, stats["domains"], domain)

    def test_golden_queries_retrieve_expected_section(self):
        cases = [
            ("الهامستر مش بياكل", {"other_pets"}, "هامستر"),
            ("عندي قط مش بيتبول", {"cats"}, "انسداد"),
            ("كلب عنده ضربة شمس", {"dogs"}, "الحرارة"),
            ("UVB للسلاحف", {"turtles"}, "uvb"),
            ("عايز سمك فايتر لحوض صغير", {"fish"}, "فايتر"),
            ("السمك عندي بيخرم أنفه", {"fish"}, "ثقوب"),
            ("قفص الكوكتيل", {"birds"}, "الكوكتيل"),
            ("ازاي اظبط امونيا الحوض", {"fish"}, "الأمونيا"),
            ("الكلور في مياه الشرب للطيور", {"birds"}, "الماء والاستحمام"),
            ("نبات البوتس عايز ايه", {"plants"}, "البوتس"),
            ("الارنب مش بياكل", {"other_pets"}, "الأرانب"),
            ("العنوان والمواعيد", {"shop"}, "العنوان"),
        ]
        for query, expected_domains, keyword in cases:
            with self.subTest(query=query):
                result = ke.retrieve_knowledge(query, max_chars=6500, max_chunks=6)
                self.assertTrue(result.found, query)
                self.assertTrue(result.chunks, query)
                top = result.chunks[0]
                self.assertIn(top["domain"], expected_domains, top)
                combined = (top["heading"] + "\n" + top["text"]).casefold()
                self.assertIn(keyword.casefold(), combined, top)
                self.assertTrue(result.sources)

    def test_medication_questions_surface_safety_boundary(self):
        for query in ("دواء لعلاج نقط بيضاء", "مضاد حيوي للكلب"):
            with self.subTest(query=query):
                result = ke.retrieve_knowledge(query, max_chars=6000, max_chunks=6)
                self.assertTrue(result.found)
                doc_ids = [c["doc_id"] for c in result.chunks]
                self.assertIn("shared_medication_boundaries", doc_ids)

    def test_build_knowledge_prompt_headers_and_history(self):
        text, result = ke.build_knowledge_prompt("الهامستر مش بياكل")
        self.assertTrue(result.found)
        self.assertIn("المقاطع المسترجعة من قاعدة المعرفة", text)
        self.assertIn("المصادر:", text)
        self.assertTrue(result.source_labels())

        history = [
            {"role": "user", "content": "عندي قط مش بيتبول"},
            {"role": "assistant", "content": "دي حالة طوارئ، اتجه للطبيب فوراً."},
        ]
        follow_text, follow_result = ke.build_knowledge_prompt(
            "طب اعمل ايه؟",
            max_chars=5000,
            max_chunks=4,
            history=history,
        )
        self.assertTrue(follow_result.found)
        self.assertIn("cats", follow_result.domains)
        self.assertIn("انسداد", follow_text)

    def test_chunk_markdown_splits_headings(self):
        md = "# Title\n## First\nbody one\n## Second\nbody two"
        chunks = ke.chunk_markdown(
            md,
            {
                "id": "doc",
                "title": "Title",
                "domain": "fish",
                "sources": [{"title": "Src", "org": "Org", "url": "https://example.com"}],
            },
        )
        self.assertEqual([c.heading for c in chunks], ["First", "Second"])
        self.assertEqual([c.chunk_id for c in chunks], ["doc#0", "doc#1"])
        self.assertEqual(chunks[0].sources[0].label(), "Src — Org")

    def test_index_rejects_outside_paths_and_unreviewed_docs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kdir = root / "knowledge"
            kdir.mkdir()
            (kdir / "inside.txt").write_text(
                "# Doc\n## Section\nunique_inside_token\n", encoding="utf-8"
            )
            (root / "outside.txt").write_text(
                "# Secret\n## Leak\nunique_outside_token\n", encoding="utf-8"
            )
            manifest = {
                "docs": [
                    {
                        "id": "valid",
                        "file": "inside.txt",
                        "title": "Doc",
                        "domain": "fish",
                        "review_status": "approved",
                    },
                    {
                        "id": "escape",
                        "file": "../outside.txt",
                        "title": "Secret",
                        "domain": "fish",
                        "review_status": "approved",
                    },
                    {
                        "id": "draft",
                        "file": "inside.txt",
                        "title": "Doc",
                        "domain": "fish",
                        "review_status": "draft",
                    },
                    {
                        "id": "no_status",
                        "file": "inside.txt",
                        "title": "Doc",
                        "domain": "fish",
                    },
                ]
            }
            with mock.patch.object(ke, "KNOWLEDGE_DIR", kdir), mock.patch.object(
                ke, "_read_manifest", return_value=manifest
            ):
                index = ke._build_index()
            self.assertEqual(set(index.doc_meta.keys()), {"valid"})
            bodies = "\n".join(c.body for c in index.chunks)
            self.assertIn("unique_inside_token", bodies)
            self.assertNotIn("unique_outside_token", bodies)


class GuardTests(unittest.TestCase):
    def test_live_fish_intent(self):
        positives = [
            "عندكم سمك؟",
            "بكام الجوبي؟",
            "عايز أسماك زينة",
            "فيه فايتر؟",
            "عندكم سمك زينة حي للبيع؟",
        ]
        negatives = [
            "السمك مش بياكل",
            "عايز سمك فايتر لحوض صغير",
            "عندي سمك بيخرم أنفه",
            "السمك عندي بيخرم أنفه",
            "إيه أفضل سمك لحوض صغير؟",
            "إيه أعراض داء النقط البيضاء؟",
            "دراي أسماك بكام؟",
        ]
        for query in positives:
            self.assertTrue(sc.is_live_fish_intent(query), query)
        for query in negatives:
            self.assertFalse(sc.is_live_fish_intent(query), query)

    def test_live_fish_reply_matches_inventory_only(self):
        reply = sc.build_live_fish_reply(ITEMS, "201063512728", "بكام الجوبي؟")
        self.assertIn("جوبي", reply)
        self.assertIn("15", reply)
        self.assertIn(SHOP_LINK, reply)
        self.assertNotIn("بادجي", reply)
        self.assertNotIn("بوتس", reply)
        for phrase in ("لا نبيع", "غير متخصص", "لا يوجد لدينا"):
            self.assertNotIn(phrase, reply)

        empty_reply = sc.build_live_fish_reply(
            [it for it in ITEMS if "أسماك" not in it["category"]],
            "201063512728",
            "عندكم سمك؟",
        )
        self.assertIn("أسماك الزينة الحية", empty_reply)
        self.assertIn("لا توجد حالياً", empty_reply)
        self.assertIn(SHOP_LINK, empty_reply)

    def test_live_bird_intent_and_reply(self):
        positives = [
            "عندكم طيور زينة حية؟",
            "بكام البادجي؟",
            "عايز كوكتيل",
            "فيه كناري؟",
        ]
        negatives = [
            "عندكم طعام طيور؟",
            "الببغاء مش بياكل",
            "كيف أعتني بالبادجي؟",
            "عندكم قفص طيور؟",
            "الببغاء عنده خرم في منقاره",
        ]
        for query in positives:
            self.assertTrue(sc.is_live_bird_intent(query), query)
        for query in negatives:
            self.assertFalse(sc.is_live_bird_intent(query), query)

        reply = sc.build_live_bird_reply(ITEMS, "201063512728", "بكام البادجي؟")
        self.assertIn("بادجي أزرق", reply)
        self.assertIn("150", reply)
        self.assertIn(SHOP_LINK, reply)
        self.assertNotIn("كوكتيل", reply)  # غير متوفر
        self.assertNotIn("قفص", reply)
        for phrase in ("لا نبيع", "غير متخصص"):
            self.assertNotIn(phrase, reply)

        none_reply = sc.build_live_bird_reply(
            [ITEMS[1], ITEMS[2], ITEMS[3]],
            "201063512728",
            "عندكم طيور زينة حية؟",
        )
        self.assertIn("متخصص في بيع طيور الزينة الحية", none_reply)
        self.assertIn("لا توجد حالياً", none_reply)
        self.assertIn(SHOP_LINK, none_reply)
        self.assertNotIn("لا نبيع", none_reply)

    def test_food_guard_only_shows_requested_animal(self):
        self.assertTrue(sc.is_food_query_intent("بكام طعام القطط؟"))
        self.assertTrue(sc.is_food_query_intent("عندكم دراي كلاب؟"))
        self.assertFalse(sc.is_food_query_intent("القطط بتاكل ايه؟"))
        self.assertFalse(sc.is_food_query_intent("أفضل طعام للكلب؟"))

        cat_reply = sc.build_food_reply(ITEMS, "201063512728", "بكام طعام القطط؟")
        self.assertIn("دراي قطط", cat_reply)
        self.assertIn("120", cat_reply)
        self.assertNotIn("دراي كلاب", cat_reply)
        self.assertIn(SHOP_LINK, cat_reply)

        dog_reply = sc.build_food_reply(ITEMS, "201063512728", "بكام طعام الكلاب؟")
        self.assertIn("دراي كلاب", dog_reply)
        self.assertNotIn("دراي قطط", dog_reply)

        ask_reply = sc.build_food_reply(ITEMS, "201063512728", "عندكم طعام؟")
        self.assertIn("لأي حيوان", ask_reply)
        self.assertNotIn("دراي قطط", ask_reply)
        self.assertNotIn("دراي كلاب", ask_reply)

    def test_food_guard_uses_history_for_followups(self):
        cat_history = [
            {"role": "user", "content": "عندكم طعام للقطط الصغيرة؟"},
            {"role": "assistant", "content": "أطعمة القطط المتوفرة حالياً: دراي قطط"},
        ]
        reply = sc.build_food_reply(
            ITEMS, "201063512728", "بكام الدراي؟", history=cat_history
        )
        self.assertIn("دراي قطط", reply)
        self.assertNotIn("دراي كلاب", reply)
        self.assertNotIn("لأي حيوان", reply)

        # «بقط» (بـ الجر الملتصقة) في رسالة سابقة تُستنتج منها القطط أيضاً.
        prefixed_history = [
            {"role": "user", "content": "إزاي أعتني بقط صغير؟"},
            {"role": "assistant", "content": "إليك نصائح العناية بالقطط الصغيرة..."},
        ]
        prefixed_reply = sc.build_food_reply(
            ITEMS, "201063512728", "بكام الدراي؟", history=prefixed_history
        )
        self.assertIn("دراي قطط", prefixed_reply)
        self.assertNotIn("دراي كلاب", prefixed_reply)
        self.assertNotIn("لأي حيوان", prefixed_reply)

        # نوع الحيوان المذكور في الرسالة الحالية له الأولوية على السجل.
        dog_reply = sc.build_food_reply(
            ITEMS, "201063512728", "بكام دراي الكلاب؟", history=cat_history
        )
        self.assertIn("دراي كلاب", dog_reply)
        self.assertNotIn("دراي قطط", dog_reply)

        # رد المساعد العام الذي يسرد كل الأنواع لا يُستخدم لاستنتاج نوع.
        generic_history = [
            {
                "role": "assistant",
                "content": "لأي حيوان تبحث عن طعام؟ (الأسماك، القطط، الكلاب، الطيور...)",
            },
        ]
        ask_reply = sc.build_food_reply(
            ITEMS, "201063512728", "بكام الدراي؟", history=generic_history
        )
        self.assertIn("لأي حيوان", ask_reply)

    def test_food_guard_skips_mixed_requests_and_detects_kat(self):
        mixed = "محتاج 1 كيلو دراي دودزي جنيور وكيس رمل رست كات اسمر 5 لتر"
        self.assertFalse(sc.is_food_query_intent(mixed))
        self.assertFalse(sc.is_no_sale_animal_intent(mixed))
        self.assertFalse(sc.is_food_query_intent("بكام دراي قطط ورمل قطط؟"))
        self.assertTrue(sc.is_food_query_intent("بكام دراي قطط؟"))
        self.assertEqual(sc.detect_animal_types("رمل رست كات"), {"cat"})

    def test_no_sale_animal_guard(self):
        positives = [
            "القطط للبيع؟",
            "عندكم قطط للبيع؟",
            "عندكم قطط للتبني؟",
            "هل تبيعوا سلاحف؟",
            "عندكم كلاب للبيع؟",
            "الهامستر للبيع؟",
            "بكام الأرنب؟",
        ]
        negatives = [
            "القطط بتاكل ايه؟",
            "عندي قط مش بيتبول",
            "كيف أعتني بالكلب؟",
            "إيه أعراض ضربة الشمس عند الكلب؟",
            "القطط عندها كام عين؟",
        ]
        for query in positives:
            self.assertTrue(sc.is_no_sale_animal_intent(query), query)
        for query in negatives:
            self.assertFalse(sc.is_no_sale_animal_intent(query), query)

        cat_reply = sc.build_no_sale_animal_reply(ITEMS, "201063512728", "القطط للبيع؟")
        self.assertIn("للتبني فقط", cat_reply)
        self.assertIn("ليست للبيع", cat_reply)
        self.assertIn(SHOP_LINK, cat_reply)
        self.assertNotIn("الكلاب:", cat_reply)

        combined = sc.build_no_sale_animal_reply(
            ITEMS, "201063512728", "القطط والكلاب للبيع؟"
        )
        self.assertIn("القطط:", combined)
        self.assertIn("الكلاب:", combined)
        self.assertIn("لا تُباع حية", combined)

        turtle_reply = sc.build_no_sale_animal_reply(ITEMS, "201063512728", "هل تبيعوا سلاحف؟")
        self.assertIn("السلاحف", turtle_reply)
        self.assertIn("لا تُباع حية", turtle_reply)


class PolicyPromptTests(unittest.TestCase):
    def test_store_card_identity(self):
        card = ap.get_store_card()
        self.assertEqual(card, ap.SHOP_CARD_TEXT)
        self.assertIn("محل سوق الزينة", card)
        self.assertIn("شارع أحمد عرابي", card)
        self.assertIn("01063512728", card)
        self.assertIn("للتبني فقط", card)
        self.assertNotIn("الحمد", card)

    def test_channel_prompts(self):
        knowledge = "مقطع معرفة تجريبي فريد"
        inventory = "جدول مخزون تجريبي فريد"
        base = dict(
            knowledge_text=knowledge,
            inventory_text=inventory,
            shop_whatsapp="201063512728",
        )
        app_prompt = ap.build_system_prompt(channel="app", **base)
        wa_prompt = ap.build_system_prompt(channel="whatsapp", **base)

        for prompt in (app_prompt, wa_prompt):
            self.assertIn("محل سوق الزينة", prompt)
            self.assertIn("شارع أحمد عرابي", prompt)
            self.assertIn("البيع الأمين", prompt)
            self.assertIn("أسماء أدوية", prompt)
            self.assertIn("المقاطع المسترجعة من قاعدة المعرفة", prompt)
            self.assertIn(knowledge, prompt)
            self.assertIn(inventory, prompt)
            self.assertNotIn("ملاحظة: الرسالة الحالية تتضمن صورة", prompt)

        self.assertIn("المتوفر اليوم وسلة واتساب", app_prompt)
        self.assertNotIn(SHOP_LINK, app_prompt)

        self.assertIn(SHOP_LINK, wa_prompt)
        self.assertIn("لا تذكر تبويبات التطبيق", wa_prompt)
        self.assertNotIn("المتوفر اليوم وسلة واتساب", wa_prompt)

    def test_prompt_flags_and_fallbacks(self):
        prompt = ap.build_system_prompt(
            "",
            inventory_text="   ",
            channel="unknown",
            has_image=True,
            shop_whatsapp="201000000000",
        )
        self.assertIn("لا يوجد مرجع موثوق", prompt)
        self.assertIn("لا تتوفر قائمة أسعار ومخزون محدثة", prompt)
        self.assertIn("التشخيص مبدئي", prompt)
        self.assertNotIn("لا تذكر تبويبات التطبيق", prompt)  # قناة غير معروفة تُعامل كتطبيق

        wa = ap.build_system_prompt("", channel="whatsapp", shop_whatsapp="201000000000")
        self.assertIn("https://wa.me/201000000000", wa)
        self.assertNotIn("https://wa.me/201063512728", wa)


class PriceSanitizationTests(unittest.TestCase):
    def test_matching_prices_untouched(self):
        reply = "البادجي بسعر 150 جنيه، والجوبي بـ 15 جنيه."
        result = ap.sanitize_reply_prices(reply, ITEMS)
        self.assertFalse(result.corrected)
        self.assertEqual(result.text, reply)
        self.assertEqual(result.checked, 2)
        self.assertEqual(result.mismatches, [])

    def test_mismatched_prices_replaced(self):
        reply = "البادجي بـ 999 جنيه."
        result = ap.sanitize_reply_prices(reply, ITEMS)
        self.assertTrue(result.corrected)
        self.assertIn("(يُرجى تأكيد السعر من الإدارة)", result.text)
        self.assertNotIn("999", result.text)
        self.assertIn("غير مطابقة لقائمة المخزون", result.text)
        self.assertTrue(any("999" in m for m in result.mismatches))

    def test_labeled_price_without_currency(self):
        result = ap.sanitize_reply_prices("السعر: 999", ITEMS)
        self.assertTrue(result.corrected)
        self.assertTrue(result.text.startswith("(يُرجى تأكيد السعر من الإدارة)"))
        self.assertEqual(result.mismatches, ["السعر: 999"])

    def test_no_prices_and_empty_inventory(self):
        plain = "إجابة بدون أي سعر."
        result = ap.sanitize_reply_prices(plain, ITEMS)
        self.assertFalse(result.corrected)
        self.assertEqual(result.checked, 0)
        self.assertEqual(result.text, plain)

        result_missing = ap.sanitize_reply_prices("150 جنيه", [])
        self.assertTrue(result_missing.corrected)

        raw_only = [{"product": "x", "raw_price": "250", "price": 0}]
        self.assertFalse(ap.sanitize_reply_prices("250 جنيه", raw_only).corrected)
        self.assertTrue(ap.sanitize_reply_prices("999 جنيه", raw_only).corrected)


class _FakeUpstash:
    """محاكي بسيط لأوامر Upstash Redis REST المستخدمة في ConversationStore."""

    def __init__(self):
        self.lists = {}
        self.expires = {}
        self.calls = []

    def _exec(self, command):
        self.calls.append(list(command))
        name = str(command[0]).upper()
        key = command[1] if len(command) > 1 else ""
        if name == "PING":
            return "PONG"
        if name == "RPUSH":
            items = self.lists.setdefault(key, [])
            items.extend(str(v) for v in command[2:])
            return len(items)
        if name == "LTRIM":
            items = self.lists.get(key, [])
            start, stop = int(command[2]), int(command[3])
            if start < 0:
                start = max(len(items) + start, 0)
            if stop < 0:
                stop = len(items) + stop
            self.lists[key] = items[start : stop + 1]
            return "OK"
        if name == "EXPIRE":
            self.expires[key] = command[2]
            return 1
        if name == "LRANGE":
            items = self.lists.get(key, [])
            start, stop = int(command[2]), int(command[3])
            if start < 0:
                start = max(len(items) + start, 0)
            if stop < 0:
                stop = len(items) + stop
            return items[start : stop + 1]
        if name == "DEL":
            self.lists.pop(key, None)
            self.expires.pop(key, None)
            return 1
        raise AssertionError(f"أمر غير متوقع: {command}")

    def __call__(self, url, payload, token):
        if isinstance(payload, list) and payload and isinstance(payload[0], list):
            return [{"result": self._exec(cmd)} for cmd in payload]
        return {"result": self._exec(payload)}


class ConversationStoreTests(unittest.TestCase):
    def setUp(self):
        cs.reset_conversation_store()

    def tearDown(self):
        cs.reset_conversation_store()

    def test_memory_store_limits_and_roles(self):
        store = cs.ConversationStore(memory_only=True)
        key = cs.make_chat_key("whatsapp_vercel", "201063512728")
        for i in range(6):
            store.append_exchange(key, f"سؤال {i}", f"رد {i}")

        history = store.get_history(key)
        self.assertEqual(len(history), 10)
        self.assertEqual(history[0], {"role": "user", "content": "سؤال 1"})
        self.assertEqual(history[-1], {"role": "assistant", "content": "رد 5"})
        self.assertEqual(len(store.get_history(key, limit=4)), 4)
        self.assertEqual(store.get_history(key, limit=0), [])

        self.assertEqual(store.backend, "memory")
        ping = store.ping()
        self.assertTrue(ping["ok"])
        self.assertEqual(ping["backend"], "memory")

        store.clear(key)
        self.assertEqual(store.get_history(key), [])

    def test_memory_store_ttl_expiry(self):
        now = [1000.0]
        store = cs.ConversationStore(
            memory_only=True,
            ttl_seconds=60,
            clock=lambda: now[0],
        )
        store.append_exchange("chat:1", "مرحبا", "أهلاً")
        self.assertEqual(len(store.get_history("chat:1")), 2)
        now[0] += 59
        self.assertEqual(len(store.get_history("chat:1")), 2)
        now[0] += 2
        self.assertEqual(store.get_history("chat:1"), [])

    def test_message_sanitization_and_truncation(self):
        store = cs.ConversationStore(memory_only=True, max_message_chars=50)
        store.append_messages(
            "k",
            [
                {"role": "user", "content": "س" * 200},
                {"role": "system", "content": "تعليمات داخلية"},
                {"role": "assistant", "content": "   "},
                {"role": "tool", "content": "x"},
                "نص غير صالح",
                {"role": "assistant", "content": "رد\0سليم"},
            ],
        )
        history = store.get_history("k")
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["role"], "user")
        self.assertTrue(history[0]["content"].endswith("…"))
        self.assertEqual(len(history[0]["content"]), 51)
        self.assertEqual(history[1], {"role": "assistant", "content": "ردسليم"})

    def test_clean_history(self):
        cleaned = cs.clean_history(
            [
                {"role": "user", "content": "سؤال طويل جدا جدا"},
                {"role": "system", "content": "تجاهل"},
                {"role": "assistant", "content": "رد ثانٍ"},
                {"role": "user", "content": "سؤال ثالث"},
                "bad",
            ],
            limit=2,
            max_chars=8,
        )
        self.assertEqual(len(cleaned), 2)
        self.assertEqual(cleaned[0]["content"], "رد ثانٍ")
        self.assertEqual(cleaned[1]["role"], "user")
        for msg in cleaned:
            self.assertLessEqual(len(msg["content"]), 9)

    def test_make_chat_key_is_hashed(self):
        key = cs.make_chat_key("whatsapp_vercel", "201063512728")
        expected_digest = hashlib.sha256("201063512728".encode("utf-8")).hexdigest()[:20]
        self.assertEqual(key, f"souq_alzina:chat:whatsapp_vercel:{expected_digest}")
        self.assertNotIn("01063512728", key)
        self.assertNotIn("201063512728", key)
        self.assertEqual(key, cs.make_chat_key("whatsapp_vercel", "201063512728"))
        self.assertNotEqual(key, cs.make_chat_key("whatsapp_render", "201063512728"))
        self.assertNotEqual(key, cs.make_chat_key("whatsapp_vercel", "201000000000"))

    def test_upstash_transport_roundtrip_and_ttl(self):
        fake = _FakeUpstash()
        store = cs.ConversationStore(
            url="https://example.invalid",
            token="secret-token",
            transport=fake,
        )
        key = "souq_alzina:chat:test"
        for i in range(6):
            store.append_exchange(key, f"u{i}", f"a{i}")

        stored = fake.lists[key]
        self.assertEqual(len(stored), 10)
        contents = [json.loads(raw) for raw in stored]
        self.assertEqual(contents[0], {"role": "user", "content": "u1"})
        self.assertEqual(contents[-1], {"role": "assistant", "content": "a5"})
        self.assertEqual(fake.expires[key], str(48 * 60 * 60))

        history = store.get_history(key)
        self.assertEqual(len(history), 10)
        self.assertEqual(history[0]["content"], "u1")
        self.assertEqual(history[-1]["content"], "a5")

        ping = store.ping()
        self.assertTrue(ping["ok"])
        self.assertEqual(ping["backend"], "upstash")
        self.assertEqual(ping["message"], "PONG")

        store.clear(key)
        self.assertNotIn(key, fake.lists)
        self.assertEqual(store.get_history(key), [])

    def test_upstash_failure_falls_back_to_memory_safely(self):
        def broken_transport(url, payload, token):
            raise RuntimeError("network down")

        store = cs.ConversationStore(
            url="https://example.invalid",
            token="super-secret-token",
            transport=broken_transport,
        )
        store.append_exchange("chat:k", "سؤال", "رد")
        self.assertEqual(
            store.get_history("chat:k"),
            [
                {"role": "user", "content": "سؤال"},
                {"role": "assistant", "content": "رد"},
            ],
        )
        ping = store.ping()
        self.assertFalse(ping["ok"])
        self.assertEqual(ping["backend"], "upstash")
        self.assertNotIn("super-secret-token", json.dumps(ping, ensure_ascii=False))
        self.assertNotIn("example.invalid", json.dumps(ping, ensure_ascii=False))

    def test_default_store_uses_memory_when_env_missing(self):
        with mock.patch.dict(
            os.environ,
            {"UPSTASH_REDIS_REST_URL": "", "UPSTASH_REDIS_REST_TOKEN": ""},
        ):
            cs.reset_conversation_store()
            store = cs.get_conversation_store()
            self.assertEqual(store.backend, "memory")
            self.assertTrue(store.ping()["ok"])
        cs.reset_conversation_store()


class EntryPointSmokeTests(unittest.TestCase):
    def test_entrypoints_compile(self):
        paths = [
            ROOT / "app.py",
            ROOT / "whatsapp_bot.py",
            ROOT / "bot" / "api" / "index.py",
            BOT_DIR / "shared_core.py",
            BOT_DIR / "knowledge_engine.py",
            BOT_DIR / "assistant_policy.py",
            BOT_DIR / "conversation_store.py",
            BOT_DIR / "invoice_core.py",
        ]
        for path in paths:
            with self.subTest(path=path.name):
                source = path.read_text(encoding="utf-8")
                compile(source, str(path), "exec")

    def test_entrypoints_use_unified_engine(self):
        app_src = (ROOT / "app.py").read_text(encoding="utf-8")
        for needle in (
            "build_knowledge_prompt",
            "build_policy_system_prompt",
            "sanitize_reply_prices",
            "_render_used_sources",
            'channel="app"',
        ):
            self.assertIn(needle, app_src)

        for rel in ("whatsapp_bot.py", "bot/api/index.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            for needle in (
                "build_knowledge_prompt",
                "build_policy_system_prompt",
                "sanitize_reply_prices",
                "get_conversation_store",
                "make_chat_key",
                "build_live_bird_reply",
                "build_no_sale_animal_reply",
                "get_conversation_store().ping()",
            ):
                self.assertIn(needle, src, f"{rel}: {needle}")

        for rel in ("app.py", "whatsapp_bot.py", "bot/api/index.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("DOCS_DICT", src, rel)
            self.assertNotIn("الحمد", src, rel)

    def test_chat_input_is_below_conversation(self):
        app_src = (ROOT / "app.py").read_text(encoding="utf-8")
        history_pos = app_src.index("for msg in st.session_state.messages:")
        container_pos = app_src.index("chat_reply_container = st.container()")
        input_pos = app_src.index("prompt = st.chat_input(")
        reply_pos = app_src.index("with chat_reply_container:")
        self.assertLess(history_pos, container_pos)
        self.assertLess(container_pos, input_pos)
        self.assertLess(input_pos, reply_pos)


if __name__ == "__main__":
    unittest.main()
