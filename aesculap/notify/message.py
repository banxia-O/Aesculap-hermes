"""Notification message construction (PRD §8.3) — actionable, localized, key-safe.

A human-escalation notification contains four parts: where it broke, what was
tried, what the user must do, and fix guidance.  Human-facing copy follows the
language selected during installation; machine-readable enums remain stable.

Credentials are never requested in chat and secret-like values are scrubbed
before any free text enters the notification.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from aesculap.types import NeedsHumanReason

# Patterns that look like secrets in free text. We redact rather than transmit.
_SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\b[A-Za-z0-9_\-]{0,4}ANTHROPIC[A-Za-z0-9_\-]*"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\b[A-Fa-f0-9]{32,}\b"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password)\s*[:=]\s*\S+"),
]

_REDACTION = "[REDACTED]"


def scrub_secrets(text: str) -> str:
    """Redact anything that looks like a credential (key-safety, §8.3)."""
    if not text:
        return text
    out = text
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub(_REDACTION, out)
    return out


def _scrub_and_truncate(text: str, max_chars: int) -> str:
    """Scrub first, then truncate without slicing a redaction marker in half."""
    scrubbed = scrub_secrets(text)
    if len(scrubbed) <= max_chars:
        return scrubbed
    marker_start = scrubbed.rfind(
        _REDACTION, 0, max_chars + len(_REDACTION)
    )
    if 0 <= marker_start < max_chars < marker_start + len(_REDACTION):
        return scrubbed[:marker_start] + _REDACTION
    return scrubbed[:max_chars]


_COPY = {
    "en": {
        "title": "⚕ Aesculap needs you",
        "where": "1) WHERE it broke",
        "probe": "Triggering probe",
        "evidence": "Evidence",
        "diagnosis": "Diagnosis",
        "tried": "2) WHAT was tried",
        "no_attempts": "No automatic fix was attempted (routed to you directly).",
        "todo": "3) WHAT YOU need to do",
        "guidance": "4) FIX GUIDANCE",
        "no_fix": "Follow step 3; no one-line command applies here.",
    },
    "zh-CN": {
        "title": "⚕ 蛇杖需要你看一眼",
        "where": "1）哪里坏了",
        "probe": "触发探针",
        "evidence": "证据",
        "diagnosis": "诊断",
        "tried": "2）蛇杖试过什么",
        "no_attempts": "没有执行自动修复，已直接转人工。",
        "todo": "3）你需要做什么",
        "guidance": "4）处理建议",
        "no_fix": "先按第 3 步处理；这里没有安全的一行命令。",
    },
}

_REASON_GUIDANCE = {
    "en": {
        NeedsHumanReason.MISSING_KEY: (
            "An API key is missing or expired. Put a valid key in the configured "
            "credentials file (the env var named in config, e.g. `OPENAI_API_KEY` "
            "in your `.env`). Format example: `OPENAI_API_KEY=sk-...`. "
            "Do NOT paste the key here — set it in the file only, then restart Hermes."
        ),
        NeedsHumanReason.NEEDS_PAYMENT: (
            "This needs a payment action (renewal / balance top-up / resource "
            "purchase). Open your provider's billing page and complete it, then the "
            "next health check will clear automatically."
        ),
        NeedsHumanReason.NEEDS_HUMAN_ACTION: (
            "This needs a manual step only a person can do (verification link / "
            "CAPTCHA / OAuth / 2FA). Complete it in your browser, then Hermes will "
            "recover on the next check."
        ),
        NeedsHumanReason.AMBIGUOUS: (
            "The fix is ambiguous and needs a product/business decision. Review the "
            "diagnosis below and decide how to proceed."
        ),
        NeedsHumanReason.REPEATED_FAILURE: (
            "The same problem has failed to auto-fix repeatedly. It likely needs a "
            "deeper look than safe auto-repair allows."
        ),
        NeedsHumanReason.NONE: (
            "Automatic repair was not possible within safe boundaries. Review the "
            "details below."
        ),
    },
    "zh-CN": {
        NeedsHumanReason.MISSING_KEY: (
            "API key 缺失或过期。把有效 key 放到配置指定的凭据文件里"
            "（看 config 里的 env var 名，比如 `.env` 中的 `OPENAI_API_KEY`）。"
            "格式示例：`OPENAI_API_KEY=sk-...`。不要把 key 发到聊天里，"
            "只写进文件，然后重启 Hermes。"
        ),
        NeedsHumanReason.NEEDS_PAYMENT: (
            "需要人工处理付费动作：续费、充值余额或购买资源。打开对应服务商的 "
            "billing 页面处理完，下一次健康检查会自动恢复。"
        ),
        NeedsHumanReason.NEEDS_HUMAN_ACTION: (
            "需要人工步骤：验证链接、CAPTCHA、OAuth 或 2FA。你在浏览器里处理完，"
            "Hermes 下一轮检查会自动恢复。"
        ),
        NeedsHumanReason.AMBIGUOUS: (
            "修复方向不唯一，需要产品或业务判断。先看下面诊断，再决定怎么处理。"
        ),
        NeedsHumanReason.REPEATED_FAILURE: (
            "同一个问题已经多次自动修复失败，超出安全自愈范围，需要更深排查。"
        ),
        NeedsHumanReason.NONE: (
            "安全边界内无法自动修复。先看下面细节，别急着乱动。"
        ),
    },
}


@dataclass
class NotificationMessage:
    title: str
    body: str

    def render(self) -> str:
        return f"{self.title}\n\n{self.body}"


def build_message(
    *,
    fault_summary: str,
    triggering_probe: str,
    evidence: str,
    diagnosis: str,
    attempts: list[str],
    needs_human_reason: NeedsHumanReason,
    one_line_fix: str = "",
    language: str = "en",
) -> NotificationMessage:
    """Assemble the localized four-part notification (PRD §8.3)."""
    copy = _COPY[language]
    reasons = _REASON_GUIDANCE[language]
    title = f"{copy['title']}: {scrub_secrets(fault_summary)}"

    where = [copy["where"], f"   • {scrub_secrets(fault_summary)}"]
    if triggering_probe:
        probe = scrub_secrets(triggering_probe)
        where.append(f"   • {copy['probe']}：{probe}" if language == "zh-CN"
                     else f"   • {copy['probe']}: {probe}")
    if evidence:
        value = _scrub_and_truncate(evidence.strip(), 300)
        where.append(f"   • {copy['evidence']}：{value}" if language == "zh-CN"
                     else f"   • {copy['evidence']}: {value}")
    if diagnosis:
        value = scrub_secrets(diagnosis)
        where.append(f"   • {copy['diagnosis']}：{value}" if language == "zh-CN"
                     else f"   • {copy['diagnosis']}: {value}")

    tried = [copy["tried"]]
    if attempts:
        tried += [f"   • {scrub_secrets(attempt)}" for attempt in attempts]
    else:
        tried.append(f"   • {copy['no_attempts']}")

    todo = [
        copy["todo"],
        "   " + reasons.get(needs_human_reason, reasons[NeedsHumanReason.NONE]),
    ]

    guidance = [copy["guidance"]]
    if one_line_fix:
        guidance.append(f"   $ {scrub_secrets(one_line_fix)}")
    else:
        guidance.append(f"   {copy['no_fix']}")

    body = "\n".join(where + [""] + tried + [""] + todo + [""] + guidance)
    return NotificationMessage(title=title, body=body)
