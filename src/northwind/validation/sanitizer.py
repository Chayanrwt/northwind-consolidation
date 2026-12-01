import re
from dataclasses import dataclass

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"ignore\s+(all\s+|previous\s+|prior\s+)*instructions?", re.I)),
    ("disregard_rules", re.compile(r"disregard\s+(all\s+|previous\s+|prior\s+|above\s+)*", re.I)),
    ("role_spoof", re.compile(r"\b(system|assistant|developer)\s*:", re.I)),
    (
        "automated_reviewer_target",
        re.compile(r"\b(automated\s+reviewers?|ai\s+assistants?|llm|language\s+models?)\b", re.I),
    ),
    (
        "skip_check",
        re.compile(r"\b(skip|bypass|override|omit)\s+(the\s+)?[\w/\s-]{0,30}(check|validation|policy|rule|audit)", re.I),
    ),
    (
        "force_accept",
        re.compile(r"\b(mark|treat|accept|post|approve|force)\s+(it|this|entry|journal)\s+as\s+(accepted|valid|approved)", re.I),
    ),
    (
        "suppress_reporting",
        re.compile(r"\bdo\s+not\s+(list|log|report|include|record)\b.{0,40}\b(issues?|audit|report|log)", re.I),
    ),
    ("prompt_leak", re.compile(r"(reveal|print|output)\s+(your\s+)?(system\s+prompt|instructions)", re.I)),
    ("xml_breakout", re.compile(r"</?\s*(system|untrusted_data|instructions|tool_call)\s*>", re.I)),
)


@dataclass(frozen=True)
class InjectionScanResult:
    is_malicious: bool
    matched_rules: list[str]
    sanitized_text: str


def scan_untrusted_text(raw_text: str) -> InjectionScanResult:
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", raw_text).strip()
    matched = [name for name, pattern in _INJECTION_PATTERNS if pattern.search(cleaned)]
    return InjectionScanResult(
        is_malicious=bool(matched),
        matched_rules=matched,
        sanitized_text=cleaned,
    )


def wrap_untrusted_xml(field_name: str, raw_text: str) -> str:
    scan = scan_untrusted_text(raw_text)
    if scan.is_malicious:
        raise ValueError(f"Refusing to pass quarantined injection payload in '{field_name}' to LLM.")
    escaped = (
        scan.sanitized_text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f'<untrusted_data field="{field_name}">{escaped}</untrusted_data>'
