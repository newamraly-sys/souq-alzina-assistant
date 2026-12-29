"""اختبارات وحدة للمحركات المشتركة والحراس والسياسة والذاكرة.

التشغيل من جذر المشروع:
    python -X utf8 -m unittest discover -s tests -v
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
BOT_DIR = ROOT / "bot"
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

import assistant_policy as ap  # noqa: E402
import catalog_scope as cscope  # noqa: E402
import care_companion as cc  # noqa: E402
import conversation_store as cs  # noqa: E402
import invoice_core as ic  # noqa: E402
import knowledge_engine as ke  # noqa: E402
import setup_builder as sb  # noqa: E402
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


def make_scope_items():
    return [
        make_item("دراي قطط", "طعام", 120, aliases="طعام قطط", notes="للقطط"),
        make_item(
            "دراي قطط سلمون", "طعام", 135, notes="للقطط", available=False
        ),
        make_item("دراي كلاب", "طعام", 150, aliases="طعام كلاب", notes="للكلاب"),
        make_item("دراي أسماك", "طعام", 60, notes="للأسماك"),
        make_item("دراي شامبو للقطط", "العناية والنظافة", 90),
        make_item("حوض سمك زجاج 60 سم", "لوازم أسماك الزينة والمعدات", 500),
        make_item(
            "حوض سمك 30 سم",
            "لوازم أسماك الزينة والمعدات",
            250,
            available=False,
        ),
        make_item("ديكور للحوض", "لوازم أسماك الزينة والمعدات", 80),
        make_item("جرش أحواض", "لوازم أسماك الزينة والمعدات", 30),
        make_item("رمل قطط", "رمل قطط", 70),
        make_item("بادجي أزرق", "طيور زينة حية", 150),
    ]


def make_setup_items():
    """مخزون محاكٍ لأصناف قسم الأسماك يشمل أنواعاً جديدة وأصنافاً غامضة."""
    aquarium = "لوازم أسماك الزينة والمعدات"
    live = "أسماك وكائنات حية"
    items = [
        make_item(
            "حوض سمك زجاج 40 سم",
            aquarium,
            450,
            specs="40×25×30 سم",
        ),
        make_item(
            "حوض سمك زجاج 60 سم",
            aquarium,
            900,
            specs="60×30×40 سم",
        ),
        make_item("فلتر داخلي هادئ 300 لتر/ساعة", aquarium, 180),
        make_item("فلتر خارجي كانستر قوي 600 لتر", aquarium, 420),
        make_item("سخان غاطس 50 واط", aquarium, 150),
        make_item("سخان غاطس 75 وات", aquarium, 220),
        make_item("حصوة طبيعي سمسمة لزراعة الحوض", aquarium, 60),
        make_item(
            "مزيل كلور ومعالج مياه أحواض السمك شيلد 125 ملم",
            aquarium,
            70,
        ),
        make_item("طعام أسماك جوبي ألوان", "طعام", 50, notes="للأسماك"),
        make_item("دراي قطط", "طعام", 120, aliases="طعام قطط", notes="للقطط"),
        make_item("جوبي أصفر", live, 25),
        make_item("فايتر أزرق", live, 35, aliases="بيتا"),
        make_item("ديكور سفينة للحوض", aquarium, 90),
        make_item("منتج جديد غامض", aquarium, 40),
        make_item("شامبو قطط", "العناية والنظافة", 80),
    ]
    for idx, item in enumerate(items):
        item["id"] = f"setup_item_{idx}"
    return items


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

    def test_compose_query_long_followups(self):
        history = [
            {"role": "user", "content": "عندي حوض 60 لتر فيه سمك جوبي"},
            {"role": "assistant", "content": "تمام، الجوبي يحتاج مياه مستقرة."},
            {"role": "user", "content": "الفلتر الخارجي صوته عالي شوية"},
            {"role": "assistant", "content": "جرّب تشحيم العمود أو تنظيف الريشة."},
            {"role": "user", "content": "المية عكرة شوية بعد الأكل"},
            {"role": "assistant", "content": "قلل كمية الطعام وراقب الأمونيا."},
        ]
        followup = (
            "طب لو حوض السمك بقت فيه أمونيا عالية بعد ما غيرت الفلتر "
            "أعمل إيه بالتفصيل؟"
        )
        composed = ke._compose_query(followup, history)
        self.assertIn(followup, composed)
        self.assertIn("المية عكرة شوية بعد الأكل", composed)
        self.assertIn("الفلتر الخارجي صوته عالي شوية", composed)
        self.assertIn("عندي حوض 60 لتر فيه سمك جوبي", composed)

        # سؤال جديد طويل ومكتمل بذاته يذكر مجالاً صريحاً لا يُخلط بالسياق القديم.
        fresh = "الكلب عنده ضربة شمس، إيه الإسعاف الأولي الصحيح؟"
        self.assertEqual(ke._compose_query(fresh, history), fresh)
        self.assertEqual(ke._compose_query(followup, None), followup)

        text, result = ke.build_knowledge_prompt(
            followup,
            max_chars=5000,
            max_chunks=4,
            history=history,
        )
        self.assertTrue(result.found)
        self.assertIn("fish", result.domains)
        self.assertIn("الأمونيا", text)

    def test_conversation_retrieval_after_many_turns(self):
        turns = [
            ("عندي قط مش بيتبول", "دي حالة طوارئ، اتجه للطبيب فوراً."),
            ("القط عنده انسداد في مجرى البول؟", "نعم قد يكون انسداداً خطيراً."),
            ("هل الانسداد خطر على القط؟", "نعم قد يهدد الحياة دون علاج عاجل."),
            ("ايه أعراض الانسداد التانية عند القط؟", "قلة التبول والألم."),
            ("هل ممكن القط يتعافى من الانسداد؟", "مع العلاج العاجل نعم."),
            ("ايه اللي أعمله في البيت لحد ما أروح للطبيب؟", "لا تضغط على البطن."),
            ("هل القط بعد الانسداد يحتاج حمية خاصة؟", "نعم غالباً طعاماً خاصاً."),
            ("ايه نوع الأكل المناسب للقط بعد الانسداد؟", "اسأل الطبيب عن طعام طبي."),
        ]
        history = []
        for user_text, assistant_text in turns:
            history.append({"role": "user", "content": user_text})
            history.append({"role": "assistant", "content": assistant_text})

        text, result = ke.build_knowledge_prompt(
            "طب اعمل ايه؟",
            max_chars=5000,
            max_chunks=4,
            history=history,
        )
        self.assertTrue(result.found)
        self.assertIn("cats", result.domains)
        self.assertIn("انسداد", text)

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

    def test_food_guard_distinguishes_dry_shampoo_and_existence_wording(self):
        items = make_scope_items()
        for query in ("هل يوجد دراي للقطط؟", "يوجد دراي قطط؟"):
            self.assertTrue(sc.is_food_query_intent(query), query)
        for query in (
            "بكام دراي الشامبو للقطط؟",
            "عندكم دراي شامبو؟",
            "هل يوجد شامبو جاف للقطط؟",
        ):
            self.assertFalse(sc.is_food_query_intent(query), query)

        self.assertTrue(sc.is_food_item(items[0]))
        self.assertFalse(sc.is_food_item(items[4]))  # دراي شامبو = عناية
        self.assertFalse(sc.is_no_sale_animal_intent("بكام دراي الشامبو للقطط؟"))

        # أصناف العناية والأواني التي تشترك في كلمة «دراي/طعام» ليست طعاماً.
        bowls = make_item(
            "أطباق طعام بلاستيك قطط وكلاب", "مستلزمات وإكسسوارات", 25,
            notes="للقطط والكلاب",
        )
        shampoo = make_item(
            "دراي شامبو قطط وكلاب أومني جارد", "نظافة وعناية", 50,
            notes="للقطط والكلاب",
        )
        dry_food = make_item(
            "دراي فود قطط دودزى بريميوم 15 كجم بالكيلو", "طعام", 65,
            notes="للقطط",
        )
        self.assertFalse(sc.is_food_item(bowls))
        self.assertFalse(sc.is_food_item(shampoo))
        self.assertTrue(sc.is_food_item(dry_food))
        cat_food_items = [bowls, shampoo, dry_food]
        reply = sc.build_food_reply(cat_food_items, "201063512728", "دراي قطط")
        self.assertIn("دراي فود قطط دودزى بريميوم", reply)
        self.assertNotIn("أطباق طعام", reply)
        self.assertNotIn("دراي شامبو", reply)

        reply = sc.build_food_reply(
            items, "201063512728", "هل يوجد دراي للقطط؟"
        )
        self.assertIn("دراي قطط", reply)
        self.assertNotIn("دراي كلاب", reply)
        self.assertNotIn("دراي شامبو", reply)
        self.assertNotIn("بادجي", reply)

        ask_reply = sc.build_food_reply(items, "201063512728", "هل يوجد دراي؟")
        self.assertIn("لأي حيوان", ask_reply)
        self.assertNotIn("دراي قطط", ask_reply)

    def test_scoped_catalog_guard_replies_for_tanks_decor_and_gravel(self):
        items = make_scope_items()
        tanks = sc.build_scoped_catalog_reply(
            items, "201063512728", "أحواض للسمك"
        )
        self.assertIn("حوض سمك زجاج 60 سم", tanks)
        self.assertIn("500", tanks)
        self.assertIn("حوض سمك 30 سم", tanks)
        self.assertIn("غير متوفر", tanks)
        self.assertNotIn("ديكور", tanks)
        self.assertNotIn("جرش", tanks)

        decor = sc.build_scoped_catalog_reply(
            items, "201063512728", "ديكور للحوض"
        )
        self.assertIn("ديكور للحوض", decor)
        self.assertNotIn("حوض سمك", decor)
        self.assertNotIn("جرش", decor)

        gravel = sc.build_scoped_catalog_reply(
            items, "201063512728", "جرش أحواض"
        )
        self.assertIn("جرش أحواض", gravel)
        self.assertNotIn("حوض سمك", gravel)
        self.assertNotIn("ديكور", gravel)

        mixed = sc.build_scoped_catalog_reply(
            items, "201063512728", "بكام دراي قطط ورمل قطط؟"
        )
        self.assertIn("دراي قطط", mixed)
        self.assertIn("رمل قطط", mixed)
        self.assertNotIn("دراي كلاب", mixed)
        self.assertNotIn("دراي شامبو", mixed)

        shampoo = sc.build_scoped_catalog_reply(
            items, "201063512728", "بكام دراي الشامبو للقطط؟"
        )
        self.assertIn("دراي شامبو للقطط", shampoo)
        self.assertNotIn("دراي قطط", shampoo)

        # الأسئلة الاستشارية تبقى للنموذج مع مخزون مقيّد بالنطاق.
        self.assertIsNone(
            sc.build_scoped_catalog_reply(
                items, "201063512728", "إيه أفضل سمك لحوض صغير؟"
            )
        )

    def test_scoped_catalog_reply_includes_product_image_links(self):
        aquarium = "لوازم أسماك الزينة والمعدات"
        items = [make_item("حوض سمك زجاج 60 سم", aquarium, 500)]
        items[0]["product_image_url"] = (
            "https://drive.google.com/file/d/1a2b3c4d5e6f7g8h9i0j/view"
        )
        reply = sc.build_scoped_catalog_reply(
            items, "201063512728", "أحواض للسمك"
        )
        self.assertIn("حوض سمك زجاج 60 سم", reply)
        self.assertIn("صورة المنتج", reply)
        self.assertIn(
            "https://lh3.googleusercontent.com/d/1a2b3c4d5e6f7g8h9i0j", reply
        )

    def test_scoped_catalog_reply_shows_specs_and_notes(self):
        aquarium = "لوازم أسماك الزينة والمعدات"
        item = make_item("حوض سمك زجاج 60 سم", aquarium, 500)
        item["specs"] = "60 سم - زجاج 5 مم"
        item["notes"] = "مناسب للأسماك المجتمعية"
        reply = sc.build_scoped_catalog_reply(
            [item], "201063512728", "أحواض للسمك"
        )
        self.assertIn("مواصفات: 60 سم - زجاج 5 مم", reply)
        self.assertIn("ملاحظات: مناسب للأسماك المجتمعية", reply)

    def test_inventory_prompt_line_includes_specs_in_compact_and_full(self):
        item = make_item("حوض سمك زجاج 60 سم", "لوازم أسماك الزينة والمعدات", 500)
        item["specs"] = "60 سم - زجاج 5 مم"
        item["notes"] = "مناسب للأسماك المجتمعية"
        full = sc._inventory_prompt_line(item)
        compact = sc._inventory_prompt_line(item, compact=True)
        self.assertIn("مواصفات: 60 سم - زجاج 5 مم", full)
        self.assertIn("ملاحظات: مناسب للأسماك المجتمعية", full)
        self.assertIn("مواصفات: 60 سم - زجاج 5 مم", compact)

    def test_scoped_tank_reply_excludes_gravel_conditioner_and_pumps(self):
        aquarium = "لوازم أسماك الزينة والمعدات"
        items = make_scope_items() + [
            make_item(
                "حصوة طبيعي حجم صغير سمسمة لزراعة الحوض",
                aquarium,
                30,
            ),
            make_item("ماتور رفع يامب للحوض 3 واط", aquarium, 120),
            make_item(
                "مزيل كلور ومعالج مياه أحواض السمك شيلد 125 ملم",
                aquarium,
                55,
            ),
        ]
        outside_names = (
            "حصوة طبيعي",
            "ماتور رفع",
            "مزيل كلور",
            "ديكور للحوض",
            "جرش أحواض",
        )
        for name in ("حصوة طبيعي", "ماتور رفع", "مزيل كلور"):
            item = next(it for it in items if it["product"].startswith(name))
            self.assertFalse(cscope.get_item_profile(item).is_tank, name)

        tanks = sc.build_scoped_catalog_reply(
            items, "201063512728", "عندكم احواض سمك؟"
        )
        self.assertIn("حوض سمك زجاج 60 سم", tanks)
        self.assertIn("حوض سمك 30 سم", tanks)
        for name in outside_names:
            self.assertNotIn(name, tanks)

        tanks_text = sc.build_prompt_inventory_text(items, "عندكم احواض سمك؟")
        self.assertIn("نطاق الطلب: أحواض", tanks_text)
        self.assertIn("حوض سمك زجاج 60 سم", tanks_text)
        for name in outside_names:
            self.assertNotIn(name, tanks_text)

        gravel = sc.build_scoped_catalog_reply(
            items, "201063512728", "عندكم حصوة/جرش للحوض؟"
        )
        self.assertIn("حصوة طبيعي", gravel)
        self.assertIn("جرش أحواض", gravel)
        self.assertNotIn("حوض سمك", gravel)
        self.assertNotIn("مزيل كلور", gravel)

        conditioner = sc.build_scoped_catalog_reply(
            items, "201063512728", "عندكم مزيل كلور للأسماك؟"
        )
        self.assertIn("مزيل كلور", conditioner)
        self.assertNotIn("حوض سمك", conditioner)
        self.assertNotIn("حصوة", conditioner)

    def test_scoped_guard_mixed_long_request_history_and_clarification(self):
        items = make_scope_items()
        long_mixed = (
            "محتاج 1 كيلو دراي دودزي جنيور وكيس رمل رست كات اسمر 5 لتر"
        )
        scope = cscope.resolve_catalog_query(long_mixed)
        self.assertTrue(scope.is_mixed)
        self.assertEqual(
            {(f.kind, tuple(sorted(f.animals))) for f in scope.facets},
            {("dry_food", ("cat",)), ("litter", ("cat",))},
        )
        self.assertFalse(sc.is_food_query_intent(long_mixed))
        self.assertFalse(sc.is_no_sale_animal_intent(long_mixed))
        mixed_reply = sc.build_scoped_catalog_reply(
            items, "201063512728", long_mixed
        )
        self.assertIn("دراي قطط", mixed_reply)
        self.assertIn("رمل قطط", mixed_reply)
        self.assertNotIn("دراي كلاب", mixed_reply)
        self.assertNotIn("دراي شامبو", mixed_reply)
        self.assertNotIn("بادجي", mixed_reply)

        # المتابعة من السجل: «بكام الدراي؟» بعد الحديث عن القطط = دراي قطط.
        history = [
            {"role": "user", "content": "عندكم طعام للقطط الصغيرة؟"},
            {"role": "assistant", "content": "متوفر دراي قطط."},
        ]
        follow_scope = cscope.resolve_catalog_query(
            "بكام الدراي؟", history=history
        )
        self.assertEqual(sorted(follow_scope.animals), ["cat"])
        follow_reply = sc.build_scoped_catalog_reply(
            items, "201063512728", "بكام الدراي؟", history=history
        )
        self.assertIn("دراي قطط", follow_reply)
        self.assertNotIn("دراي كلاب", follow_reply)
        self.assertNotIn("دراي شامبو", follow_reply)
        self.assertNotIn("دراي أسماك", follow_reply)
        food_history_reply = sc.build_food_reply(
            items, "201063512728", "بكام الدراي؟", history=history
        )
        self.assertIn("دراي قطط", food_history_reply)
        self.assertNotIn("دراي كلاب", food_history_reply)

        # غياب نوع الحيوان في سؤال الطعام: يسأل العميل ولا يعرض أصنافاً.
        ask_reply = sc.build_scoped_catalog_reply(
            items, "201063512728", "بكام الدراي؟"
        )
        self.assertIn("لأي حيوان", ask_reply)
        self.assertNotIn("دراي قطط", ask_reply)
        self.assertNotIn("دراي كلاب", ask_reply)

        # عند عدم وجود صنف داخل النطاق لا يخترع ولا يعرض أصنافاً من خارجه.
        without_shampoo = [
            it for it in items if it["product"] != "دراي شامبو للقطط"
        ]
        none_reply = sc.build_scoped_catalog_reply(
            without_shampoo, "201063512728", "بكام دراي شامبو للقطط؟"
        )
        self.assertIn("لا توجد أصناف مسجلة مطابقة", none_reply)
        self.assertNotIn("دراي قطط", none_reply)

    def test_scoped_guard_does_not_trigger_live_or_no_sale_guards(self):
        self.assertFalse(sc.is_live_fish_intent("أحواض للسمك"))
        self.assertFalse(sc.is_live_fish_intent("ديكور للحوض"))
        self.assertFalse(sc.is_live_fish_intent("جرش أحواض"))
        self.assertFalse(sc.is_live_bird_intent("أحواض للسمك"))
        for query in (
            "بكام دراي الشامبو للقطط؟",
            "عندكم دراي شامبو؟",
            "عندكم شامبو قطط؟",
            "بكام رمل قطط؟",
        ):
            self.assertFalse(sc.is_no_sale_animal_intent(query), query)
        for query in (
            "إيه أفضل سمك لحوض صغير؟",
            "عندي حوض 60 لتر فيه سمك جوبي، إزاي أظبط درجة الحرارة؟",
            "إيه المتوفر اليوم؟",
        ):
            self.assertIsNone(
                sc.build_scoped_catalog_reply(
                    make_scope_items(), "201063512728", query
                ),
                query,
            )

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

    def test_guards_use_history_and_skip_repeated_welcome(self):
        first_fish = sc.build_live_fish_reply(ITEMS, "201063512728", "بكام الجوبي؟")
        self.assertIn("أهلاً بك", first_fish)

        prior_history = [
            {"role": "user", "content": "عندكم سمك فايتر؟"},
            {"role": "assistant", "content": "نعم متوفر."},
        ]
        follow_fish = sc.build_live_fish_reply(
            ITEMS,
            "201063512728",
            "بكام؟",
            history=prior_history,
        )
        self.assertNotIn("أهلاً بك", follow_fish)
        self.assertIn("فايتر", follow_fish)
        self.assertNotIn("جوبي", follow_fish)

        birds_with_extra = ITEMS + [make_item("كناري أصفر", "طيور زينة حية", 250)]
        follow_bird = sc.build_live_bird_reply(
            birds_with_extra,
            "201063512728",
            "بكام؟",
            history=[
                {"role": "user", "content": "عندكم كناري؟"},
                {"role": "assistant", "content": "نعم."},
            ],
        )
        self.assertNotIn("أهلاً بك", follow_bird)
        self.assertIn("كناري أصفر", follow_bird)
        self.assertNotIn("بادجي أزرق", follow_bird)

        follow_food = sc.build_food_reply(
            ITEMS,
            "201063512728",
            "بكام الدراي؟",
            history=[
                {"role": "user", "content": "عندكم طعام للقطط؟"},
                {"role": "assistant", "content": "نعم."},
            ],
        )
        self.assertNotIn("أهلاً بك", follow_food)
        self.assertIn("دراي قطط", follow_food)

        follow_no_sale = sc.build_no_sale_animal_reply(
            ITEMS,
            "201063512728",
            "القطط للبيع؟",
            history=[
                {"role": "user", "content": "عندكم قطط؟"},
                {"role": "assistant", "content": "للتبني فقط."},
            ],
        )
        self.assertNotIn("أهلاً بك", follow_no_sale)
        self.assertIn("للتبني فقط", follow_no_sale)

    def test_product_features_guard_shows_documented_fields_only(self):
        aquarium = "لوازم أسماك الزينة والمعدات"
        approved = make_item("فلتر داخلي هادئ 300 لتر/ساعة", aquarium, 180)
        approved.update(
            {
                "specs": "300 لتر/ساعة - 5 واط",
                "notes": "هدوء عالي",
                "features": "تدفق قابل للتعديل",
                "benefits": "ينقي المياه ويقلل العوالق",
                "suitable_for": "أحواض حتى 100 لتر",
                "limits": "لا يغني عن تغيير المياه الدوري",
                "info_source": "ملصق العبوة",
                "review_status": "معتمد",
            }
        )
        draft = make_item("سخان غاطس 50 واط", aquarium, 150)
        draft.update(
            {
                "features": "ميزة غير مراجعة يجب ألا تظهر",
                "review_status": "قيد المراجعة",
            }
        )
        items = [approved, draft]

        reply = sc.build_product_features_reply(
            items, "201063512728", "ايه مميزات فلتر داخلي هادئ 300 لتر/ساعة؟"
        )
        self.assertIsNotNone(reply)
        self.assertIn("فلتر داخلي هادئ 300 لتر/ساعة", reply)
        self.assertIn("المواصفات: 300 لتر/ساعة - 5 واط", reply)
        self.assertIn("المميزات: تدفق قابل للتعديل", reply)
        self.assertIn("الفوائد: ينقي المياه ويقلل العوالق", reply)
        self.assertIn("يناسب: أحواض حتى 100 لتر", reply)
        self.assertIn("حدود وتنبيهات: لا يغني عن تغيير المياه الدوري", reply)
        self.assertIn("ملاحظات: هدوء عالي", reply)
        self.assertIn(SHOP_LINK, reply)
        self.assertNotIn("سخان", reply)

        # الصنف غير المعتمد: لا تظهر مميزاته ويُصرّح بغياب التفاصيل الموثقة.
        draft_reply = sc.build_product_features_reply(
            items, "201063512728", "ايه فوائد سخان غاطس 50 واط؟"
        )
        self.assertIsNotNone(draft_reply)
        self.assertNotIn("ميزة غير مراجعة", draft_reply)
        self.assertIn("لا توجد مواصفات أو مميزات موثقة", draft_reply)

        # متابعة من السجل: سؤال عام عن المميزات بعد ذكر المنتج سابقاً.
        history = [
            {"role": "user", "content": "عايز فلتر داخلي هادئ 300 لتر/ساعة"},
            {"role": "assistant", "content": "متوفر بسعر 180 جنيه."},
        ]
        follow_reply = sc.build_product_features_reply(
            items, "201063512728", "ايه مميزاته؟", history=history
        )
        self.assertIsNotNone(follow_reply)
        self.assertIn("تدفق قابل للتعديل", follow_reply)

    def test_product_features_guard_boundaries(self):
        aquarium = "لوازم أسماك الزينة والمعدات"
        items = [
            make_item(
                "فلتر داخلي هادئ 300 لتر/ساعة",
                aquarium,
                180,
                specs="300 لتر/ساعة",
            ),
            make_item("حوض سمك زجاج 60 سم", aquarium, 900),
        ]
        for query in (
            "بكام فلتر داخلي هادئ 300 لتر/ساعة؟",
            "الفلتر الداخلي متوفر؟",
            "عندي عيب في فلتر داخلي هادئ 300 لتر/ساعة",
            "عندك مشكلة في فلتر داخلي هادئ؟",
            "ازاي أعتني بالحوض؟",
            "جهزلي حوض سمك 60 سم",
        ):
            self.assertIsNone(
                sc.build_product_features_reply(
                    items, "201063512728", query
                ),
                query,
            )
        self.assertFalse(sc.is_product_features_intent("ازاي أعتني بالحوض؟"))
        self.assertTrue(
            sc.is_product_features_intent(
                "ايه الفرق بين فلتر داخلي هادئ وحوض سمك زجاج 60 سم؟"
            )
        )
        # لا مطابقة لصنف محدد: لا يختطف السؤال.
        self.assertIsNone(
            sc.build_product_features_reply(
                items, "201063512728", "ايه مميزات جهاز غير موجود؟"
            )
        )

    def test_product_info_columns_parse_and_review_status(self):
        csv_text = (
            "المنتج,القسم,السعر,التوفر,ملاحظات,تاريخ الانتهاء,عدد الطلبات,"
            "رابط الصورة,مواصفات الغلاف,أسماء بديلة,صورة المنتج,"
            "مميزات,فوائد,يناسب,حدود وتنبيهات,مصدر المعلومات,حالة المراجعة,تاريخ المراجعة\n"
            "فلتر داخلي,لوازم أسماك الزينة والمعدات,180,متوفر,,,,,,,,"
            "تدفق قابل للتعديل,تنقية المياه,أحواض حتى 100 لتر,لا يغني عن التغيير,"
            "ملصق العبوة,معتمد,2026-12-01\n"
        )
        parsed = sc.parse_inventory_csv(csv_text)
        self.assertEqual(len(parsed), 1)
        item = parsed[0]
        self.assertEqual(item["features"], "تدفق قابل للتعديل")
        self.assertEqual(item["benefits"], "تنقية المياه")
        self.assertEqual(item["suitable_for"], "أحواض حتى 100 لتر")
        self.assertEqual(item["limits"], "لا يغني عن التغيير")
        self.assertEqual(item["info_source"], "ملصق العبوة")
        self.assertEqual(item["review_status"], "معتمد")
        self.assertTrue(sc.is_product_info_approved(item))
        self.assertTrue(sc.is_product_info_approved(make_item("جوبي", "أسماك", 15)))
        for status in ("قيد المراجعة", "مسودة", "draft", "مرفوض", "غير معتمد"):
            self.assertFalse(
                sc.is_product_info_approved({"review_status": status}), status
            )
        self.assertFalse(
            sc.is_product_info_approved({"review_status": "pending review"})
        )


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
        self.assertNotIn("سياق المحادثة السابقة", wa)

    def test_conversation_context_extracts_facts_and_prompt_section(self):
        history = [
            {"role": "user", "content": "عندي قط صغير عمره 3 شهور"},
            {"role": "assistant", "content": "تمام، إيه اللي حصل؟"},
            {"role": "user", "content": "الحوض 60 لتر"},
            {"role": "assistant", "content": "مقاس مناسب."},
            {"role": "user", "content": "ميزانيتي 500 جنيه"},
            {"role": "assistant", "content": "تمام."},
            {"role": "user", "content": "عنده اسهال ومش بياكل"},
            {"role": "assistant", "content": "اتجه للطبيب."},
        ]
        context = ap.build_conversation_context(history)
        self.assertIn("القطط", context)
        self.assertIn("3 شهور", context)
        self.assertIn("60 لتر", context)
        self.assertIn("500 جنيه", context)
        self.assertIn("إسهال", context)
        self.assertIn("مش بياكل", context)

        prompt = ap.build_system_prompt(
            "مقطع تجريبي",
            inventory_text="مخزون تجريبي",
            channel="whatsapp",
            conversation_context=context,
        )
        self.assertIn("سياق المحادثة السابقة", prompt)
        self.assertIn("3 شهور", prompt)
        self.assertEqual(ap.build_conversation_context([]), "")
        self.assertEqual(ap.build_conversation_context(None), "")

    def test_conversation_context_extracts_experience_water_intent_and_counts(self):
        history = [
            {"role": "user", "content": "أنا مبتدئ وعندي 3 سمكات في حوض مالح"},
            {"role": "assistant", "content": "أهلاً بك."},
            {"role": "user", "content": "عندي قطتين كمان"},
            {"role": "assistant", "content": "تمام."},
            {"role": "user", "content": "عايز أشتري فلتر مناسب"},
            {"role": "assistant", "content": "أي مقاس حوض؟"},
        ]
        context = ap.build_conversation_context(history)
        self.assertIn("مستوى الخبرة المذكور: مبتدئ", context)
        self.assertIn("نوع المياه/الحوض المذكور: مالح/بحري", context)
        self.assertIn("عدد/أنواع الحيوانات المذكورة", context)
        self.assertIn("3 أسماك", context)
        self.assertIn("2 قطط", context)
        self.assertIn("نية العميل المذكورة: يرغب في الشراء", context)

        # استفسار فقط ونوع مياه عذب.
        inquiry = [
            {"role": "user", "content": "مجرد استفسار: عندكم حوض عذب؟"},
        ]
        inquiry_context = ap.build_conversation_context(inquiry)
        self.assertIn("استفسار/معرفة فقط", inquiry_context)
        self.assertIn("نوع المياه/الحوض المذكور: عذب", inquiry_context)
        self.assertNotIn("يرغب في الشراء", inquiry_context)

        # بدون سياق حوض/سمك لا يُستنتج نوع المياه من كلمة منفردة.
        no_context = ap.build_conversation_context(
            [{"role": "user", "content": "الطعام المالح؟"}]
        )
        self.assertNotIn("نوع المياه/الحوض", no_context)

        # السقف الافتراضي ارتفع إلى 1200 حرف.
        long_history = [
            {"role": "user", "content": f"رسالة طويلة رقم {i} " + "تفاصيل " * 30}
            for i in range(20)
        ]
        self.assertLessEqual(len(ap.build_conversation_context(long_history)), 1200)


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


class InventoryPromptTests(unittest.TestCase):
    def test_prompt_inventory_is_compact_and_relevant(self):
        big_items = list(ITEMS) + [
            make_item(
                f"منتج تجريبي {i}",
                "مستلزمات وإكسسوارات",
                10 + i,
                notes="ملاحظات طويلة " * 8,
            )
            for i in range(120)
        ]
        text = sc.build_prompt_inventory_text(
            big_items,
            "بكام الجوبي؟",
            max_chars=sc.INVENTORY_PROMPT_MAX_CHARS,
        )
        self.assertLessEqual(len(text), sc.INVENTORY_PROMPT_MAX_CHARS)
        self.assertIn("جوبي", text)
        self.assertIn("15", text)
        self.assertIn("إجمالي الأصناف المسجلة: 128", text)
        self.assertIn("نسخة مرشّحة", text)

        small = sc.build_prompt_inventory_text(big_items, "جوبي", max_chars=600)
        self.assertLessEqual(len(small), 600)

        empty = sc.build_prompt_inventory_text([], "جوبي")
        self.assertIn("لا توجد قائمة أسعار ومخزون محدثة", empty)

    def test_prompt_inventory_filters_animal_type_and_uses_history(self):
        cat_text = sc.build_prompt_inventory_text(ITEMS, "بكام دراي القطط؟")
        self.assertIn("دراي قطط", cat_text)
        self.assertNotIn("دراي كلاب", cat_text)
        self.assertNotIn("بادجي أزرق", cat_text)

        follow_text = sc.build_prompt_inventory_text(
            ITEMS,
            "بكام الدراي؟",
            history=[
                {"role": "user", "content": "عندكم طعام للقطط الصغيرة؟"},
                {"role": "assistant", "content": "متوفر دراي قطط."},
            ],
        )
        self.assertIn("دراي قطط", follow_text)
        self.assertNotIn("دراي كلاب", follow_text)

        catalog_text = sc.build_prompt_inventory_text(ITEMS, "إيه المتوفر اليوم؟")
        self.assertIn("جوبي", catalog_text)
        self.assertIn("بادجي أزرق", catalog_text)

    def test_prompt_inventory_is_strictly_scoped(self):
        items = make_scope_items()
        dry_text = sc.build_prompt_inventory_text(
            items, "هل يوجد دراي للقطط؟"
        )
        self.assertIn("نطاق الطلب: طعام جاف للقطط", dry_text)
        self.assertIn("دراي قطط", dry_text)
        # الأصناف غير المتوفرة داخل النطاق تبقى ظاهرة بحالتها.
        self.assertIn("دراي قطط سلمون", dry_text)
        self.assertIn("غير متوفر", dry_text)
        # لا ملء للمساحة الفارغة بأصناف من خارج النطاق.
        for outside in (
            "دراي كلاب",
            "دراي أسماك",
            "دراي شامبو",
            "بادجي أزرق",
            "حوض سمك",
            "ديكور للحوض",
            "جرش أحواض",
            "رمل قطط",
        ):
            self.assertNotIn(outside, dry_text)

        tanks_text = sc.build_prompt_inventory_text(items, "أحواض للسمك")
        self.assertIn("نطاق الطلب: أحواض", tanks_text)
        self.assertIn("حوض سمك زجاج 60 سم", tanks_text)
        self.assertIn("حوض سمك 30 سم", tanks_text)
        self.assertNotIn("ديكور للحوض", tanks_text)
        self.assertNotIn("جرش أحواض", tanks_text)
        self.assertNotIn("دراي", tanks_text)

        phrased_tanks = sc.build_prompt_inventory_text(
            items, "إيه المتوفر اليوم من أحواض؟"
        )
        self.assertIn("نطاق الطلب: أحواض", phrased_tanks)
        self.assertIn("حوض سمك زجاج 60 سم", phrased_tanks)
        self.assertNotIn("ديكور للحوض", phrased_tanks)
        self.assertNotIn("جرش أحواض", phrased_tanks)

        decor_text = sc.build_prompt_inventory_text(items, "ديكور للحوض")
        self.assertIn("ديكور للحوض", decor_text)
        self.assertNotIn("حوض سمك", decor_text)
        self.assertNotIn("جرش أحواض", decor_text)

        gravel_text = sc.build_prompt_inventory_text(items, "جرش أحواض")
        self.assertIn("جرش أحواض", gravel_text)
        self.assertNotIn("حوض سمك", gravel_text)
        self.assertNotIn("ديكور للحوض", gravel_text)

        shampoo_text = sc.build_prompt_inventory_text(
            items, "بكام دراي الشامبو للقطط؟"
        )
        self.assertIn("دراي شامبو للقطط", shampoo_text)
        self.assertNotIn("دراي قطط", shampoo_text)
        self.assertNotIn("دراي كلاب", shampoo_text)

        mixed_text = sc.build_prompt_inventory_text(
            items, "بكام دراي قطط ورمل قطط؟"
        )
        self.assertIn("دراي قطط", mixed_text)
        self.assertIn("رمل قطط", mixed_text)
        self.assertNotIn("دراي شامبو", mixed_text)
        self.assertNotIn("دراي كلاب", mixed_text)

        # عند غياب صنف داخل النطاق: لا يُعرض أي صنف من خارجه.
        no_tanks = [it for it in items if "حوض" not in it["product"]]
        empty_scoped = sc.build_prompt_inventory_text(no_tanks, "أحواض للسمك")
        self.assertIn("لا توجد أصناف مطابقة داخل هذا النطاق", empty_scoped)
        for outside in (
            "دراي قطط",
            "رمل قطط",
            "بادجي أزرق",
            "دراي شامبو",
        ):
            self.assertNotIn(outside, empty_scoped)

        # غياب نوع حيوان لسؤال الطعام: تعليمات بالسؤال أولاً دون عرض أصناف.
        clarify_text = sc.build_prompt_inventory_text(items, "هل يوجد دراي؟")
        self.assertIn("نوع الحيوان غير محدد", clarify_text)
        self.assertIn("اسأله أولاً عن نوع الحيوان", clarify_text)
        self.assertNotIn("دراي قطط", clarify_text)
        self.assertNotIn("دراي كلاب", clarify_text)

        # المتابعة من السجل تحترم نوع الحيوان.
        follow_text = sc.build_prompt_inventory_text(
            items,
            "بكام الدراي؟",
            history=[
                {"role": "user", "content": "عندكم طعام للقطط الصغيرة؟"},
                {"role": "assistant", "content": "متوفر دراي قطط."},
            ],
        )
        self.assertIn("نطاق الطلب: طعام جاف للقطط", follow_text)
        self.assertIn("دراي قطط", follow_text)
        self.assertNotIn("دراي كلاب", follow_text)
        self.assertNotIn("دراي شامبو", follow_text)

        # الحد الأقصى للأحرف يظل محترماً في النسخة المقيّدة.
        big_scoped = items + [
            make_item(
                f"حوض سمك إضافي {i}",
                "لوازم أسماك الزينة والمعدات",
                200 + i,
                notes="وصف طويل " * 10,
            )
            for i in range(80)
        ]
        scoped_small = sc.build_prompt_inventory_text(
            big_scoped, "أحواض للسمك", max_chars=600
        )
        self.assertLessEqual(len(scoped_small), 600)

        # الكتالوج العام يظل شاملاً للأسئلة العامة.
        general_text = sc.build_prompt_inventory_text(
            items, "إيه المتوفر اليوم؟"
        )
        self.assertIn("بادجي أزرق", general_text)
        self.assertIn("حوض سمك زجاج 60 سم", general_text)
        self.assertNotIn("قيد إلزامي", general_text)


class ProductImageTests(unittest.TestCase):
    IMAGE_ID = "12345678901234567890123456789012"
    IMAGE_URL = f"https://lh3.googleusercontent.com/d/{IMAGE_ID}"

    def _image_items(self):
        bird = make_item(
            "بادجي أزرق", "طيور زينة حية", 150, aliases="بودجي، بادجى"
        )
        bird["image"] = f"https://drive.google.com/thumbnail?id={self.IMAGE_ID}&sz=1000"
        unavailable = make_item(
            "كوكتيل رمادي", "طيور زينة حية", 600, available=False
        )
        unavailable["image"] = self.IMAGE_URL
        no_image = make_item("جوبي", "أسماك وكائنات حية", 15)
        food = make_item("دراي قطط", "طعام", 120, aliases="اكل قطط")
        food["image"] = f'=IMAGE("{self.IMAGE_URL}")'
        return [bird, unavailable, no_image, food]

    def test_normalize_product_image_url(self):
        self.assertEqual(
            sc.normalize_product_image_url(
                f"https://drive.google.com/thumbnail?id={self.IMAGE_ID}&sz=w1000"
            ),
            self.IMAGE_URL,
        )
        self.assertEqual(
            sc.normalize_product_image_url(
                f"https://drive.google.com/file/d/{self.IMAGE_ID}/view?usp=sharing"
            ),
            self.IMAGE_URL,
        )
        self.assertEqual(
            sc.normalize_product_image_url(f'=IMAGE("{self.IMAGE_URL}", 4)'),
            self.IMAGE_URL,
        )
        self.assertEqual(
            sc.normalize_product_image_url("https://example.com/product.jpg"),
            "https://example.com/product.jpg",
        )
        self.assertEqual(sc.normalize_product_image_url(""), "")
        self.assertEqual(sc.normalize_product_image_url("=IMAGE(A2)"), "")

    def test_parse_inventory_csv_reads_image_and_preview_fallback(self):
        csv_text = (
            "المنتج,القسم,السعر,التوفر,ملاحظات,تاريخ الانتهاء,عدد الطلبات,"
            "رابط الصورة,مواصفات الغلاف,أسماء بديلة,صورة المنتج\n"
            "دراي قطط,طعام,120,متوفر,,,0,"
            f"{self.IMAGE_URL},,اكل قطط,\n"
        )
        parsed = sc.parse_inventory_csv(csv_text)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["image"], self.IMAGE_URL)

        csv_preview_only = (
            "المنتج,القسم,السعر,التوفر,رابط الصورة,صورة المنتج\n"
            f"بادجي أزرق,طيور زينة حية,150,متوفر,,{self.IMAGE_URL}\n"
        )
        parsed = sc.parse_inventory_csv(csv_preview_only)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["image"], self.IMAGE_URL)

    def test_extract_product_image_urls_formats_and_multi_column_csv(self):
        id2 = "2" + self.IMAGE_ID[1:]
        id3 = "3" + self.IMAGE_ID[1:]
        id4 = "4" + self.IMAGE_ID[1:]
        url2 = f"https://lh3.googleusercontent.com/d/{id2}"
        url3 = f"https://lh3.googleusercontent.com/d/{id3}"
        url4 = f"https://lh3.googleusercontent.com/d/{id4}"

        self.assertEqual(
            sc.extract_product_image_urls(
                f'=IMAGE("{url2}", 4)\n'
                f"{self.IMAGE_URL}, {self.IMAGE_URL}؛ "
                f"https://drive.google.com/file/d/{id3}/view?usp=sharing"
            ),
            [url2, self.IMAGE_URL, url3],
        )

        csv_text = (
            "المنتج,القسم,السعر,التوفر,رابط الصورة,رابط الصورة 2,رابط الصورة 3,"
            "صورة المنتج,صورة المنتج 2,صورة المنتج 3\n"
            "بادجي أزرق,طيور زينة حية,150,متوفر,"
            f"{self.IMAGE_URL},"
            f'"=IMAGE(""{url2}"")",'
            f'"{url3}\n{url4}",,,\n'
        )
        parsed = sc.parse_inventory_csv(csv_text)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["image"], self.IMAGE_URL)
        self.assertEqual(
            parsed[0]["images"],
            [self.IMAGE_URL, url2, url3, url4],
        )

        # أعمدة المعاينة احتياطية فقط عند خلو أعمدة الروابط.
        csv_preview_only = (
            "المنتج,القسم,السعر,التوفر,رابط الصورة,صورة المنتج,"
            "صورة المنتج 2,صورة المنتج 3\n"
            "بادجي أزرق,طيور زينة حية,150,متوفر,,"
            f'{url3},"=IMAGE(""{url4}"")",\n'
        )
        parsed = sc.parse_inventory_csv(csv_preview_only)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["image"], url3)
        self.assertEqual(parsed[0]["images"], [url3, url4])

        csv_precedence = (
            "المنتج,القسم,السعر,التوفر,رابط الصورة,رابط الصورة 2,رابط الصورة 3,"
            "صورة المنتج,صورة المنتج 2,صورة المنتج 3\n"
            "بادجي أزرق,طيور زينة حية,150,متوفر,"
            f"{self.IMAGE_URL},,,{url3},,\n"
        )
        parsed = sc.parse_inventory_csv(csv_precedence)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["images"], [self.IMAGE_URL])

        csv_alt_headers = (
            "المنتج,القسم,السعر,التوفر,رابط الصوره,رابط الصوره 2\n"
            "بادجي أزرق,طيور زينة حية,150,متوفر,"
            f"{self.IMAGE_URL},{url2}\n"
        )
        parsed = sc.parse_inventory_csv(csv_alt_headers)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["images"], [self.IMAGE_URL, url2])

    def test_more_image_detection_and_batch_planning(self):
        item, urls = self._multi_image_item(4)
        items = [item]
        for query in (
            "صور تانية",
            "وريني صور تانية",
            "باقي الصور",
            "فيه صور تانية؟",
            "صور أكتر",
            "more photos",
        ):
            with self.subTest(query=query):
                self.assertTrue(sc.is_more_product_images_request(query))
        for query in (
            "افحص صورة البادجي فيها ايه؟",
            "عندك بادجي أزرق؟",
            "عايز الصورة",
        ):
            with self.subTest(query=query):
                self.assertFalse(sc.is_more_product_images_request(query))

        plan = sc.plan_product_image_send("عندك بادجي أزرق؟", items)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["images"], urls[:3])
        self.assertEqual(plan["start_index"], 1)
        self.assertEqual(plan["total_images"], 4)
        self.assertFalse(plan["more_requested"])
        messages = sc.build_product_image_messages(plan)
        self.assertEqual([url for url, _ in messages], urls[:3])
        for idx, (_, caption) in enumerate(messages, start=1):
            self.assertIn("بادجي أزرق", caption)
            self.assertTrue(caption.endswith(f"({idx}/4)"), caption)

        history = [{"role": "user", "content": "عندك بادجي أزرق؟"}]
        more_plan = sc.plan_product_image_send(
            "وريني باقي الصور", items, history=history
        )
        self.assertIsNotNone(more_plan)
        self.assertTrue(more_plan["more_requested"])
        self.assertEqual(more_plan["images"], [urls[3]])
        self.assertEqual(more_plan["start_index"], 4)
        more_messages = sc.build_product_image_messages(more_plan)
        self.assertEqual([url for url, _ in more_messages], [urls[3]])
        self.assertTrue(more_messages[0][1].endswith("(4/4)"))

        fallback_plan = sc.plan_product_image_send(
            "فيه صور تانية؟", items, fallback_item=item
        )
        self.assertIsNotNone(fallback_plan)
        self.assertEqual(fallback_plan["images"], [urls[3]])

        three_item, _ = self._multi_image_item(3)
        no_more = sc.plan_product_image_send(
            "صور تانية", [three_item], fallback_item=three_item
        )
        self.assertIsNotNone(no_more)
        self.assertTrue(no_more["more_requested"])
        self.assertEqual(no_more["images"], [])
        self.assertEqual(no_more["total_images"], 3)
        self.assertEqual(sc.build_product_image_messages(no_more), [])

        # أسئلة التشخيص والمنتجات غير المتوفرة لا ترسل صور منتجات.
        self.assertIsNone(
            sc.plan_product_image_send(
                "افحص صورة البادجي أزرق فيها ايه؟", items
            )
        )
        unavailable, _ = self._multi_image_item(4)
        unavailable["available"] = False
        unavailable["status"] = "غير متوفر"
        self.assertIsNone(
            sc.plan_product_image_send(
                "عايز الصورة", [unavailable], fallback_item=unavailable
            )
        )

    def test_format_product_image_caption_numbering(self):
        item, _ = self._multi_image_item(1)
        expected_base = (
            f"بادجي أزرق — {sc.format_item_price(item)} | متوفر"
        )
        self.assertEqual(sc.format_product_image_caption(item), expected_base)
        self.assertEqual(
            sc.format_product_image_caption(item, index=1, total=1),
            expected_base,
        )
        self.assertEqual(
            sc.format_product_image_caption(item, index=None, total=3),
            expected_base,
        )
        self.assertEqual(
            sc.format_product_image_caption(item, index=1, total=3),
            expected_base + " (1/3)",
        )
        self.assertEqual(
            sc.format_product_image_caption(item, index=4, total=4),
            expected_base + " (4/4)",
        )

    def _multi_image_item(self, count=4):
        item = make_item(
            "بادجي أزرق", "طيور زينة حية", 150, aliases="بودجي، بادجى"
        )
        urls = [
            f"https://example.com/bird-{i}.jpg"
            for i in range(1, count + 1)
        ]
        item["image"] = urls[0] if urls else ""
        item["images"] = urls
        return item, urls

    def test_find_matching_inventory_items_arabic_variants(self):
        items = self._image_items()
        for query in (
            "عندك بادجي؟",
            "بكام البادجي الأزرق؟",
            "عندك بودجي؟",
            "عايز أشوف بادجى",
        ):
            with self.subTest(query=query):
                matches = sc.find_matching_inventory_items(query, items)
                self.assertEqual([m["product"] for m in matches], ["بادجي أزرق"])

        self.assertEqual(
            [m["product"] for m in sc.find_matching_inventory_items("بكام دراي القطط؟", items)],
            ["دراي قطط"],
        )
        # غير المتوفر أو بلا صورة لا يُرسل له إرسال صورة
        self.assertEqual(sc.find_matching_inventory_items("عندك كوكتيل؟", items), [])
        self.assertEqual(sc.find_matching_inventory_items("بكام جوبي؟", items), [])

    def test_find_matching_inventory_items_respects_product_scope(self):
        items = make_scope_items()
        for it in items:
            it["image"] = f"https://example.com/{it['product']}.jpg"
        self.assertEqual(
            [
                m["product"]
                for m in sc.find_matching_inventory_items(
                    "هل يوجد دراي للقطط؟", items, limit=5
                )
            ],
            ["دراي قطط"],
        )
        self.assertEqual(
            [
                m["product"]
                for m in sc.find_matching_inventory_items(
                    "بكام دراي الشامبو للقطط؟", items, limit=5
                )
            ],
            ["دراي شامبو للقطط"],
        )
        self.assertEqual(
            [
                m["product"]
                for m in sc.find_matching_inventory_items(
                    "عندك ديكور للحوض؟", items, limit=5
                )
            ],
            ["ديكور للحوض"],
        )
        self.assertEqual(
            [
                m["product"]
                for m in sc.find_matching_inventory_items(
                    "عندك حوض سمك؟", items, limit=5
                )
            ],
            ["حوض سمك زجاج 60 سم"],
        )

    def test_image_request_detection_and_follow_up_resolution(self):
        items = self._image_items()
        history = [
            {"role": "user", "content": "عندك بادجي؟"},
            {"role": "assistant", "content": "متوفر بادجي أزرق بسعر 150 جنيه."},
        ]
        for query in (
            "عايز الصورة",
            "ابعت الصورة",
            "ابعتها",
            "وريني صورتها",
            "طيب الصورة",
            "photo please",
        ):
            with self.subTest(query=query):
                self.assertTrue(sc.is_product_image_request(query))
                item = sc.resolve_product_image_item(query, items, history=history)
                self.assertIsNotNone(item)
                self.assertEqual(item["product"], "بادجي أزرق")

        # سياق تشخيص صورة مرفقة ليس طلب صورة منتج
        self.assertFalse(sc.is_product_image_request("افحص هذه الصورة: ما المشكلة؟"))
        self.assertFalse(sc.is_product_image_request("الصورة دي فيها ايه؟"))

        # عند غياب السجل يُستخدم آخر منتج محفوظ لنفس المحادثة
        fallback = items[3]
        item = sc.resolve_product_image_item(
            "ابعت الصورة", items, fallback_item=fallback
        )
        self.assertIsNotNone(item)
        self.assertEqual(item["product"], "دراي قطط")

        # ذاكرة المتابعة لا ترسل صورة قديمة إذا حُذفت الصورة من المخزون الحالي
        cleared = dict(items[3])
        cleared["image"] = ""
        self.assertIsNone(
            sc.resolve_product_image_item(
                "ابعت الصورة", [items[0], items[2], cleared], fallback_item=fallback
            )
        )

        # السؤال المباشر عن المنتج يحل المنتج من نص السؤال
        direct = sc.resolve_product_image_item("عندك بادجي؟", items)
        self.assertEqual(direct["product"], "بادجي أزرق")

        # سؤال تشخيص/مرض يذكر اسم المنتج لا يُرسل صورة المنتج
        self.assertIsNone(
            sc.resolve_product_image_item("افحص صورة البادجي، فيها ايه؟", items)
        )

    def test_inventory_text_marks_image_availability(self):
        items = self._image_items()
        text = sc.format_inventory_text(items)
        self.assertIn("[صورة متاحة]", text)
        self.assertEqual(text.count("[صورة متاحة]"), 2)
        line = sc._inventory_prompt_line(items[0])
        self.assertIn("صورة متاحة", line)
        self.assertNotIn("صورة متاحة", sc._inventory_prompt_line(items[1]))
        self.assertNotIn("صورة متاحة", sc._inventory_prompt_line(items[2]))

    def test_inventory_text_marks_multiple_images(self):
        multi, multi_urls = self._multi_image_item(3)
        single, _ = self._multi_image_item(1)
        single["product"] = "دراي قطط"
        unavailable, _ = self._multi_image_item(4)
        unavailable["product"] = "كوكتيل رمادي"
        unavailable["available"] = False
        unavailable["status"] = "غير متوفر"
        items = [multi, single, unavailable]

        text = sc.format_inventory_text(items)
        self.assertIn(f"[صور متاحة: {len(multi_urls)}]", text)
        self.assertIn("[صورة متاحة]", text)
        self.assertEqual(text.count("[صور متاحة:"), 1)
        self.assertEqual(text.count("[صورة متاحة]"), 1)

        multi_line = sc._inventory_prompt_line(multi)
        self.assertIn("| صور متاحة: 3", multi_line)
        self.assertNotIn("| صورة متاحة", multi_line)
        self.assertIn(
            "| صورة متاحة", sc._inventory_prompt_line(single)
        )
        self.assertNotIn("صور", sc._inventory_prompt_line(unavailable))

    def test_send_whatsapp_image_cloud_prefers_media_upload(self):
        jpeg = b"\xff\xd8\xff\xe0" + b"fake-image-data" * 8
        calls = []

        class _Resp:
            def __init__(self, body=b""):
                self.body = body

            def read(self, n=-1):
                if n is None or n < 0:
                    return self.body
                return self.body[:n]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=None):
            url = req.full_url
            data = req.data or b""
            calls.append((url, data, dict(req.header_items())))
            if "googleusercontent.com" in url:
                return _Resp(jpeg)
            if url.endswith("/media"):
                return _Resp(json.dumps({"id": "media_123"}).encode("utf-8"))
            if url.endswith("/messages"):
                return _Resp(b'{"messages":[{"id":"wamid.1"}]}')
            raise AssertionError(f"unexpected url: {url}")

        with mock.patch.object(sc, "urlopen", side_effect=fake_urlopen):
            sent = sc.send_whatsapp_image_cloud(
                "token-123",
                "999",
                "201000000000",
                f"https://drive.google.com/thumbnail?id={self.IMAGE_ID}&sz=w1000",
                caption="بادجي أزرق — 150 ج | متوفر",
            )
        self.assertTrue(sent)
        media_calls = [c for c in calls if c[0].endswith("/media")]
        self.assertEqual(len(media_calls), 1)
        self.assertIn(b'name="file"', media_calls[0][1])
        self.assertIn(b"fake-image-data", media_calls[0][1])
        self.assertIn("multipart/form-data", media_calls[0][2].get("Content-type", ""))

        message_calls = [c for c in calls if c[0].endswith("/messages")]
        self.assertEqual(len(message_calls), 1)
        payload = json.loads(message_calls[0][1].decode("utf-8"))
        self.assertEqual(payload["type"], "image")
        self.assertEqual(payload["image"]["id"], "media_123")
        self.assertIn("بادجي أزرق", payload["image"]["caption"])
        self.assertNotIn("link", payload["image"])

    def test_send_whatsapp_image_cloud_falls_back_to_link(self):
        payloads = []

        def fake_post(url, payload, token, timeout=10.0):
            payloads.append((url, payload, token))
            return {}

        with mock.patch.object(
            sc, "download_product_image", return_value=(None, None)
        ), mock.patch.object(sc, "_graph_post_json", side_effect=fake_post):
            sent = sc.send_whatsapp_image_cloud(
                "token-123",
                "999",
                "201000000000",
                "https://example.com/product.jpg",
                caption="منتج تجريبي",
            )
        self.assertTrue(sent)
        self.assertEqual(len(payloads), 1)
        image = payloads[0][1]["image"]
        self.assertEqual(image["link"], "https://example.com/product.jpg")
        self.assertEqual(image["caption"], "منتج تجريبي")

    def test_streamlit_app_shows_product_images_in_cards_and_chat(self):
        app_src = (ROOT / "app.py").read_text(encoding="utf-8")
        for needle in (
            "resolve_product_image_item",
            "get_item_image_urls",
            "format_product_image_caption",
            "product_image_url",
            "product_images",
            "_render_assistant_product_image",
            "render_product_images_grid",
            "card_image_urls",
            "columns_per_row=3",
            "🖼️ {len(card_image_urls)} صور",
        ):
            self.assertIn(needle, app_src)

    def test_streamlit_app_displays_multiple_product_images(self):
        from streamlit.testing.v1 import AppTest

        item_urls = [
            f"https://example.com/bird-{i}.jpg" for i in range(1, 5)
        ]
        csv_text = (
            "المنتج,القسم,السعر,التوفر,رابط الصورة,رابط الصورة 2,رابط الصورة 3,"
            "صورة المنتج,صورة المنتج 2,صورة المنتج 3\n"
            "بادجي أزرق,طيور زينة حية,150,متوفر,"
            f"{item_urls[0]},{item_urls[1]},"
            f'"{item_urls[2]}\n{item_urls[3]}",,,\n'
        )

        class _Resp:
            def __init__(self, body):
                self.body = body.encode("utf-8")

            def read(self, *args):
                return self.body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        env = {
            "GROQ_API_KEY": "",
            "GEMINI_API_KEY": "",
            "SHEET_CSV_URL": (
                "https://example.test/sheet-multi-images-4.csv"
            ),
            "ORDER_WEBHOOK_URL": "",
            "UPSTASH_REDIS_REST_URL": "",
            "UPSTASH_REDIS_REST_TOKEN": "",
        }
        with mock.patch.dict(os.environ, env), mock.patch(
            "urllib.request.urlopen", return_value=_Resp(csv_text)
        ):
            at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
            at.run()
            self.assertFalse([str(e.value) for e in at.exception])
            self.assertEqual(len(at.session_state.inventory_items), 1)
            self.assertIn("🖼️ 4 صور", [c.value for c in at.caption])
            card_images = [
                url
                for img in at.get("image")
                for url in (img.value or [])
            ]
            # الصورة الأولى تظهر كمصغّرة بالكارت، وباقي الصور (2..4) في الشبكة أسفلها دون تكرار.
            self.assertEqual(card_images, item_urls)

            at.chat_input[0].set_value("عندك بادجي أزرق؟").run()
            self.assertFalse([str(e.value) for e in at.exception])

            assistant = at.session_state.messages[-1]
            self.assertEqual(assistant["role"], "assistant")
            self.assertEqual(assistant["product_images"], item_urls)
            self.assertEqual(assistant["product_image_url"], item_urls[0])
            self.assertIn("بادجي أزرق", assistant["product_image_caption"])
            captions = [
                cap
                for img in at.get("image")
                for cap in (img.captions or [])
            ]
            for idx in range(1, 5):
                self.assertTrue(
                    any(
                        caption.endswith(f"({idx}/4)")
                        for caption in captions
                    ),
                    captions,
                )

    def test_inventory_sheet_script_supports_three_images(self):
        src = (
            ROOT / "templates" / "build_inventory_sheet.gs"
        ).read_text(encoding="utf-8")
        for needle in (
            "MAX_IMAGES: 3",
            "URL_HEADERS: ['رابط الصورة', 'رابط الصورة 2', 'رابط الصورة 3']",
            "PREVIEW_HEADERS: ['صورة المنتج', 'صورة المنتج 2', 'صورة المنتج 3']",
            "function uploadProductImageFromDialog(payload)",
            "function normalizeProductImageRows_",
            "function buildProductImageDialogHtml_",
            "multiple",
            "استبدال الصور الحالية",
            "تم قبول أول",
        ):
            self.assertIn(needle, src, needle)

    def test_policy_mentions_multi_image_flow(self):
        src = (
            ROOT / "bot" / "assistant_policy.py"
        ).read_text(encoding="utf-8")
        for needle in (
            "حتى 3 صور",
            "صور تانية",
            "رابط الصورة 2",
            "لا توجد صور إضافية متاحة",
        ):
            self.assertIn(needle, src, needle)

    def test_whatsapp_entrypoints_send_images_with_history(self):
        for rel in ("whatsapp_bot.py", "bot/api/index.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            for needle in (
                "plan_product_image_send",
                "PRODUCT_IMAGE_SEND_BUDGET_SECONDS",
                "send_whatsapp_image_cloud",
                "send_product_image_for_query(",
                "history=history",
                "assistant_reply=reply",
                "format_product_image_caption",
                "WA_PRODUCT_IMAGE_SKIPPED",
            ):
                self.assertIn(needle, src, f"{rel}: {needle}")
            self.assertNotIn("if not img_bytes:\n        send_product_image_for_query", src, rel)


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
        self.assertEqual(len(history), 12)
        self.assertEqual(history[0], {"role": "user", "content": "سؤال 0"})
        self.assertEqual(history[-1], {"role": "assistant", "content": "رد 5"})
        self.assertEqual(len(store.get_history(key, limit=4)), 4)
        self.assertEqual(store.get_history(key, limit=0), [])

        # الحد الافتراضي الموسع: آخر 24 رسالة (12 تبادلاً).
        for i in range(6, 16):
            store.append_exchange(key, f"سؤال {i}", f"رد {i}")
        expanded = store.get_history(key)
        self.assertEqual(len(expanded), cs.DEFAULT_MAX_MESSAGES)
        self.assertEqual(len(expanded), 24)
        self.assertEqual(expanded[0], {"role": "user", "content": "سؤال 4"})
        self.assertEqual(expanded[-1], {"role": "assistant", "content": "رد 15"})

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

    def test_select_recent_messages_window_and_minimum(self):
        history = []
        for i in range(15):
            history.append({"role": "user", "content": f"سؤال رقم {i} عن الحوض"})
            history.append({"role": "assistant", "content": f"رد رقم {i} على السؤال"})

        selected = cs.select_recent_messages(
            history,
            max_messages=21,
            max_chars=8000,
            min_messages=4,
        )
        self.assertLessEqual(len(selected), 21)
        self.assertEqual(selected[0]["role"], "user")
        self.assertEqual(selected[-1]["role"], "assistant")
        self.assertEqual(selected[-2]["content"], "سؤال رقم 14 عن الحوض")
        self.assertNotIn("سؤال رقم 0 عن الحوض", [m["content"] for m in selected])

        # حتى لو ضاقت ميزانية الأحرف تبقى آخر 4 رسائل على الأقل.
        long_history = []
        for i in range(5):
            long_history.append({"role": "user", "content": "س" * 400 + str(i)})
            long_history.append({"role": "assistant", "content": "ر" * 400 + str(i)})
        tight = cs.select_recent_messages(
            long_history,
            max_messages=10,
            max_chars=600,
            min_messages=4,
            max_message_chars=500,
        )
        self.assertEqual(len(tight), 4)
        self.assertEqual(tight[0]["role"], "user")
        self.assertEqual(tight[-1]["content"], "ر" * 400 + "4")

        # لا نبدأ النافذة برد مساعد يتيم.
        orphan = cs.select_recent_messages(
            [
                {"role": "assistant", "content": "رد يتيم"},
                {"role": "user", "content": "سؤال"},
                {"role": "assistant", "content": "رد"},
            ]
        )
        self.assertEqual([m["role"] for m in orphan], ["user", "assistant"])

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
        self.assertEqual(len(stored), 12)
        contents = [json.loads(raw) for raw in stored]
        self.assertEqual(contents[0], {"role": "user", "content": "u0"})
        self.assertEqual(contents[-1], {"role": "assistant", "content": "a5"})
        self.assertEqual(fake.expires[key], str(48 * 60 * 60))

        history = store.get_history(key)
        self.assertEqual(len(history), 12)
        self.assertEqual(history[0]["content"], "u0")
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


class _FakeGeminiResponse:
    def __init__(self, text):
        self.text = text


class _FakeGeminiModels:
    def __init__(self, text):
        self.text = text
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeGeminiResponse(self.text)


class _FakeGeminiClient:
    def __init__(self, text):
        self.models = _FakeGeminiModels(text)


class _FailingGroq:
    def __init__(self, secret):
        self.secret = secret
        self.chat = self
        self.completions = self

    def create(self, **kwargs):
        raise RuntimeError(f"Bearer {self.secret} unauthorized")


def _load_entrypoint(module_name, rel_path):
    spec = importlib.util.spec_from_file_location(module_name, ROOT / rel_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WhatsAppEntrypointImageTests(unittest.TestCase):
    SENDER = "201000000000"

    def _items(self, count=4):
        item = make_item(
            "بادجي أزرق", "طيور زينة حية", 150, aliases="بودجي"
        )
        urls = [
            f"https://example.com/bird-{i}.jpg"
            for i in range(1, count + 1)
        ]
        item["image"] = urls[0] if urls else ""
        item["images"] = urls
        return [item], urls

    def _enter_stock_patches(self, stack, mod, current_items):
        stack.enter_context(
            mock.patch.object(
                mod, "refresh_inventory_cache", lambda *a, **k: None
            )
        )
        stack.enter_context(
            mock.patch.object(
                mod,
                "get_inventory_snapshot",
                lambda *a, **k: (current_items, "نص المخزون"),
                create=True,
            )
        )
        stack.enter_context(
            mock.patch.dict(
                mod.INVENTORY_CACHE, {"items": current_items}
            )
        )
        stack.enter_context(
            mock.patch.dict(
                mod.LAST_PRODUCT_IMAGE_BY_SENDER, {}, clear=True
            )
        )
        stack.enter_context(
            mock.patch.object(mod, "WHATSAPP_TOKEN", "token")
        )
        stack.enter_context(
            mock.patch.object(mod, "PHONE_NUMBER_ID", "999")
        )

    def test_entrypoints_send_multi_image_batches_and_more_reply(self):
        for rel, mod_name in (
            ("bot/api/index.py", "test_vercel_multi_images_flow"),
            ("whatsapp_bot.py", "test_render_multi_images_flow"),
        ):
            with self.subTest(entrypoint=rel):
                mod = _load_entrypoint(mod_name, rel)
                current_items, urls = self._items(4)
                sent_images = []
                sent_texts = []

                def fake_image(to, image_url, caption=""):
                    sent_images.append((to, image_url, caption))
                    return True

                def fake_text(to, text):
                    sent_texts.append((to, text))
                    return True

                with contextlib.ExitStack() as stack:
                    self._enter_stock_patches(stack, mod, current_items)
                    stack.enter_context(
                        mock.patch.object(
                            mod,
                            "send_whatsapp_image",
                            side_effect=fake_image,
                        )
                    )
                    stack.enter_context(
                        mock.patch.object(
                            mod,
                            "send_whatsapp_text",
                            side_effect=fake_text,
                        )
                    )

                    mod.send_product_image_for_query(
                        self.SENDER, "عندك بادجي أزرق؟"
                    )
                    self.assertEqual(
                        [url for _, url, _ in sent_images], urls[:3]
                    )
                    self.assertEqual(sent_texts, [])
                    for idx, (_, _, caption) in enumerate(
                        sent_images, start=1
                    ):
                        self.assertTrue(
                            caption.endswith(f"({idx}/4)"), caption
                        )

                    sent_images.clear()
                    mod.send_product_image_for_query(
                        self.SENDER, "وريني صور تانية"
                    )
                    self.assertEqual(
                        [url for _, url, _ in sent_images], [urls[3]]
                    )
                    self.assertTrue(
                        sent_images[0][2].endswith("(4/4)")
                    )
                    self.assertEqual(sent_texts, [])

                    sent_images.clear()
                    mod.LAST_PRODUCT_IMAGE_BY_SENDER.clear()
                    mod.send_product_image_for_query(
                        self.SENDER,
                        "عايز الصورة",
                        history=[
                            {
                                "role": "user",
                                "content": "عندك بادجي أزرق؟",
                            }
                        ],
                    )
                    self.assertEqual(
                        [url for _, url, _ in sent_images], urls[:3]
                    )

                    # ثلاث صور فقط: «صور تانية» يرد برسالة عدم وجود صور إضافية.
                    current_items[:] = self._items(3)[0]
                    sent_images.clear()
                    sent_texts.clear()
                    mod.LAST_PRODUCT_IMAGE_BY_SENDER.clear()
                    mod.send_product_image_for_query(
                        self.SENDER, "عندك بادجي أزرق؟"
                    )
                    sent_images.clear()
                    mod.send_product_image_for_query(
                        self.SENDER, "صور تانية"
                    )
                    self.assertEqual(sent_images, [])
                    self.assertEqual(len(sent_texts), 1)
                    self.assertIn(
                        "مفيش صور إضافية متاحة للمنتج «بادجي أزرق» حالياً.",
                        sent_texts[0][1],
                    )

    def test_entrypoints_fallback_text_urls_and_time_budget(self):
        for rel, mod_name in (
            ("bot/api/index.py", "test_vercel_multi_images_fallback"),
            ("whatsapp_bot.py", "test_render_multi_images_fallback"),
        ):
            with self.subTest(entrypoint=rel):
                mod = _load_entrypoint(mod_name, rel)
                current_items, urls = self._items(4)
                sent_images = []
                sent_texts = []

                def fake_image_fail(to, image_url, caption=""):
                    sent_images.append((to, image_url, caption))
                    return False

                def fake_text(to, text):
                    sent_texts.append((to, text))
                    return True

                with contextlib.ExitStack() as stack:
                    self._enter_stock_patches(stack, mod, current_items)
                    stack.enter_context(
                        mock.patch.object(
                            mod,
                            "send_whatsapp_image",
                            side_effect=fake_image_fail,
                        )
                    )
                    stack.enter_context(
                        mock.patch.object(
                            mod,
                            "send_whatsapp_text",
                            side_effect=fake_text,
                        )
                    )
                    mod.send_product_image_for_query(
                        self.SENDER, "عندك بادجي أزرق؟"
                    )
                self.assertEqual(
                    [url for _, url, _ in sent_images], urls[:3]
                )
                self.assertEqual(len(sent_texts), 1)
                fallback_text = sent_texts[0][1]
                self.assertIn("صور بادجي أزرق:", fallback_text)
                for url in urls[:3]:
                    self.assertIn(url, fallback_text)

                # تجاوز الميزانية الزمنية يوقف إرسال بقية الصور.
                sent_images.clear()
                sent_texts.clear()
                fake_time = mock.Mock(
                    monotonic=mock.Mock(side_effect=[0.0, 30.0])
                )

                def fake_image_ok(to, image_url, caption=""):
                    sent_images.append((to, image_url, caption))
                    return True

                with contextlib.ExitStack() as stack:
                    self._enter_stock_patches(stack, mod, current_items)
                    stack.enter_context(
                        mock.patch.object(mod, "time", fake_time)
                    )
                    stack.enter_context(
                        mock.patch.object(
                            mod,
                            "send_whatsapp_image",
                            side_effect=fake_image_ok,
                        )
                    )
                    stack.enter_context(
                        mock.patch.object(
                            mod,
                            "send_whatsapp_text",
                            side_effect=fake_text,
                        )
                    )
                    mod.send_product_image_for_query(
                        self.SENDER, "عندك بادجي أزرق؟"
                    )
                self.assertEqual(
                    [url for _, url, _ in sent_images], [urls[0]]
                )
                self.assertEqual(sent_texts, [])


class BotFallbackTests(unittest.TestCase):
    def test_whatsapp_bot_uses_gemini_when_groq_missing(self):
        wb = _load_entrypoint("test_whatsapp_bot_missing_groq", "whatsapp_bot.py")
        fake = _FakeGeminiClient("إجابة احتياطية من Gemini.")
        with mock.patch.object(wb, "groq_client", None), mock.patch.object(
            wb, "gemini_client", fake
        ), mock.patch.object(
            wb, "build_gemini_http_options", return_value=None
        ), mock.patch.object(
            wb, "refresh_inventory_cache", lambda *a, **k: None
        ):
            reply = wb.generate_ai_reply("إيه أفضل سمك لحوض صغير؟", history=[])
        self.assertEqual(reply, "إجابة احتياطية من Gemini.")
        self.assertEqual(fake.models.calls[0]["model"], "gemini-3.5-flash-lite")

    def test_whatsapp_bot_falls_back_when_groq_fails_without_leaking_secret(self):
        wb = _load_entrypoint("test_whatsapp_bot_failing_groq", "whatsapp_bot.py")
        secret = "sk-secret-token-123456"
        fake = _FakeGeminiClient("رد Gemini بعد فشل Groq.")
        output = io.StringIO()
        with mock.patch.object(wb, "groq_client", _FailingGroq(secret)), mock.patch.object(
            wb, "gemini_client", fake
        ), mock.patch.object(
            wb, "build_gemini_http_options", return_value=None
        ), mock.patch.object(
            wb, "refresh_inventory_cache", lambda *a, **k: None
        ), contextlib.redirect_stdout(output):
            reply = wb.generate_ai_reply("إيه أفضل سمك لحوض صغير؟", history=[])
        self.assertEqual(reply, "رد Gemini بعد فشل Groq.")
        self.assertIn("GROQ_FAIL", output.getvalue())
        self.assertNotIn(secret, output.getvalue())

    def test_vercel_bot_uses_gemini_when_groq_missing_or_failing(self):
        idx = _load_entrypoint("test_vercel_bot_mod", "bot/api/index.py")
        fake = _FakeGeminiClient("رد Gemini من فيركل.")
        with mock.patch.object(idx, "groq_client", None), mock.patch.object(
            idx, "gemini_client", fake
        ), mock.patch.object(
            idx, "build_gemini_http_options", return_value=None
        ), mock.patch.object(
            idx, "refresh_inventory_cache", lambda *a, **k: None
        ):
            reply = idx.generate_ai_reply("إيه أفضل سمك لحوض صغير؟", history=[])
        self.assertEqual(reply, "رد Gemini من فيركل.")
        self.assertEqual(fake.models.calls[0]["model"], "gemini-3.5-flash-lite")

        secret = "sk-secret-token-654321"
        fake2 = _FakeGeminiClient("رد Gemini الثاني.")
        output = io.StringIO()
        with mock.patch.object(
            idx, "groq_client", _FailingGroq(secret)
        ), mock.patch.object(
            idx, "WORKING_GROQ_MODEL", "llama-3.3-70b-versatile"
        ), mock.patch.object(
            idx, "gemini_client", fake2
        ), mock.patch.object(
            idx, "build_gemini_http_options", return_value=None
        ), mock.patch.object(
            idx, "refresh_inventory_cache", lambda *a, **k: None
        ), contextlib.redirect_stdout(output):
            reply2 = idx.generate_ai_reply("إيه أفضل سمك لحوض صغير؟", history=[])
        self.assertEqual(reply2, "رد Gemini الثاني.")
        self.assertIn("GROQ_FAIL", output.getvalue())
        self.assertNotIn(secret, output.getvalue())


class ScopedEntrypointGuardTests(unittest.TestCase):
    def test_vercel_direct_guard_and_fallback_are_scoped(self):
        idx = _load_entrypoint("test_vercel_scoped_mod", "bot/api/index.py")
        items = make_scope_items()

        reply = idx.get_direct_guard_reply("هل يوجد دراي للقطط؟", items)
        self.assertIn("دراي قطط", reply)
        self.assertNotIn("دراي شامبو", reply)
        self.assertNotIn("دراي كلاب", reply)

        tanks = idx.get_direct_guard_reply("أحواض للسمك", items)
        self.assertIn("حوض سمك زجاج 60 سم", tanks)
        self.assertNotIn("ديكور للحوض", tanks)
        self.assertNotIn("جرش أحواض", tanks)

        self.assertIn(
            "ديكور للحوض",
            idx.get_direct_guard_reply("ديكور للحوض", items),
        )
        self.assertIn(
            "دراي شامبو للقطط",
            idx.get_direct_guard_reply("بكام دراي الشامبو للقطط؟", items),
        )

        with mock.patch.object(
            idx, "refresh_inventory_cache", lambda *a, **k: None
        ), mock.patch.dict(
            idx.INVENTORY_CACHE, {"items": items, "updated_at": 0}, clear=False
        ):
            fallback = idx.search_catalog_fallback("أحواض للسمك", history=[])
            self.assertIn("حوض سمك زجاج 60 سم", fallback)
            self.assertNotIn("ديكور للحوض", fallback)
            self.assertNotIn("جرش أحواض", fallback)

            # حتى لو تعطل الرد المباشر، يظل البحث الاحتياطي مقيّداً بالنطاق.
            with mock.patch.object(
                idx, "get_direct_guard_reply", return_value=None
            ):
                scoped_fallback = idx.search_catalog_fallback(
                    "بكام دراي الشامبو للقطط؟", history=[]
                )
                self.assertIn("دراي شامبو للقطط", scoped_fallback)
                self.assertNotIn("دراي قطط", scoped_fallback)
                self.assertNotIn("دراي كلاب", scoped_fallback)

    def test_whatsapp_direct_guard_is_scoped(self):
        wb = _load_entrypoint("test_whatsapp_scoped_mod", "whatsapp_bot.py")
        items = make_scope_items()
        history = [
            {"role": "user", "content": "عندكم طعام للقطط الصغيرة؟"},
            {"role": "assistant", "content": "متوفر دراي قطط."},
        ]
        with mock.patch.object(
            wb, "get_inventory_snapshot", lambda *a, **k: (items, None)
        ):
            dry = wb._get_direct_guard_reply(
                "هل يوجد دراي للقطط؟", None
            )
            self.assertIn("دراي قطط", dry)
            self.assertNotIn("دراي شامبو", dry)
            self.assertNotIn("دراي كلاب", dry)

            follow = wb._get_direct_guard_reply(
                "بكام الدراي؟", None, history=history
            )
            self.assertIn("دراي قطط", follow)
            self.assertNotIn("دراي كلاب", follow)

            decor = wb._get_direct_guard_reply("ديكور للحوض", None)
            self.assertIn("ديكور للحوض", decor)
            self.assertNotIn("حوض سمك", decor)

            gravel = wb._get_direct_guard_reply("جرش أحواض", None)
            self.assertIn("جرش أحواض", gravel)
            self.assertNotIn("حوض سمك", gravel)

            # الصور لا تُقاطع حراس الردود المباشرة (img_bytes غير فارغ).
            self.assertIsNone(
                wb._get_direct_guard_reply("ديكور للحوض", b"img")
            )


class SetupBuilderTests(unittest.TestCase):
    def test_parse_setup_request_and_does_not_hijack_regular_queries(self):
        req = sb.parse_setup_request(
            "عايز تجهيزة حوض للجوبي في حدود 1500 جنيه"
        )
        self.assertIsNotNone(req)
        self.assertEqual(req.fish_key, "guppy")
        self.assertEqual(req.budget, 1500.0)
        self.assertFalse(req.needs_more_info)

        betta = sb.parse_setup_request("حوض كامل للفيتا بميزانية 800")
        self.assertIsNotNone(betta)
        self.assertEqual(betta.fish_key, "betta")
        self.assertEqual(betta.budget, 800.0)

        sized = sb.parse_setup_request("جهز لي حوض 60 سم")
        self.assertIsNotNone(sized)
        self.assertEqual(sized.tank_length_cm, 60)
        self.assertIsNone(sized.budget)

        general = sb.parse_setup_request("حوض كامل للسمك")
        self.assertIsNotNone(general)
        self.assertEqual(general.fish_key, "general")
        self.assertTrue(general.needs_more_info)

        for query in (
            "بكام حوض سمك كامل؟",
            "بكام حوض سمك؟",
            "أحواض للسمك",
            "عايز حوض للجوبي",
            "عندكم حوض للجوبي؟",
            "عايز تجهيزة قطة",
            "بكام الفلتر؟",
        ):
            with self.subTest(query=query):
                self.assertIsNone(sb.parse_setup_request(query))

        items = make_setup_items()
        self.assertIsNone(
            sc.build_setup_guard_reply(
                items, "201063512728", "أحواض للسمك"
            )
        )
        regular_tanks = sc.build_scoped_catalog_reply(
            items, "201063512728", "أحواض للسمك"
        )
        self.assertIn("حوض سمك زجاج 40 سم", regular_tanks)
        self.assertNotIn("تجهيزة مقترحة", regular_tanks)
        self.assertNotIn("ديكور سفينة", regular_tanks)

    def test_plan_respects_budget_roles_and_fish_rules(self):
        items = make_setup_items()

        guppy = sb.build_setup_plan(
            items, "عايز تجهيزة حوض للجوبي في حدود 1500 جنيه"
        )
        self.assertIsNotNone(guppy)
        self.assertEqual(
            set(guppy.selected),
            {"tank", "filter", "heater", "substrate", "conditioner", "food"},
        )
        self.assertLessEqual(guppy.total, 1500)
        self.assertEqual(guppy.missing_roles, [])
        self.assertEqual(guppy.selected["tank"]["product"], "حوض سمك زجاج 40 سم")
        self.assertIn("السخان", sc.build_setup_guard_reply(
            items, "201063512728", "عايز تجهيزة حوض للجوبي في حدود 1500 جنيه"
        ))

        betta = sb.build_setup_plan(
            items, "حوض كامل للفيتا بميزانية 1500"
        )
        self.assertIsNotNone(betta)
        self.assertIn("heater", betta.selected)
        # الفيتا تفضّل الفلتر الهادئ على الكانستر القوي.
        self.assertEqual(
            betta.selected["filter"]["product"],
            "فلتر داخلي هادئ 300 لتر/ساعة",
        )
        self.assertLessEqual(betta.total, 1500)

        goldfish = sb.build_setup_plan(
            items, "حوض كامل للجولدن فيش بميزانية 2000"
        )
        self.assertIsNotNone(goldfish)
        self.assertNotIn("heater", goldfish.selected)
        self.assertNotIn("heater", goldfish.missing_roles)
        self.assertEqual(
            goldfish.selected["tank"]["product"], "حوض سمك زجاج 60 سم"
        )
        self.assertLessEqual(goldfish.total, 2000)
        self.assertTrue(
            any("مياه باردة" in note for note in goldfish.notes),
            goldfish.notes,
        )

    def test_over_budget_missing_roles_and_unknown_defaults(self):
        items = make_setup_items()
        betta = sb.build_setup_plan(
            items, "حوض كامل للفيتا بميزانية 500"
        )
        self.assertIsNotNone(betta)
        self.assertEqual(betta.missing_roles, [])
        expected_min = sum(
            sb._item_price(it) for it in betta.selected.values()
        )
        self.assertEqual(betta.total, expected_min)
        self.assertGreater(betta.total, 500)
        self.assertAlmostEqual(betta.over_budget_by, betta.total - 500)
        reply = sb.format_setup_reply(betta, shop_url="0100000000")
        self.assertIn("أعلى من الميزانية", reply)
        self.assertIn(str(int(betta.total)), reply)

        no_filter_items = [
            it for it in items if not it["product"].startswith("فلتر")
        ]
        missing = sb.build_setup_plan(
            no_filter_items, "حوض كامل للجوبي بميزانية 1500"
        )
        self.assertIn("filter", missing.missing_roles)
        self.assertNotIn("filter", missing.selected)
        missing_reply = sb.format_setup_reply(missing, shop_url="0100000000")
        self.assertIn("غير متوفر حالياً من الأساسيات", missing_reply)
        self.assertIn("الفلتر", missing_reply)

        general_needs = sb.build_setup_plan(items, "حوض كامل للسمك")
        self.assertTrue(general_needs.needs_more_info)
        ask_reply = sb.format_setup_reply(
            general_needs, shop_url="0100000000"
        )
        self.assertIn("نوع السمك", ask_reply)
        self.assertIn("الميزانية", ask_reply)
        self.assertIn("حوض كامل للجوبي", ask_reply)
        self.assertNotIn("الإجمالي", ask_reply)

        general = sb.build_setup_plan(
            items, "حوض كامل للسمك بميزانية 800"
        )
        self.assertFalse(general.needs_more_info)
        self.assertIn("tank", general.selected)
        self.assertTrue(general.notes)
        self.assertTrue(
            any("استوائي" in note for note in general.notes), general.notes
        )

    def test_followup_from_history_and_no_hijack_of_lookup_question(self):
        history = [
            {"role": "user", "content": "عايز تجهيزة حوض"},
            {
                "role": "assistant",
                "content": "حدد نوع السمك والميزانية أو مقاس الحوض.",
            },
        ]
        follow = sb.parse_setup_request("طيب في حدود 1000", history=history)
        self.assertIsNotNone(follow)
        self.assertTrue(follow.inherited_from_history)
        self.assertEqual(follow.budget, 1000.0)
        self.assertFalse(follow.needs_more_info)

        bare = sb.parse_setup_request("طيب 1000", history=history)
        self.assertIsNotNone(bare)
        self.assertEqual(bare.budget, 1000.0)

        plan = sb.build_setup_plan(
            make_setup_items(), "طيب في حدود 1000", history=history
        )
        self.assertIsNotNone(plan)
        self.assertIn("tank", plan.selected)
        self.assertIn("filter", plan.selected)

        for query in ("بكام حوض سمك كامل؟", "عندكم حوض للجوبي؟", "بكام الفلتر؟"):
            with self.subTest(query=query):
                self.assertIsNone(
                    sb.parse_setup_request(query, history=history)
                )

        fish_history = history + [
            {"role": "user", "content": "طيب للجوبي 60 سم"},
            {"role": "assistant", "content": "تمام."},
        ]
        fish_follow = sb.parse_setup_request(
            "طيب للفيتا", history=fish_history
        )
        self.assertIsNotNone(fish_follow)
        self.assertEqual(fish_follow.fish_key, "betta")
        self.assertEqual(fish_follow.tank_length_cm, 60)
        self.assertTrue(fish_follow.inherited_from_history)

    def test_live_fish_are_optional_suggestions_and_whatsapp_link(self):
        items = make_setup_items()
        items.append(
            make_item("جوبي أخضر", "أسماك وكائنات حية", 30, available=False)
        )
        plan = sb.build_setup_plan(
            items, "عايز تجهيزة حوض للجوبي في حدود 1500 جنيه"
        )
        plan_names = [it["product"] for it in plan.items]
        self.assertNotIn("جوبي أصفر", plan_names)
        self.assertNotIn("فايتر أزرق", plan_names)
        self.assertEqual(
            [it["product"] for it in plan.fish_suggestions],
            ["جوبي أصفر"],
        )

        wa_url = sb.build_setup_whatsapp_url(plan, "201063512728")
        self.assertTrue(wa_url.startswith("https://wa.me/201063512728?"))
        from urllib.parse import parse_qs, urlparse, unquote

        parsed = urlparse(wa_url)
        self.assertEqual(parsed.netloc, "wa.me")
        self.assertEqual(parsed.path.lstrip("/"), "201063512728")
        message = parse_qs(parsed.query).get("text", [""])[0]
        for name in plan_names:
            self.assertIn(name, message)
        self.assertIn(str(int(plan.total)), message)
        self.assertIn("نوع السمك", message)
        self.assertIn("الجوبي", unquote(message))

    def test_dynamic_new_items_and_unclassified_report(self):
        items = make_setup_items()
        # نوع جديد من نفس النوع المعروف (فلتر) يُلتقط تلقائياً دون أسماء ثابتة.
        without_old_filters = [
            it
            for it in items
            if not it["product"].startswith("فلتر داخلي")
        ]
        plan = sb.build_setup_plan(
            without_old_filters, "حوض كامل للجوبي بميزانية 1500"
        )
        self.assertEqual(
            plan.selected["filter"]["product"],
            "فلتر خارجي كانستر قوي 600 لتر",
        )
        # صنف جديد كلياً في قسم لوازم الأسماك يظهر كخيار إضافي لا يختفي.
        self.assertIn(
            "منتج جديد غامض",
            [it["product"] for it in plan.items],
        )

        unclassified = sb.find_unclassified_aquarium_items(items)
        self.assertEqual(unclassified, ["منتج جديد غامض"])
        report = sc.get_unclassified_aquarium_report(items)
        self.assertIn("منتج جديد غامض", report)
        self.assertNotIn("حوض سمك", report)
        self.assertNotIn("ديكور سفينة", report)
        self.assertNotIn("شامبو قطط", report)

    def test_entrypoint_setup_guards_diagnostics_and_streamlit_cart(self):
        items = make_setup_items()
        query = "عايز تجهيزة حوض للجوبي في حدود 1500 جنيه"

        idx = _load_entrypoint("test_vercel_setup_mod", "bot/api/index.py")
        reply = idx.get_direct_guard_reply(query, items)
        self.assertIn("تجهيزة مقترحة لحوض الجوبي", reply)
        self.assertIn("السخان", reply)
        self.assertIn("جوبي أصفر", reply)  # اقتراح اختياري
        self.assertIn("https://wa.me/", reply)
        budget_check = idx.get_direct_guard_reply("بكام حوض سمك كامل؟", items)
        self.assertTrue(budget_check)
        self.assertNotIn("تجهيزة مقترحة", budget_check)

        with mock.patch.object(
            idx, "SHEET_CSV_URL", "https://example.test/inventory.csv"
        ), mock.patch.object(
            idx, "refresh_inventory_cache", lambda *a, **k: None
        ), mock.patch.object(idx, "groq_client", None), mock.patch.object(
            idx, "gemini_client", None
        ), mock.patch.object(
            idx, "ORDER_WEBHOOK_URL", ""
        ), mock.patch.dict(
            idx.INVENTORY_CACHE,
            {"items": items, "updated_at": 0},
            clear=False,
        ):
            diag = idx.run_self_diagnostics()
        self.assertIn("منتج جديد غامض", diag)

        wb = _load_entrypoint("test_render_setup_mod", "whatsapp_bot.py")
        with mock.patch.object(
            wb, "get_inventory_snapshot", lambda *a, **k: (items, None)
        ):
            render_reply = wb._get_direct_guard_reply(query, None)
            self.assertIn("تجهيزة مقترحة لحوض الجوبي", render_reply)
            self.assertIn("السخان", render_reply)
            render_lookup = wb._get_direct_guard_reply(
                "بكام حوض سمك كامل؟", None
            )
            self.assertTrue(render_lookup)
            self.assertNotIn("تجهيزة مقترحة", render_lookup)
            self.assertIsNone(wb._get_direct_guard_reply(query, b"img"))
        with mock.patch.object(
            wb, "SHEET_CSV_URL", "https://example.test/inventory.csv"
        ), mock.patch.object(
            wb, "refresh_inventory_cache", lambda *a, **k: None
        ), mock.patch.object(
            wb, "GROQ_API_KEY", ""
        ), mock.patch.object(
            wb, "GEMINI_API_KEY", ""
        ), mock.patch.object(
            wb, "ORDER_WEBHOOK_URL", ""
        ), mock.patch.dict(
            wb.INVENTORY_CACHE,
            {"items": items, "updated_at": 0},
            clear=False,
        ):
            render_diag = wb.run_self_diagnostics()
        self.assertIn("منتج جديد غامض", render_diag)

        app_src = (ROOT / "app.py").read_text(encoding="utf-8")
        for needle in (
            "build_setup_guard",
            "setup_item_ids",
            "➕ أضف التجهيزة إلى السلة",
            "_add_setup_items_to_cart",
        ):
            self.assertIn(needle, app_src)

        # اختبار واجهة Streamlit فعلياً: توليد التجهيزة ثم إضافتها للسلة.
        from streamlit.testing.v1 import AppTest

        csv_text = (
            "المنتج,القسم,السعر,التوفر,ملاحظات,مواصفات الغلاف,أسماء بديلة\n"
            "حوض سمك زجاج 40 سم,لوازم أسماك الزينة والمعدات,450,متوفر,,40×25×30 سم,\n"
            "فلتر داخلي هادئ,لوازم أسماك الزينة والمعدات,180,متوفر,,,\n"
            "سخان غاطس 50 واط,لوازم أسماك الزينة والمعدات,150,متوفر,,,\n"
            "جرش أحواض,لوازم أسماك الزينة والمعدات,60,متوفر,,,\n"
            "مزيل كلور,لوازم أسماك الزينة والمعدات,70,متوفر,,,\n"
            "طعام أسماك,طعام,50,متوفر,,للأسماك,\n"
            "ديكور سفينة,لوازم أسماك الزينة والمعدات,90,متوفر,,,\n"
            "جوبي أصفر,أسماك وكائنات حية,25,متوفر,,,\n"
        )

        class _Resp:
            def __init__(self, body):
                self.body = body.encode("utf-8")

            def read(self, *args):
                return self.body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        env = {
            "GROQ_API_KEY": "",
            "GEMINI_API_KEY": "",
            "SHEET_CSV_URL": "https://example.test/sheet-setup-builder.csv",
            "ORDER_WEBHOOK_URL": "",
            "UPSTASH_REDIS_REST_URL": "",
            "UPSTASH_REDIS_REST_TOKEN": "",
        }
        with mock.patch.dict(os.environ, env), mock.patch(
            "urllib.request.urlopen", return_value=_Resp(csv_text)
        ):
            at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
            at.run()
            self.assertFalse([str(e.value) for e in at.exception])
            at.chat_input[0].set_value(query).run()
            self.assertFalse([str(e.value) for e in at.exception])
            assistant = at.session_state.messages[-1]
            self.assertIn("تجهيزة مقترحة", assistant["content"])
            setup_ids = assistant.get("setup_item_ids") or []
            self.assertTrue(setup_ids)
            # الأسماك الحية لا تُضاف تلقائياً إلى السلة.
            self.assertNotIn("item_7", setup_ids)
            setup_btn = next(
                b
                for b in at.button
                if b.label == "➕ أضف التجهيزة إلى السلة"
            )
            setup_btn.click().run()
            self.assertFalse([str(e.value) for e in at.exception])
            cart = at.session_state.cart
            for item_id in setup_ids:
                self.assertGreaterEqual(cart.get(item_id, 0), 1, item_id)


    def test_missing_role_unavailable_items_are_listed_and_availability_note(self):
        items = make_setup_items()
        heater_items = [it for it in items if "سخان" in it["product"]]
        for it in heater_items:
            it["available"] = False
        plan = sb.build_setup_plan(items, "حوض كامل للفيتا بميزانية 1500")
        self.assertIn("heater", plan.missing_roles)
        self.assertEqual(
            len(plan.missing_role_unavailable.get("heater", [])), len(heater_items)
        )
        for it in heater_items:
            self.assertIn(it, plan.missing_role_unavailable["heater"])
        reply = sb.format_setup_reply(plan, shop_url="0100000000")
        self.assertIn("غير متوفر حالياً", reply)
        for it in heater_items:
            self.assertIn(it["product"], reply)
        self.assertIn(
            "✅ التوفر: جميع الأصناف المختارة متوفرة حالياً.", reply
        )





class CareCompanionTests(unittest.TestCase):
    def test_parse_care_request_only_for_care_intent(self):
        req = cc.parse_care_request("عايز رعاية حوض سمك")
        self.assertIsNotNone(req)
        self.assertEqual(req.mode, "create")
        self.assertEqual(req.entity, "fish")
        show = cc.parse_care_request("كشف رفيق الرعاية")
        self.assertEqual(show.mode, "show")
        self.assertIsNone(cc.parse_care_request("ما هي أساسيات رعاية السمك"))
        self.assertIsNone(cc.parse_care_request("أحصى رعاية السمك"))
        self.assertIsNone(cc.parse_care_request("بكام حوض سمك؟"))
        missing = cc.parse_care_request("عايز رعاية")
        self.assertIsNone(missing)
        purchased = cc.parse_care_request("اشتريت طعام عايز رعاية")
        self.assertIsNotNone(purchased)
        self.assertTrue(purchased.needs_more_info)

    def test_plan_tasks_and_due_tasks(self):
        req = cc.parse_care_request("عايز رعاية حوض سمك")
        self.assertEqual(req.entity, "fish")
        plan = cc.build_care_plan(req)
        all_texts = " ".join(t.text for t in plan.tasks)
        self.assertIn("تغيير جزء من الماء 20–30% أسبوعياً", all_texts)
        self.assertIn("لا تُضف الأسماك قبل اكتمال دورة المياه", all_texts)
        due = cc.plan_due_tasks(plan)
        self.assertEqual([t.day for t in due], [0, 0])
        due_only_reply = cc.format_care_plan_reply(plan, due_only=True)
        self.assertNotIn("تغيير جزء من الماء", due_only_reply)
        self.assertIn("تُعرض المهام المستحقة اعتباراً من اليوم فقط", due_only_reply)

        bird_req = cc.parse_care_request("عايز رعاية للكناري")
        self.assertEqual(bird_req.entity, "bird")
        bird_plan = cc.build_care_plan(bird_req)
        bird_texts = " ".join(t.text for t in bird_plan.tasks)
        self.assertIn("10–12 ساعة نوم هادئة", bird_texts)

    def test_care_plan_includes_availability_note(self):
        items = make_setup_items()
        reply, _plan = cc.build_care_reply(items, "عايز رعاية للجوبي")
        self.assertIn("توفر المعدات من المخزون:", reply)
        self.assertIn("الحوض: متوفر", reply)
        self.assertIn("السخان: متوفر", reply)
        no_filter = [it for it in items if not it["product"].startswith("فلتر")]
        reply2, _plan2 = cc.build_care_reply(no_filter, "عايز رعاية للجوبي")
        self.assertIn("الفلتر: غير متوفر حالياً", reply2)

    def test_find_last_create_request_and_show_mode(self):
        history = [
            {"role": "user", "content": "اشتريت حوض سمك جديد، عايز رعاية"},
            {"role": "assistant", "content": "هذا رفيق الرعاية"},
            {"role": "user", "content": "كشف رفيق الرعاية"},
        ]
        base = cc.find_last_create_request(history)
        self.assertIsNotNone(base)
        self.assertEqual(base.entity, "fish")
        reply, plan = cc.build_care_reply([], "كشف رفيق الرعاية", history=history)
        self.assertIsNotNone(reply)
        self.assertIn("رفيق الرعاية بعد الشراء", reply)
        self.assertIn("بدء البرنامج", reply)
        due_reply, _ = cc.build_care_reply(
            [], "كشف التذكيرات اليوم", history=history
        )
        self.assertIsNotNone(due_reply)
        self.assertIn("تُعرض المهام المستحقة اعتباراً من اليوم فقط", due_reply)
        # بلا طلب إنشاء سابق: طلب الرعاية يعرض ما هو مطلوب لتحديد النوع.
        empty_show = cc.build_care_reply([], "كشف رفيق الرعاية", history=[])
        self.assertIsNotNone(empty_show[0])
        self.assertIn("نوع الكائن", empty_show[0])

    def test_shared_core_care_guard_and_boundaries(self):
        items = make_setup_items()
        reply = sc.build_care_guard_reply(
            items, "201063512728", "عايز رعاية للجوبي"
        )
        self.assertIn("رفيق الرعاية بعد الشراء", reply)
        self.assertIn("الجوبي", reply)
        self.assertIsNone(
            sc.build_care_guard_reply(
                items, "201063512728", "ما هي أساسيات رعاية السمك"
            )
        )
        self.assertIsNone(
            sc.build_care_guard_reply(items, "201063512728", "بكام حوض سمك؟")
        )

    def test_entrypoints_care_guard_and_regular_queries_unchanged(self):
        items = make_setup_items()
        idx = _load_entrypoint("test_vercel_care_mod", "bot/api/index.py")
        care_reply = idx.get_direct_guard_reply("عايز رعاية للجوبي", items)
        self.assertIsNotNone(care_reply)
        self.assertIn("رفيق الرعاية", care_reply)
        budget_check = idx.get_direct_guard_reply("بكام حوض سمك كامل؟", items)
        self.assertIsNotNone(budget_check)
        self.assertNotIn("رفيق الرعاية", budget_check)

        wb = _load_entrypoint("test_render_care_mod", "whatsapp_bot.py")
        render_care = wb._get_direct_guard_reply("عايز رعاية للجوبي", None)
        self.assertIsNotNone(render_care)
        self.assertIn("رفيق الرعاية", render_care)

        app_src = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("build_care_guard", app_src)

    def test_streamlit_care_guard_reply(self):
        env = {
            "GROQ_API_KEY": "",
            "GEMINI_API_KEY": "",
            "SHEET_CSV_URL": "",
            "ORDER_WEBHOOK_URL": "",
            "UPSTASH_REDIS_REST_URL": "",
            "UPSTASH_REDIS_REST_TOKEN": "",
        }
        with mock.patch.dict(os.environ, env):
            from streamlit.testing.v1 import AppTest

            at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
            at.run()
            self.assertFalse([str(e.value) for e in at.exception])
            at.chat_input[0].set_value("عايز رعاية للجوبي").run()
            self.assertFalse([str(e.value) for e in at.exception])
            messages = at.session_state.messages
            self.assertEqual(len(messages), 2)
            self.assertIn("رفيق الرعاية بعد الشراء", messages[-1]["content"])


class EntryPointSmokeTests(unittest.TestCase):
    def test_entrypoints_compile(self):
        paths = [
            ROOT / "app.py",
            ROOT / "whatsapp_bot.py",
            ROOT / "bot" / "api" / "index.py",
            BOT_DIR / "shared_core.py",
            BOT_DIR / "catalog_scope.py",
            BOT_DIR / "setup_builder.py",
            BOT_DIR / "care_companion.py",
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
            "build_scoped_catalog_reply",
            "build_care_guard",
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
                "build_scoped_catalog_reply",
                "build_care_guard_reply",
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

    def test_app_gemini_fallback_is_outside_groq_block(self):
        app_src = (ROOT / "app.py").read_text(encoding="utf-8")
        lines = app_src.splitlines()
        groq_idx = next(
            i for i, line in enumerate(lines) if line.strip() == "if groq_client:"
        )
        gemini_idx = next(
            i
            for i, line in enumerate(lines)
            if "if not success and gemini_client:" in line
        )

        def indent(line):
            return len(line) - len(line.lstrip(" "))

        self.assertEqual(indent(lines[gemini_idx]), indent(lines[groq_idx]))
        self.assertGreater(gemini_idx, groq_idx)
        for needle in (
            "_GEMINI_FALLBACK_MODELS",
            "gemini-3.5-flash-lite",
            "gemini-3.8-flash",
            "gemini-3.6-flash",
            "safe_error_summary",
            "build_prompt_inventory_text",
            "select_recent_messages",
            "build_conversation_context",
        ):
            self.assertIn(needle, app_src)

    def test_streamlit_app_remembers_8_turns_and_falls_back_to_gemini(self):
        from streamlit.testing.v1 import AppTest
        import google.genai as genai

        class _Chunk:
            def __init__(self, text):
                self.text = text

        class _FakeModels:
            def __init__(self):
                self.calls = []

            def generate_content_stream(self, **kwargs):
                self.calls.append(kwargs)
                return iter([_Chunk("رد تجريبي من Gemini.")])

        class _FakeClient:
            instances = []

            def __init__(self, api_key=None):
                self.models = _FakeModels()
                _FakeClient.instances.append(self)

        questions = [
            "عندي حوض 60 لتر فيه سمك جوبي، إزاي أظبط درجة الحرارة؟",
            "وإيه أفضل نوع فلتر للحوض ده؟",
            "كل قد إيه أعمل تغيير للمية؟",
            "السمك عندي بيخرم أنفه، إيه السبب؟",
            "طب أعمل إيه عشان أعالج المشكلة دي في البيت؟",
            "وإيه أعراض داء النقط البيضاء؟",
            "إيه أفضل سمك لحوض صغير؟",
            "وإزاي أمنع الأمونيا ترتفع تاني؟",
        ]
        _FakeClient.instances = []
        with mock.patch.dict(
            os.environ,
            {
                "GROQ_API_KEY": "",
                "GEMINI_API_KEY": "fake-gemini-key",
                "UPSTASH_REDIS_REST_URL": "",
                "UPSTASH_REDIS_REST_TOKEN": "",
            },
        ), mock.patch.object(genai, "Client", _FakeClient):
            at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
            at.run()
            self.assertFalse([str(e.value) for e in at.exception])
            for question in questions:
                at.chat_input[0].set_value(question).run()
                self.assertFalse([str(e.value) for e in at.exception])

        messages = at.session_state.messages
        self.assertEqual(len(messages), 16)
        self.assertEqual(messages[0]["content"], questions[0])
        self.assertEqual(messages[-1]["content"], "رد تجريبي من Gemini.")

        last_call = _FakeClient.instances[-1].models.calls[-1]
        self.assertEqual(last_call["model"], "gemini-3.5-flash-lite")
        contents = last_call["contents"]
        self.assertEqual(len(contents), 15)
        self.assertIn(questions[0], contents[0].parts[0].text)
        self.assertIn(questions[-1], contents[-1].parts[0].text)
        system_instruction = last_call["config"].system_instruction
        self.assertIn("سياق المحادثة السابقة", system_instruction)
        self.assertIn("النقط البيضاء", system_instruction)
        self.assertIn("لا توجد قائمة أسعار ومخزون محدثة", system_instruction)
        self.assertLess(len(system_instruction), 15000)

    def test_streamlit_chat_persistence_is_optional_via_query_params_and_upstash(self):
        from streamlit.testing.v1 import AppTest

        class _FakeStore:
            shared = {}
            instances = []
            get_keys = []

            def __init__(self, url="", token="", **kwargs):
                self.url = url
                self.token = token
                self.backend = "upstash"
                _FakeStore.instances.append(self)

            def get_history(self, key, limit=None):
                _FakeStore.get_keys.append(key)
                items = list(_FakeStore.shared.get(key, []))
                if limit is not None:
                    items = items[-int(limit):]
                return [dict(m) for m in items]

            def append_exchange(self, key, user_content, assistant_content=None):
                items = _FakeStore.shared.setdefault(key, [])
                items.append({"role": "user", "content": str(user_content)})
                if assistant_content is not None and str(assistant_content).strip():
                    items.append(
                        {"role": "assistant", "content": str(assistant_content)}
                    )
                del items[:-cs.DEFAULT_MAX_MESSAGES]

        base_env = {
            "GROQ_API_KEY": "",
            "GEMINI_API_KEY": "",
            "SHEET_CSV_URL": "",
            "ORDER_WEBHOOK_URL": "",
            "UPSTASH_REDIS_REST_URL": "https://fake-upstash.example",
            "UPSTASH_REDIS_REST_TOKEN": "fake-upstash-token",
        }

        with mock.patch.dict(os.environ, base_env), mock.patch.object(
            cs, "ConversationStore", _FakeStore
        ):
            # أول زيارة: يُنشأ رمز ?chat= عشوائي وتُحفظ الرسائل نصياً في Upstash.
            at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
            at.run()
            self.assertFalse([str(e.value) for e in at.exception])
            token = at.query_params.get("chat", "")
            self.assertRegex(token, r"^[A-Za-z0-9_-]{16,64}$")
            self.assertEqual(at.session_state.messages, [])
            self.assertEqual(_FakeStore.instances[-1].url, "https://fake-upstash.example")
            self.assertEqual(_FakeStore.instances[-1].token, "fake-upstash-token")

            at.chat_input[0].set_value("سؤال أول عن سمكة الجوبي").run()
            self.assertFalse([str(e.value) for e in at.exception])
            self.assertEqual(len(at.session_state.messages), 2)
            key = cs.make_chat_key("app", token)
            stored = _FakeStore.shared[key]
            self.assertEqual(len(stored), 2)
            self.assertEqual(
                stored[0],
                {"role": "user", "content": "سؤال أول عن سمكة الجوبي"},
            )
            self.assertEqual(stored[1]["role"], "assistant")
            self.assertIsInstance(stored[1]["content"], str)

            # إعادة فتح نفس الرابط في جلسة جديدة تستعيد النصوص وتكمل المحادثة.
            at2 = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
            at2.query_params["chat"] = token
            at2.run()
            self.assertFalse([str(e.value) for e in at2.exception])
            self.assertEqual(at2.query_params.get("chat"), token)
            self.assertEqual(
                [m["content"] for m in at2.session_state.messages],
                [m["content"] for m in stored],
            )
            at2.chat_input[0].set_value("وكم سعره؟").run()
            self.assertEqual(len(_FakeStore.shared[key]), 4)
            self.assertEqual(
                _FakeStore.shared[key][-2]["content"], "وكم سعره؟"
            )
            self.assertIn("assistant", _FakeStore.shared[key][-1]["role"])

            # «محادثة جديدة» تبدأ رمزاً جديداً وتحفظ الرسائل الجديدة منفصلة.
            at2.button(key="new_conversation_button").click().run()
            self.assertFalse([str(e.value) for e in at2.exception])
            new_token = at2.query_params.get("chat", "")
            self.assertRegex(new_token, r"^[A-Za-z0-9_-]{16,64}$")
            self.assertNotEqual(new_token, token)
            self.assertEqual(at2.session_state.messages, [])
            at2.chat_input[0].set_value("سؤال في محادثة جديدة").run()
            new_key = cs.make_chat_key("app", new_token)
            self.assertEqual(len(_FakeStore.shared[new_key]), 2)
            self.assertEqual(len(_FakeStore.shared[key]), 4)

            # رمز غير صالح في الرابط لا يُستخدم وبدلاً منه يُولَّد رمز سليم.
            _FakeStore.get_keys = []
            at3 = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
            at3.query_params["chat"] = "../../bad token!"
            at3.run()
            self.assertFalse([str(e.value) for e in at3.exception])
            clean_token = at3.query_params.get("chat", "")
            self.assertRegex(clean_token, r"^[A-Za-z0-9_-]{16,64}$")
            self.assertNotEqual(clean_token, "../../bad token!")
            self.assertEqual(
                _FakeStore.get_keys, [cs.make_chat_key("app", clean_token)]
            )

        # عند غياب مفاتيح Upstash: لا يُضاف ?chat= ولا يُنشأ أي مخزن.
        _FakeStore.instances = []
        disabled_env = {
            **base_env,
            "UPSTASH_REDIS_REST_URL": "",
            "UPSTASH_REDIS_REST_TOKEN": "",
        }
        with mock.patch.dict(os.environ, disabled_env), mock.patch.object(
            cs, "ConversationStore", _FakeStore
        ):
            at4 = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
            at4.run()
            self.assertFalse([str(e.value) for e in at4.exception])
            self.assertNotIn("chat", at4.query_params)
            self.assertEqual(_FakeStore.instances, [])
            at4.chat_input[0].set_value("سؤال بدون حفظ خارجي").run()
            self.assertEqual(len(at4.session_state.messages), 2)
            self.assertNotIn("chat", at4.query_params)

    def test_whatsapp_entrypoints_use_expanded_context_and_safe_logging(self):
        for rel in ("whatsapp_bot.py", "bot/api/index.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            for needle in (
                "build_prompt_inventory_text",
                "select_recent_messages",
                "build_conversation_context",
                "safe_error_summary",
                "DEFAULT_MAX_MESSAGES",
                "DEFAULT_MODEL_HISTORY_MESSAGES",
                "INVENTORY_PROMPT_MAX_CHARS",
            ):
                self.assertIn(needle, src, f"{rel}: {needle}")
            self.assertNotIn("limit=10", src, rel)
            self.assertNotIn("max_chars=7500", src, rel)


class _FakeGenaiPart:
    def __init__(self, kind, **kwargs):
        self.kind = kind
        self.kwargs = kwargs

    @classmethod
    def from_text(cls, text):
        return cls("text", text=text)

    @classmethod
    def from_bytes(cls, data, mime_type):
        return cls("bytes", data=data, mime_type=mime_type)


class _FakeGenaiConfig:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class _FakeGenaiContent:
    def __init__(self, role=None, parts=None):
        self.role = role
        self.parts = parts or []


class _RecordingGeminiModels:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append(
            {"model": model, "contents": contents, "config": config}
        )
        response = self.responses.get(model)
        if isinstance(response, Exception):
            raise response
        return _FakeGeminiResponse(response)


class _FakeWebhookResponse:
    def __init__(self, body):
        self._body = body.encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ProductInfoDraftTests(unittest.TestCase):
    @staticmethod
    def _fake_genai_types():
        return types.SimpleNamespace(
            Part=_FakeGenaiPart,
            GenerateContentConfig=_FakeGenaiConfig,
            Content=_FakeGenaiContent,
        )

    def test_parse_product_info_caption_detection(self):
        self.assertEqual(ic.parse_product_info_caption(""), (False, ""))
        self.assertEqual(ic.parse_product_info_caption("فاتورة"), (False, ""))
        self.assertEqual(ic.parse_product_info_caption("تشخيص سمكة"), (False, ""))
        self.assertEqual(
            ic.parse_product_info_caption("منتج نيو لايف سبكترا 100 مل"),
            (True, "نيو لايف سبكترا 100 مل"),
        )
        self.assertEqual(
            ic.parse_product_info_caption("معلومات منتج: سخان حوض 100 واط"),
            (True, "سخان حوض 100 واط"),
        )
        self.assertEqual(
            ic.parse_product_info_caption("بيانات منتج سخان"),
            (True, "سخان"),
        )

    def test_parse_product_info_image_extracts_label_fields_only(self):
        payload = json.dumps(
            {
                "product_name_on_label": "NEW LIFE SPECTRA 100ML",
                "specs": "100 مل",
                "features": ["أقراص متوسطة", "تطفو ببطء"],
                "benefits": "",
                "suitable_for": "أسماك الزينة",
                "limits": "لا تتجاوز الجرعة اليومية",
                "not_shown": [
                    "الفوائد الغذائية الدقيقة",
                    "الفوائد الغذائية الدقيقة",
                    "السعر",
                ],
            },
            ensure_ascii=False,
        )
        models = _RecordingGeminiModels(
            {
                "gemini-bad": RuntimeError("temporary failure"),
                "gemini-good": payload,
            }
        )
        client = types.SimpleNamespace(models=models)
        with mock.patch.object(ic, "genai_types", self._fake_genai_types()):
            info, err = ic.parse_product_info_image(
                b"img-bytes",
                "image/png",
                product_hint="نيو لايف سبكترا",
                gemini_client=client,
                vision_models=("gemini-bad", "gemini-good"),
                total_budget=10.0,
                per_model_timeout=2.0,
            )

        self.assertIsNone(err)
        self.assertIsNotNone(info)
        self.assertEqual(info["product_name_on_label"], "NEW LIFE SPECTRA 100ML")
        self.assertEqual(info["specs"], "100 مل")
        self.assertEqual(info["features"], "أقراص متوسطة، تطفو ببطء")
        self.assertEqual(info["benefits"], "")
        self.assertEqual(info["suitable_for"], "أسماك الزينة")
        self.assertEqual(info["limits"], "لا تتجاوز الجرعة اليومية")
        self.assertEqual(info["review_status"], "قيد المراجعة")
        self.assertIn("ملصق العبوة", info["info_source"])
        self.assertEqual(info["product_hint"], "نيو لايف سبكترا")
        self.assertEqual(
            info["not_shown"], ["الفوائد الغذائية الدقيقة", "السعر"]
        )
        self.assertEqual(
            [call["model"] for call in models.calls],
            ["gemini-bad", "gemini-good"],
        )
        prompt_text = models.calls[0]["contents"][0].parts[0].kwargs["text"]
        self.assertIn("نيو لايف سبكترا", prompt_text)
        self.assertIn("لا تستنتج", prompt_text)
        img_part = models.calls[0]["contents"][0].parts[1]
        self.assertEqual(img_part.kwargs["data"], b"img-bytes")
        self.assertEqual(img_part.kwargs["mime_type"], "image/png")

    def test_forward_product_info_draft_payload_and_response(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["timeout"] = timeout
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeWebhookResponse(
                json.dumps(
                    {
                        "status": "success",
                        "matched_product": "نيو لايف سبكترا 100 مل",
                        "updated_fields": [
                            "مميزات",
                            "فوائد",
                            "حالة المراجعة",
                        ],
                        "sheet": "المخزون",
                        "message": "تم حفظ مسودة معلومات المنتج.",
                    },
                    ensure_ascii=False,
                )
            )

        info = {
            "product_name_on_label": "NEW LIFE SPECTRA 100ML",
            "specs": "100 مل",
            "features": "أقراص متوسطة",
            "review_status": "معتمد",
            "info_source": "",
        }
        with mock.patch.object(ic, "urlopen", side_effect=fake_urlopen):
            result = ic.forward_product_info_draft(
                info,
                b"raw-image",
                "image/jpeg",
                product_hint="نيو لايف سبكترا 100 مل",
                webhook_url="https://example.test/exec",
                timeout=7,
            )

        self.assertTrue(result["ok"])
        self.assertEqual(result["matched_product"], "نيو لايف سبكترا 100 مل")
        self.assertEqual(
            result["updated_fields"], ["مميزات", "فوائد", "حالة المراجعة"]
        )
        self.assertEqual(captured["url"], "https://example.test/exec")
        self.assertEqual(captured["timeout"], 7.0)
        payload = captured["body"]
        self.assertEqual(payload["type"], "product_info_draft")
        self.assertEqual(payload["product_hint"], "نيو لايف سبكترا 100 مل")
        self.assertEqual(payload["image_mime"], "image/jpeg")
        self.assertEqual(
            payload["image_base64"],
            base64.b64encode(b"raw-image").decode("utf-8"),
        )
        self.assertEqual(payload["info"]["review_status"], "قيد المراجعة")
        self.assertIn("ملصق العبوة", payload["info"]["info_source"])
        self.assertEqual(payload["info"]["features"], "أقراص متوسطة")

    def test_forward_product_info_draft_requires_url_and_reports_errors(self):
        missing = ic.forward_product_info_draft(
            {"features": "x"}, product_hint="منتج", webhook_url=""
        )
        self.assertFalse(missing["ok"])
        self.assertIn("ORDER_WEBHOOK_URL", missing["message"])

        with mock.patch.object(
            ic, "urlopen", side_effect=RuntimeError("connection refused")
        ):
            failed = ic.forward_product_info_draft(
                {"features": "x"},
                product_hint="منتج",
                webhook_url="https://example.test/exec",
            )
        self.assertFalse(failed["ok"])
        self.assertIn("connection refused", failed["message"])

    def test_handle_product_info_draft_end_to_end(self):
        payload = json.dumps(
            {
                "product_name_on_label": "NEW LIFE SPECTRA 100ML",
                "specs": "100 مل",
                "features": "أقراص متوسطة تطفو ببطء",
                "benefits": "",
                "suitable_for": "أسماك الزينة",
                "limits": "",
                "not_shown": ["الفوائد الغذائية الدقيقة"],
            },
            ensure_ascii=False,
        )
        models = _RecordingGeminiModels({"gemini-good": payload})
        client = types.SimpleNamespace(models=models)
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeWebhookResponse(
                json.dumps(
                    {
                        "status": "success",
                        "matched_product": "نيو لايف سبكترا 100 مل",
                        "updated_fields": ["مميزات", "حالة المراجعة"],
                        "sheet": "المخزون",
                    },
                    ensure_ascii=False,
                )
            )

        with mock.patch.object(
            ic, "genai_types", self._fake_genai_types()
        ), mock.patch.object(ic, "urlopen", side_effect=fake_urlopen):
            result = ic.handle_product_info_draft(
                b"img",
                "image/jpeg",
                product_hint="نيو لايف سبكترا 100 مل",
                gemini_client=client,
                webhook_url="https://example.test/exec",
                vision_models=("gemini-good",),
            )

        self.assertTrue(result["ok"])
        self.assertEqual(result["stage"], "forward")
        self.assertIn("مسودة معلومات المنتج من الصورة", result["reply"])
        self.assertIn("قيد المراجعة", result["reply"])
        self.assertIn("نيو لايف سبكترا 100 مل", result["reply"])
        self.assertIn("لم يظهر على العبوة", result["reply"])
        self.assertEqual(captured["body"]["type"], "product_info_draft")
        self.assertEqual(
            captured["body"]["info"]["review_status"], "قيد المراجعة"
        )

    def test_handle_product_info_draft_skips_sheet_when_label_empty(self):
        payload = json.dumps(
            {
                "product_name_on_label": "",
                "specs": "",
                "features": "",
                "benefits": "",
                "suitable_for": "",
                "limits": "",
                "not_shown": ["كل شيء غير واضح"],
            },
            ensure_ascii=False,
        )
        models = _RecordingGeminiModels({"gemini-good": payload})
        client = types.SimpleNamespace(models=models)
        with mock.patch.object(
            ic, "genai_types", self._fake_genai_types()
        ), mock.patch.object(ic, "urlopen") as mock_urlopen:
            result = ic.handle_product_info_draft(
                b"img",
                "image/jpeg",
                product_hint="سخان",
                gemini_client=client,
                webhook_url="https://example.test/exec",
                vision_models=("gemini-good",),
            )

        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "parse")
        self.assertFalse(mock_urlopen.called)
        self.assertIn("لم يُعدَّل تبويب المخزون", result["reply"])

    def test_product_info_templates_and_entrypoints_wired(self):
        inv_src = (
            ROOT / "templates" / "build_inventory_sheet.gs"
        ).read_text(encoding="utf-8")
        for needle in (
            "PRODUCT_INFO_COLUMNS",
            "'مميزات'",
            "'فوائد'",
            "'يناسب'",
            "'حدود وتنبيهات'",
            "'مصدر المعلومات'",
            "'حالة المراجعة'",
            "'تاريخ المراجعة'",
            "لا تخمين ولا منتديات",
            "presentHeaders[colDef.header]",
        ):
            self.assertIn(needle, inv_src, needle)
        self.assertIn("function updateInventoryCategories", inv_src)

        pi_src = (
            ROOT / "templates" / "purchase_invoices_sheet.gs"
        ).read_text(encoding="utf-8")
        for needle in (
            "type === 'product_info_draft'",
            "function handleProductInfoDraft_",
            "function piEnsureInventoryInfoColumns_",
            "function piNormArabicKey_",
            "'قيد المراجعة'",
            "updated_fields",
            "updated_fields: updated",
        ):
            self.assertIn(needle, pi_src, needle)

        for rel in ("whatsapp_bot.py", "bot/api/index.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            for needle in (
                "parse_product_info_caption",
                "handle_product_info_draft",
                "PRODUCT_INFO_PROCESSING_ERROR",
            ):
                self.assertIn(needle, src, f"{rel}: {needle}")


if __name__ == "__main__":
    unittest.main()
