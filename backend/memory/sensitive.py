"""Rule-based detection of sensitive data in memory text (no model involved).

Levels, from least to most serious:

- ``personal``  phone, email, address, birthday — stored, flagged in the UI.
- ``sensitive`` set only by the consolidation model (health, money, …); the
                rules here never produce it.
- ``high``      national ID, passport, bank account, health-insurance card —
                stored locally, masked before text leaves the computer.
- ``secret``    passwords, API keys, one-time codes, full card numbers —
                never stored at all.

Rules only catch data with a recognisable format. Free-form sensitive content
depends on the model's tag and on the user reviewing their memories.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

LEVELS = ("none", "personal", "sensitive", "high", "secret")


def rank(level: str) -> int:
    return LEVELS.index(level)


def max_level(*levels: str | None) -> str:
    present = [lv for lv in levels if lv]
    return max(present, key=rank) if present else "none"


@dataclass(frozen=True)
class Finding:
    kind: str    # machine name, e.g. "tw_id"
    label: str   # shown to the user and used as the mask, e.g. "身分證字號"
    level: str
    start: int   # span of the sensitive value itself (not the "密碼是" lead-in)
    end: int


# ── validators ──────────────────────────────────────────────────────

_TW_ID_LETTERS = {c: n for c, n in zip(
    "ABCDEFGHJKLMNPQRSTUVXYWZIO",
    range(10, 36),
)}


def _tw_id_ok(value: str) -> bool:
    """Taiwan national ID / resident certificate checksum."""
    code = _TW_ID_LETTERS.get(value[0])
    if code is None:
        return False
    digits = [int(c) for c in value[1:]]
    total = code // 10 + (code % 10) * 9
    total += sum(d * w for d, w in zip(digits[:8], range(8, 0, -1))) + digits[8]
    return total % 10 == 0


def _luhn_ok(value: str) -> bool:
    digits = [int(c) for c in value if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


# ── rules ───────────────────────────────────────────────────────────

_IS = r"\s*(?:是|為|为|:|：|=)?\s*"          # optional "is" / colon between label and value
_IS_REQ = r"\s*(?:是|為|为|:|：|=)\s*"       # required, for very common words like "token"


@dataclass(frozen=True)
class _Rule:
    kind: str
    label: str
    level: str
    pattern: re.Pattern
    check: Callable[[str], bool] | None = None


def _r(kind, label, level, pattern, check=None, flags=0):
    return _Rule(kind, label, level, re.compile(pattern, flags), check)


_RULES: list[_Rule] = [
    # secret
    _r("password", "密碼", "secret",
       r"(?:密碼|密码|password|passwd|pwd|passcode)" + _IS_REQ + r"(?P<v>[!-~]{3,})", flags=re.I),
    _r("api_key", "金鑰", "secret",
       r"(?:api[_ -]?key|access[_ -]?key|secret|token|金鑰|密鑰|密钥)" + _IS_REQ + r"(?P<v>[!-~]{8,})", flags=re.I),
    _r("api_key", "金鑰", "secret", r"(?<![A-Za-z0-9])(?P<v>sk-[A-Za-z0-9_-]{16,})"),
    _r("api_key", "金鑰", "secret", r"(?<![A-Za-z0-9])(?P<v>(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,})"),
    _r("api_key", "金鑰", "secret", r"(?<![A-Za-z0-9])(?P<v>AKIA[0-9A-Z]{16})(?![0-9A-Z])"),
    _r("api_key", "金鑰", "secret", r"(?<![A-Za-z0-9])(?P<v>AIza[0-9A-Za-z_-]{35})"),
    _r("api_key", "金鑰", "secret", r"(?<![A-Za-z0-9])(?P<v>xox[abprs]-[A-Za-z0-9-]{10,})"),
    _r("api_key", "金鑰", "secret", r"Bearer\s+(?P<v>[A-Za-z0-9._~+/-]{16,}=*)"),
    _r("otp", "驗證碼", "secret",
       r"(?:驗證碼|验证码|認證碼|一次性密碼|OTP)" + _IS + r"(?P<v>\d{4,8})(?!\d)", flags=re.I),
    _r("card", "信用卡號", "secret", r"(?<!\d)(?P<v>\d(?:[ -]?\d){12,18})(?!\d)", _luhn_ok),
    # high
    _r("tw_id", "身分證字號", "high", r"(?<![A-Za-z0-9])(?P<v>[A-Z][1289]\d{8})(?!\d)", _tw_id_ok),
    _r("passport", "護照號碼", "high", r"護照(?:號碼|號)?" + _IS + r"(?P<v>[A-Z0-9]{8,9})(?![A-Z0-9])"),
    _r("bank_account", "銀行帳號", "high",
       r"(?:帳號|帳戶|账号|账户|戶頭)" + _IS + r"(?P<v>\d[\d -]{8,18}\d)(?!\d)"),
    _r("nhi_card", "健保卡號", "high", r"健保卡(?:號碼|卡號|號)?" + _IS + r"(?P<v>\d{12})(?!\d)"),
    # personal
    _r("email", "電子郵件", "personal", r"(?P<v>[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})"),
    _r("phone", "電話", "personal",
       r"(?<![\d+])(?P<v>(?:\+886[- ]?9\d{2}|09\d{2})[- ]?\d{3}[- ]?\d{3})(?!\d)"),
    _r("phone", "電話", "personal", r"(?<![\d+])(?P<v>0[2-8]\d?[- ]?\d{3,4}[- ]?\d{4})(?!\d)"),
    _r("birthday", "生日", "personal",
       r"(?:生日|出生日期|出生|birthday)" + _IS
       + r"(?P<v>\d{2,4}\s*[./年-]\s*\d{1,2}\s*[./月-]\s*\d{1,2}\s*日?|\d{1,2}\s*月\s*\d{1,2}\s*[日號])", flags=re.I),
    _r("address", "地址", "personal",
       r"(?P<v>[一-鿿]{1,3}[市縣][一-鿿]{1,4}[區鄉鎮市][一-鿿\d]{1,10}[路街道]"
       r"(?:[一二三四五六七八九十\d]+段)?(?:\d+巷)?(?:\d+弄)?\d+(?:之\d+)?號)"),
]


def scan(text: str) -> list[Finding]:
    """All sensitive spans in ``text``, most serious first where spans overlap."""
    found: list[Finding] = []
    for rule in _RULES:
        for m in rule.pattern.finditer(text):
            value = m.group("v")
            if rule.check and not rule.check(value):
                continue
            found.append(Finding(rule.kind, rule.label, rule.level, m.start("v"), m.end("v")))
    # Keep the most serious finding of any overlapping group.
    found.sort(key=lambda f: (-rank(f.level), f.start))
    kept: list[Finding] = []
    for f in found:
        if all(f.end <= k.start or f.start >= k.end for k in kept):
            kept.append(f)
    return sorted(kept, key=lambda f: f.start)


def level_of(text: str) -> str:
    return max_level(*(f.level for f in scan(text)))


def mask(text: str, findings: list[Finding] | None = None) -> str:
    """Replace every detected value with 〔label〕 (e.g. 〔身分證字號〕)."""
    findings = scan(text) if findings is None else findings
    out = text
    for f in sorted(findings, key=lambda f: f.start, reverse=True):
        out = out[: f.start] + f"〔{f.label}〕" + out[f.end :]
    return out


def labels(findings: list[Finding]) -> list[str]:
    """Distinct labels in order of first appearance (for warnings)."""
    seen: list[str] = []
    for f in findings:
        if f.label not in seen:
            seen.append(f.label)
    return seen
