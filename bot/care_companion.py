"""رفيق الرعاية بعد الشراء (post-purchase care companion).

وحدة حتمية (بدون استدعاء نموذج لغوي ولا مكتبات جديدة) تُحدد طلب رفيق
الرعاية/جدول الرعاية/التذكيرات بعد شراء كائن حي (أسماك زينة في حوض
سمك، طيور زينة، قطط/كلاب/سلاحف، أو مستلزمات) وتولّد خطة رعاية زمنية
مبنية على المرجع الموثوق (قواعد الرعاية في ``bot/knowledge``).

- لا تختطف هذه الوحدة أسئلة التوفر/السعر أو الرعاية العامة (مثل
  «ما هي أساسيات رعاية السمك» أو «أحصى رعاية السمك»): الطلب يجب أن
  يحتوي على دلالة رفيق الرعاية/الجدول/التذكير **و** فعل طلب/شراء.
- تُستخدم لتخزين/متابعة الخطة عبر سجل المحادثة (ConversationStore) بتعيد
  بناء الخطة من رسالة الشراء/الطلب المسجلة في السجل.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from shared_core import DEFAULT_SHOP_WHATSAPP, normalize_arabic

# ==========================================
# كلمات الدلالة (مطابقة على النص المطبيّع)
# ==========================================

_CARE_INTENT_TERMS = (
    "رفيق", "رعايه", "رعاية", "عنايه", "خطة", "جدول", "تذكير", "تذكّر",
)
_ACTION_TERMS = (
    "عايز", "اغرض", "اعملي", "اريد", "كشف", "أظهر", "عرض", "متابعة",
)
_PURCHASE_TERMS = (
    "اشتري", "اشترى", "شري", "شراء", "بعت", "بعتنا", "أعادت شراء",
)
_SHOW_TERMS = ("كشف", "أظهر", "عرض", "متابعة")
_AFTER_PURCHASE_MARK = "بعد الشراء"

_BIRD_KIND_TERMS = ("بادجي", "بادجى", "بودجي", "كوكتيل", "كناري", "روز")
_CAT_TERMS = ("قطط", "قطة")
_DOG_TERMS = ("كلاب",)
_TURTLE_TERMS = ("سلاحف",)
_TANK_WORDS = ("حوض", "احواض", "اكواريوم", "اكوابريوم", "تانك")

# ==========================================
# طلب الرعاية
# ==========================================

@dataclass
class CareRequest:
    query: str
    mode: str  # "create" أو "show"
    entity: Optional[str] = None
    kind_label: Optional[str] = None
    fish_key: Optional[str] = None
    start_offset: int = 0
    needs_more_info: bool = False


@dataclass(frozen=True)
class CareTask:
    day: int
    repeat: str  # "once" | "daily" | "weekly"
    text: str


@dataclass
class CarePlan:
    request: CareRequest
    tasks: List[CareTask]
    entity_label: str
    start_label: str
    availability: Optional[Dict[str, List[str]]] = None

    @property
    def all_tasks(self) -> List[CareTask]:
        return list(self.tasks)


def _norm_has(norm: str, phrase: str) -> bool:
    phrase_n = normalize_arabic(phrase)
    if not phrase_n:
        return False
    return phrase_n in norm


def _norm_has_any(norm: str, terms: Sequence[str]) -> bool:
    return any(_norm_has(norm, t) for t in terms)


def _extract_entity(norm: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """تحديد الكائن المرتبط بسؤال الرعاية (دون الاكتشاف عن أسماء جديدة)."""
    try:
        import setup_builder as sb
        rule = sb._match_fish_rule(norm)
    except Exception:
        rule = None
    if rule is not None:
        return ("fish", rule.label, rule.key)
    for term in _BIRD_KIND_TERMS:
        if _norm_has(norm, term):
            return ("bird", term, None)
    if _norm_has_any(norm, _CAT_TERMS):
        return ("cat", "القطط", None)
    if _norm_has_any(norm, _DOG_TERMS):
        return ("dog", "الكلاب", None)
    if _norm_has_any(norm, _TURTLE_TERMS):
        return ("turtle", "السلاحف", None)
    if _norm_has_any(norm, _TANK_WORDS):
        return ("fish", "الحوض/أسماك زينة", None)
    return (None, None, None)


def _parse_start_offset(norm: str) -> int:
    if _norm_has(norm, "امبارح") or _norm_has(norm, "اليوم") or _norm_has(norm, "دلوقتي"):
        return 0
    if _norm_has(norm, "غد"):
        return 1
    match = re.search(r"بعد\s+(\d+)\s*(يوم|يومين|أيام|أسابيع)", norm)
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return 0
    return 0


def parse_care_request(query: Any) -> Optional[CareRequest]:
    """إرجاع طلب رفيق الرعاية فقط إذا كانت الرسالة تخصه.

    لا تُختطف أسئلة الرعاية العامة أو أسئلة التوفر/السعر.
    """
    raw = str(query or "").strip()
    if not raw:
        return None
    norm = normalize_arabic(raw)
    if not norm:
        return None
    if not _norm_has_any(norm, _CARE_INTENT_TERMS):
        return None
    has_action = _norm_has_any(norm, _ACTION_TERMS) or _norm_has_any(
        norm, _PURCHASE_TERMS
    ) or _norm_has(norm, _AFTER_PURCHASE_MARK)
    if not has_action:
        return None

    mode = "show" if _norm_has_any(norm, _SHOW_TERMS) else "create"
    entity, kind_label, fish_key = _extract_entity(norm)
    if mode == "create" and entity is None:
        # «عايز رعاية» بلا نوع ولا ذكر شراء: ليست طلب رفيق الرعاية
        # لاختراق أسئلة الرعاية العامة/الجدول.
        has_purchase = _norm_has_any(norm, _PURCHASE_TERMS) or _norm_has(
            norm, _AFTER_PURCHASE_MARK
        )
        if not has_purchase:
            return None
    start_offset = _parse_start_offset(norm)
    needs_more = entity is None
    return CareRequest(
        query=raw,
        mode=mode,
        entity=entity,
        kind_label=kind_label,
        fish_key=fish_key,
        start_offset=start_offset,
        needs_more_info=needs_more,
    )


# ==========================================
# مهام الرعاية حسب الكائن
# ==========================================

_FISH_TASKS: Tuple[CareTask, ...] = (
    CareTask(
        0,
        "once",
        "تأهيل الحوض: شغّل الفلتر والسخان حسب نوع السمك، وعالج الكلور بمزيل مخصص، وجعل المياه صفية ومطابقة للحرارة.",
    ),
    CareTask(
        0,
        "once",
        "السمكة الجديدة إن وُجدت: انتقلها بخطوات التأقلم (إطفاء الإضاءة، كيس السمكة 15–20 دقيقة، ماء تدريجياً) ولات تُطعمها في يوم الإدخال.",
    ),
    CareTask(
        1,
        "once",
        "ابدأ مرات تدوير الفلتر المناسبة (حبس الشوائب والبكتيريا) وافحص مرات التدوير.",
    ),
    CareTask(
        1,
        "daily",
        "السمكة: أُعطِ كمية صغيرة تنهي خلال دقيقة (مرة إلى مرتين يومياً للبالغين).",
    ),
    CareTask(
        1,
        "weekly",
        "تغيير جزء من الماء 20–30% أسبوعياً بمعالج الماء مطابق للحرارة، مع شفط الفضلات من القاع.",
    ),
    CareTask(
        2,
        "once",
        "لا تُضف الأسماك قبل اكتمال دورة المياه (3–6 أسابيع)؛ إذا ارتفعت الأمونيا أو النيتريت: غيّر جزءاً من الماء، أوقف الطعام، وزد التهوية.",
    ),
    CareTask(
        7,
        "once",
        "نظّف الزجاج والأسطح بلطف دون فرك البكتيريا؛ تجنب الصابون والمعطرات المنزلية.",
    ),
    CareTask(
        7,
        "weekly",
        "تحقق من درجة الحرارة ومعدل السخان مع ترمومتر مستقل.",
    ),
)

_BIRD_TASKS: Tuple[CareTask, ...] = (
    CareTask(
        0,
        "once",
        "رتب القفص في مكان مناسب: مستطيل وعريض، بعيداً عن التيارات وشامبو والمطبخ.",
    ),
    CareTask(
        0,
        "once",
        "اجعل المجاثم أعواد خشبية طبيعية بأقطار مختلفة ولا تستخدم أعواد بلاستيكية أو أسلاك صدئة.",
    ),
    CareTask(
        0,
        "once",
        "تأكد من عدم استخدام أبخرة صوتية أو زجاج أو معطرات عند القفص.",
    ),
    CareTask(
        1,
        "daily",
        "نظّف قاع القفص ورق القفص والأطباق بعد الاستخدام.",
    ),
    CareTask(
        1,
        "daily",
        "وفّر ماء نظيف متجدد يومياً في وعاء نظيف.",
    ),
    CareTask(
        1,
        "daily",
        "احرص على 10–12 ساعة نوم هادئة (مع تغطية القفص بقطعة تسمح بالتهوية في المساء).",
    ),
    CareTask(
        7,
        "once",
        "نظّف الأدوات بماء ساخن ومنتج آمن ولا تستخدم معطرات قرب القفص.",
    ),
    CareTask(
        7,
        "once",
        "لا تستخدم أفوكادو وملح الزائد والكالسيوم الزائد كغذاء.",
    ),
)

_OTHER_PET_TASKS: Tuple[CareTask, ...] = (
    CareTask(
        0,
        "once",
        "رتب المكان المناسب للكائن (مكان هادئ، بعيداً عن التيارات وشامبو).",
    ),
    CareTask(
        1,
        "daily",
        "وفّر ماء نظيف متجدد يومياً وطعاماً صحيحاً حسب النوع (بدون أطعمة ممنوعة).",
    ),
    CareTask(
        7,
        "once",
        "نظّف البيئة/المكان حسب مرجع الرعاية الموثوق.",
    ),
)

_SUPPLIES_TASKS: Tuple[CareTask, ...] = (
    CareTask(
        0,
        "once",
        "تأكيد توفر الأصناف المشتراة في سلة/مخزون المحل بعد الشراء.",
    ),
    CareTask(
        1,
        "once",
        "لا تُضف أي صنف جديد للسلة أو التجهيزة دون تأكيد من الإدارة.",
    ),
)


def build_care_tasks(entity: Optional[str]) -> List[CareTask]:
    if entity == "fish":
        return list(_FISH_TASKS)
    if entity == "bird":
        return list(_BIRD_TASKS)
    if entity in ("cat", "dog", "turtle"):
        return list(_OTHER_PET_TASKS)
    if entity == "supplies":
        return list(_SUPPLIES_TASKS)
    return []


def _entity_label(entity: Optional[str], kind_label: Optional[str]) -> str:
    if kind_label:
        return kind_label
    return {
        "fish": "أسماك زينة في حوض",
        "bird": "طيور زينة",
        "cat": "القطط",
        "dog": "الكلاب",
        "turtle": "السلاحف",
        "supplies": "مستلزمات",
    }.get(entity or "", "مستلزمات")


def _offset_label(offset: int) -> str:
    if offset <= 0:
        return "اليوم"
    if offset == 1:
        return "غداً"
    return f"بعد يوم {offset}"


def build_care_plan(request: CareRequest) -> CarePlan:
    tasks = build_care_tasks(request.entity)
    entity_label = _entity_label(request.entity, request.kind_label)
    start_label = _offset_label(max(0, request.start_offset))
    return CarePlan(
        request=request,
        tasks=tasks,
        entity_label=entity_label,
        start_label=start_label,
    )


def plan_due_tasks(plan: CarePlan, cutoff: Optional[int] = None) -> List[CareTask]:
    """المهام المستحقة اعتباراً من اليوم (يوم 0 بالنسبة لبداية البرنامج)."""
    if cutoff is None:
        cutoff = max(0, plan.request.start_offset)
    return [t for t in plan.tasks if t.day <= cutoff]


def find_last_create_request(history: Any) -> Optional[CareRequest]:
    """إيجاد آخر طلب إنشاء (وضع create) في رسائل السجل."""
    if not history:
        return None
    messages = list(history)
    for msg in reversed(messages):
        text = ""
        if isinstance(msg, dict):
            text = str(msg.get("content") or "").strip()
        elif isinstance(msg, str):
            text = msg.strip()
        if not text:
            continue
        req = parse_care_request(text)
        if req is not None and req.mode == "create":
            return req
    return None


def _role_label_from_setup(role: str) -> str:
    try:
        import setup_builder as sb
        return sb.ROLE_LABELS.get(role, role)
    except Exception:
        return role


def _required_care_roles(
    entity: Optional[str],
    fish_key: Optional[str] = None,
) -> List[str]:
    if entity != "fish":
        return []
    try:
        import setup_builder as sb
        roles = {"tank", "filter", "substrate", "conditioner", "food"}
        rule = sb.FISH_RULES_BY_KEY.get(fish_key or "")
        if rule is not None and rule.tropical:
            roles.add("heater")
        return sorted(roles)
    except Exception:
        return []


def _inventory_role_products(items: Sequence[Any]) -> Dict[str, List[str]]:
    """توفر الأدوار (كأسماء المنتجات) في المخزون الفعلي."""
    try:
        import setup_builder as sb
        import catalog_scope
        valid = [
            it for it in (items or [])
            if isinstance(it, dict) and str(it.get("product") or "").strip()
        ]
        profile_getter = catalog_scope.get_item_profile
        candidates, _extras = sb._build_role_candidates(valid, profile_getter)
    except Exception:
        return {}
    return {
        role: sorted({str(it.get("product") or "") for it in cands})
        for role, cands in candidates.items()
    }


def _is_due_request(query: Any) -> bool:
    norm = normalize_arabic(str(query or ""))
    for term in ("اليوم", "تذكيرات", "مهمات"):
        if _norm_has(norm, term):
            return True
    return False


# ==========================================
# صياغة الرد
# ==========================================

def format_care_missing_info_reply(req: CareRequest) -> str:
    return (
        "أحتاج تحديد نوع الكائن لإنشاء رفيق الرعاية: "
        "أسماك زينة في حوض/حوض سمك، طيور زينة، قطط، كلاب، سلاحف، أو مستلزمات. "
        "مثال: «عايز رعاية للجوبي» أو «عايز رعاية لحوض سمك»."
    )


def format_care_plan_reply(
    plan: CarePlan,
    shop_url: Any = DEFAULT_SHOP_WHATSAPP,
    due_only: bool = False,
    history: Any = None,
) -> str:
    lines = ["رفيق الرعاية بعد الشراء:"]
    lines.append(f"- نوع الكائن: {plan.entity_label}")
    lines.append(f"- بدء البرنامج: {plan.start_label}")
    shown = plan_due_tasks(plan) if due_only else plan.tasks
    for task in shown:
        if task.repeat == "daily":
            suffix = " (يومياً)"
        elif task.repeat == "weekly":
            suffix = " (أسبوعياً)"
        else:
            suffix = ""
        lines.append(f"▫️ (يوم {task.day}) {task.text}{suffix}")
    if plan.availability is not None:
        lines.append("- توفر المعدات من المخزون:")
        for role in _required_care_roles(plan.request.entity, plan.request.fish_key):
            products = (plan.availability or {}).get(role) or []
            if products:
                lines.append(
                    f"  • {_role_label_from_setup(role)}: متوفر "
                    f"({', '.join(products)})"
                )
            else:
                lines.append(f"  • {_role_label_from_setup(role)}: غير متوفر حالياً")
    if due_only:
        lines.append("ℹ️ تُعرض المهام المستحقة اعتباراً من اليوم فقط.")
    return "\n".join(lines)


# ==========================================
# الواجهة المبسطة للحراس (items لا تُستخدم للخطة)
# ==========================================

def build_care_reply(
    items: Sequence[Any],
    query: Any = "",
    history: Any = None,
    shop_url: Any = DEFAULT_SHOP_WHATSAPP,
) -> Tuple[Optional[str], Optional[CarePlan]]:
    """إرجاع (الرد، خطة الرعاية) إن كانت الرسالة طلب رفيق الرعاية."""
    try:
        req = parse_care_request(query)
        if req is None:
            return None, None

        if req.mode == "show":
            base = find_last_create_request(history) if history else None
            if base is None:
                if req.needs_more_info or req.entity is None:
                    return format_care_missing_info_reply(req), None
                base = req
            plan = build_care_plan(base)
            if items is not None:
                plan.availability = _inventory_role_products(items)
            due_only = _is_due_request(query)
            reply = format_care_plan_reply(
                plan, shop_url=shop_url, due_only=due_only, history=history
            )
            return reply, plan

        # وضع create
        if req.needs_more_info or req.entity is None:
            return format_care_missing_info_reply(req), None
        plan = build_care_plan(req)
        if items is not None:
            plan.availability = _inventory_role_products(items)
        reply = format_care_plan_reply(plan, shop_url=shop_url)
        return reply, plan
    except Exception:
        return None, None
