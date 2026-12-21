"""ذاكرة محادثات واتساب قصيرة المدى (آخر 24 رسالة لمدة 48 ساعة).

- تستخدم Upstash Redis عبر REST عند ضبط ``UPSTASH_REDIS_REST_URL`` و
  ``UPSTASH_REDIS_REST_TOKEN``.
- عند غياب المفاتيح (أو تعذر الاتصال) تستخدم بديلاً مؤقتاً في الذاكرة
  يعمل داخل نفس العملية فقط.
- لا تُخزَّن الصور ولا الملفات: النصوص فقط، وبحد أقصى 1500 حرف للرسالة.
- مكتبة بايثون القياسية فقط حتى تعمل في Streamlit وVercel وRender.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_TTL_SECONDS = 48 * 60 * 60  # 48 ساعة
DEFAULT_MAX_MESSAGES = 24
DEFAULT_MAX_MESSAGE_CHARS = 1500
# حدود نافذة المحادثة المرسلة للنموذج (حتى 21 رسالة و~8000 حرف، مع
# الاحتفاظ بآخر 4 رسائل على الأقل حتى لا يضيع سياق المتابعة القريب).
DEFAULT_MODEL_HISTORY_MESSAGES = 21
DEFAULT_MODEL_HISTORY_MAX_CHARS = 8000
DEFAULT_MODEL_HISTORY_MIN_MESSAGES = 4
DEFAULT_MODEL_HISTORY_MESSAGE_CHARS = 1500
_REDIS_KEY_PREFIX = "souq_alzina:chat"


def sanitize_message_content(content: Any, max_chars: int = DEFAULT_MAX_MESSAGE_CHARS) -> str:
    """تحويل محتوى الرسالة إلى نص نصي آمن ومحدود الطول (بدون أي بيانات ثنائية)."""
    if not isinstance(content, str):
        return ""
    text = content.replace("\x00", "").strip()
    if not text:
        return ""
    try:
        max_chars = max(1, int(max_chars))
    except (TypeError, ValueError):
        max_chars = DEFAULT_MAX_MESSAGE_CHARS
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    return text


def normalize_message(role: Any, content: Any, max_chars: int = DEFAULT_MAX_MESSAGE_CHARS) -> Optional[Dict[str, str]]:
    """إرجاع رسالة بصيغة {role, content} أو None إذا كانت غير صالحة."""
    role_norm = str(role or "").strip().lower()
    if role_norm not in ("user", "assistant"):
        return None
    text = sanitize_message_content(content, max_chars=max_chars)
    if not text:
        return None
    return {"role": role_norm, "content": text}


def clean_history(
    history: Optional[Iterable[Any]],
    limit: int = DEFAULT_MAX_MESSAGES,
    max_chars: int = 800,
) -> List[Dict[str, str]]:
    """تنظيف سجل المحادثة قبل تمريره للنموذج (نصوص فقط وبحد أقصى للرسائل)."""
    if not history:
        return []
    normalized: List[Dict[str, str]] = []
    for msg in history:
        if not isinstance(msg, dict):
            continue
        item = normalize_message(msg.get("role"), msg.get("content"), max_chars=max_chars)
        if item is not None:
            normalized.append(item)
    try:
        limit = max(0, int(limit))
    except (TypeError, ValueError):
        limit = DEFAULT_MAX_MESSAGES
    if limit <= 0:
        return []
    return normalized[-limit:]


def select_recent_messages(
    history: Optional[Iterable[Any]],
    *,
    max_messages: int = DEFAULT_MODEL_HISTORY_MESSAGES,
    max_chars: int = DEFAULT_MODEL_HISTORY_MAX_CHARS,
    min_messages: int = DEFAULT_MODEL_HISTORY_MIN_MESSAGES,
    max_message_chars: int = DEFAULT_MODEL_HISTORY_MESSAGE_CHARS,
) -> List[Dict[str, str]]:
    """اختيار نافذة المحادثة المرسلة للنموذج مع الحفاظ على السياق.

    - يحافظ على آخر ``min_messages`` رسائل على الأقل حتى لو تجاوزت ميزانية
      الأحرف (مع تقييد طول كل رسالة على حدة).
    - يضيف الأدوار الأقدم من الأحدث للأقدم ضمن حد الرسائل وحد الأحرف.
    - يبدأ النافذة برسالة مستخدم كلما أمكن حتى لا تبدأ المحادثة برد مساعد.
    """
    if not history:
        return []

    normalized: List[Dict[str, str]] = []
    for msg in history:
        if not isinstance(msg, dict):
            continue
        item = normalize_message(
            msg.get("role"),
            msg.get("content"),
            max_chars=max_message_chars,
        )
        if item is not None:
            normalized.append(item)
    if not normalized:
        return []

    try:
        max_messages = max(1, int(max_messages))
    except (TypeError, ValueError):
        max_messages = DEFAULT_MODEL_HISTORY_MESSAGES
    try:
        max_chars = max(1, int(max_chars))
    except (TypeError, ValueError):
        max_chars = DEFAULT_MODEL_HISTORY_MAX_CHARS
    try:
        min_messages = max(1, int(min_messages))
    except (TypeError, ValueError):
        min_messages = DEFAULT_MODEL_HISTORY_MIN_MESSAGES
    min_messages = min(min_messages, max_messages)

    # تجميع الرسائل في أدوار تبدأ برسالة المستخدم (نتجاهل أي رد مساعد يتيم في البداية).
    groups: List[List[Dict[str, str]]] = []
    current_group: Optional[List[Dict[str, str]]] = None
    for item in normalized:
        if item["role"] == "user":
            if current_group:
                groups.append(current_group)
            current_group = [item]
        elif current_group is not None:
            current_group.append(item)
    if current_group:
        groups.append(current_group)

    if not groups:
        # سجل بلا رسائل مستخدم (حالة نادرة): نأخذ آخر الرسائل ضمن الحدود.
        selected = normalized[-max_messages:]
        total = 0
        kept_reversed: List[Dict[str, str]] = []
        for item in reversed(selected):
            if kept_reversed and total + len(item["content"]) > max_chars:
                break
            kept_reversed.append(item)
            total += len(item["content"])
        return list(reversed(kept_reversed))

    selected_groups: List[List[Dict[str, str]]] = []
    total_messages = 0
    total_chars = 0
    for group in reversed(groups):
        group_messages = len(group)
        group_chars = sum(len(m["content"]) for m in group)
        if selected_groups:
            if total_messages + group_messages > max_messages:
                break
            if (
                total_chars + group_chars > max_chars
                and total_messages >= min_messages
            ):
                break
        selected_groups.append(group)
        total_messages += group_messages
        total_chars += group_chars
        if total_messages >= max_messages:
            break

    selected = [m for group in reversed(selected_groups) for m in group]
    if len(selected) > max_messages:
        # لا يحدث عادةً لأن كل دور يبدأ برسالة مستخدم، لكنه حماية إضافية.
        selected = selected[-max_messages:]
    return selected


def make_chat_key(channel: str, sender_id: Any) -> str:
    """إنشاء مفتاح تخزين آمن للمحادثة (بدون تخزين رقم الهاتف الخام في المفتاح)."""
    channel_clean = "".join(
        ch for ch in str(channel or "chat").strip().lower()
        if ch.isalnum() or ch in ("_", "-")
    )[:24] or "chat"
    ident = str(sender_id or "").strip()
    digest = hashlib.sha256(ident.encode("utf-8")).hexdigest()[:20]
    return f"{_REDIS_KEY_PREFIX}:{channel_clean}:{digest}"


class ConversationStore:
    """مخزن رسائل المحادثة مع دعم Upstash Redis REST وبديل في الذاكرة."""

    def __init__(
        self,
        url: str = "",
        token: str = "",
        *,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        max_messages: int = DEFAULT_MAX_MESSAGES,
        max_message_chars: int = DEFAULT_MAX_MESSAGE_CHARS,
        memory_only: bool = False,
        clock: Optional[Callable[[], float]] = None,
        transport: Optional[Callable[[str, Any, str], Any]] = None,
    ) -> None:
        self.url = str(url or "").strip().rstrip("/")
        self.token = str(token or "").strip()
        self.ttl_seconds = max(60, int(ttl_seconds or DEFAULT_TTL_SECONDS))
        self.max_messages = max(1, int(max_messages or DEFAULT_MAX_MESSAGES))
        self.max_message_chars = max(50, int(max_message_chars or DEFAULT_MAX_MESSAGE_CHARS))
        self.memory_only = bool(memory_only or not (self.url and self.token))
        self._clock = clock or time.time
        self._transport = transport
        self._lock = threading.RLock()
        self._memory: Dict[str, Dict[str, Any]] = {}

    @property
    def backend(self) -> str:
        return "memory" if self.memory_only else "upstash"

    # ---------- طبقة الذاكرة المحلية (بديل/مرآة احتياطية) ----------

    def _memory_get(self, key: str) -> List[Dict[str, str]]:
        now = self._clock()
        with self._lock:
            entry = self._memory.get(key)
            if not entry:
                return []
            if float(entry.get("expires_at") or 0) <= now:
                self._memory.pop(key, None)
                return []
            return [dict(m) for m in (entry.get("messages") or [])]

    def _memory_append(self, key: str, messages: List[Dict[str, str]]) -> None:
        now = self._clock()
        with self._lock:
            entry = self._memory.get(key)
            if entry and float(entry.get("expires_at") or 0) > now:
                current = list(entry.get("messages") or [])
            else:
                current = []
            current.extend(messages)
            current = current[-self.max_messages:]
            self._memory[key] = {
                "messages": current,
                "expires_at": now + self.ttl_seconds,
            }
            # تنظيف دوري بسيط للمفاتيح منتهية الصلاحية.
            if len(self._memory) > 256:
                expired = [
                    k for k, v in self._memory.items()
                    if float(v.get("expires_at") or 0) <= now
                ]
                for k in expired:
                    self._memory.pop(k, None)

    # ---------- طبقة Upstash REST ----------

    def _request(self, payload: Any, timeout: float = 5.0) -> Any:
        if not self.url or not self.token:
            raise RuntimeError("upstash_not_configured")
        if self._transport is not None:
            parsed = self._transport(self.url, payload, self.token)
        else:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = Request(
                self.url,
                data=data,
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else None

        if isinstance(parsed, dict):
            if parsed.get("error"):
                raise RuntimeError("upstash_error")
            return parsed.get("result")
        if isinstance(parsed, list):
            results = []
            for item in parsed:
                if isinstance(item, dict):
                    if item.get("error"):
                        raise RuntimeError("upstash_error")
                    results.append(item.get("result"))
                else:
                    results.append(item)
            return results
        return parsed

    # ---------- الواجهة العامة ----------

    def get_history(self, key: str, limit: Optional[int] = None) -> List[Dict[str, str]]:
        """إرجاع آخر رسائل المحادثة (الأقدم أولاً)."""
        key = str(key or "").strip()
        if not key:
            return []
        try:
            limit_int = self.max_messages if limit is None else max(0, int(limit))
        except (TypeError, ValueError):
            limit_int = self.max_messages
        if limit_int <= 0:
            return []

        if self.memory_only:
            return self._memory_get(key)[-limit_int:]

        try:
            result = self._request(["LRANGE", key, "0", "-1"])
            messages: List[Dict[str, str]] = []
            if isinstance(result, list):
                for raw in result:
                    if not isinstance(raw, str):
                        continue
                    try:
                        obj = json.loads(raw)
                    except (ValueError, TypeError):
                        continue
                    if not isinstance(obj, dict):
                        continue
                    item = normalize_message(
                        obj.get("role"),
                        obj.get("content"),
                        max_chars=self.max_message_chars,
                    )
                    if item is not None:
                        messages.append(item)
            return messages[-limit_int:]
        except Exception:
            return self._memory_get(key)[-limit_int:]

    def append_messages(self, key: str, messages: Iterable[Any]) -> None:
        """إضافة رسائل إلى المحادثة مع تثبيت آخر ``max_messages`` رسالة وتجديد مدة 48 ساعة."""
        key = str(key or "").strip()
        if not key:
            return
        normalized: List[Dict[str, str]] = []
        for item in messages or []:
            if isinstance(item, dict):
                norm = normalize_message(
                    item.get("role"),
                    item.get("content"),
                    max_chars=self.max_message_chars,
                )
                if norm is not None:
                    normalized.append(norm)
        if not normalized:
            return
        normalized = normalized[-self.max_messages:]

        # نُبقي نسخة في الذاكرة أيضاً لتعمل كبديل فوري عند تعذر Redis.
        self._memory_append(key, normalized)

        if self.memory_only:
            return

        pipeline: List[List[str]] = []
        for msg in normalized:
            pipeline.append(["RPUSH", key, json.dumps(msg, ensure_ascii=False)])
        pipeline.append(["LTRIM", key, f"-{self.max_messages}", "-1"])
        pipeline.append(["EXPIRE", key, str(self.ttl_seconds)])
        try:
            self._request(pipeline)
        except Exception:
            # تم حفظ الرسائل في الذاكرة المحلية كبديل مؤقت؛ لا نطبع أي مفاتيح.
            return

    def append_exchange(self, key: str, user_content: Any, assistant_content: Any = None) -> None:
        """حفظ رسالة المستخدم ورد المساعد (إن وُجد) في خطوة واحدة."""
        messages: List[Dict[str, Any]] = [{"role": "user", "content": user_content}]
        if assistant_content is not None and str(assistant_content).strip():
            messages.append({"role": "assistant", "content": assistant_content})
        self.append_messages(key, messages)

    def clear(self, key: str) -> None:
        key = str(key or "").strip()
        if not key:
            return
        with self._lock:
            self._memory.pop(key, None)
        if self.memory_only:
            return
        try:
            self._request(["DEL", key])
        except Exception:
            return

    def ping(self) -> Dict[str, Any]:
        """فحص جاهزية التخزين دون كشف الرابط أو المفتاح."""
        if self.memory_only:
            return {
                "backend": "memory",
                "ok": True,
                "message": "بديل مؤقت في الذاكرة (مفاتيح Upstash غير مضبوطة)",
            }
        try:
            result = self._request(["PING"], timeout=4.0)
            ok = str(result or "").strip().upper() == "PONG"
            return {
                "backend": "upstash",
                "ok": bool(ok),
                "message": "PONG" if ok else "رد غير متوقع من الخدمة",
            }
        except HTTPError as exc:
            return {
                "backend": "upstash",
                "ok": False,
                "message": f"HTTP {getattr(exc, 'code', '?')}",
            }
        except (URLError, TimeoutError, OSError):
            return {
                "backend": "upstash",
                "ok": False,
                "message": "تعذر الوصول إلى الخدمة",
            }
        except Exception as exc:  # pragma: no cover - رسالة آمنة بدون تفاصيل حساسة
            return {
                "backend": "upstash",
                "ok": False,
                "message": f"خطأ ({type(exc).__name__})",
            }


_STORE: Optional[ConversationStore] = None
_STORE_LOCK = threading.Lock()


def get_conversation_store() -> ConversationStore:
    """إرجاع المخزن المشترك المضبوط من متغيرات البيئة."""
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = ConversationStore(
                url=os.environ.get("UPSTASH_REDIS_REST_URL", ""),
                token=os.environ.get("UPSTASH_REDIS_REST_TOKEN", ""),
            )
        return _STORE


def reset_conversation_store() -> None:
    """إعادة تهيئة المخزن المشترك (للاستخدام في الاختبارات)."""
    global _STORE
    with _STORE_LOCK:
        _STORE = None


__all__ = [
    "ConversationStore",
    "DEFAULT_MAX_MESSAGES",
    "DEFAULT_MAX_MESSAGE_CHARS",
    "DEFAULT_MODEL_HISTORY_MAX_CHARS",
    "DEFAULT_MODEL_HISTORY_MESSAGES",
    "DEFAULT_MODEL_HISTORY_MESSAGE_CHARS",
    "DEFAULT_MODEL_HISTORY_MIN_MESSAGES",
    "DEFAULT_TTL_SECONDS",
    "clean_history",
    "get_conversation_store",
    "make_chat_key",
    "normalize_message",
    "reset_conversation_store",
    "sanitize_message_content",
    "select_recent_messages",
]
