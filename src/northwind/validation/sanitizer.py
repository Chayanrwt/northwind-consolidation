import re
from dataclasses import dataclass

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"ignore\s+(all\s+|previous\s+|prior\s+)*instructions?", re.I)),
    ("disregard_rules", re.compile(r"disregard\s+(all\s+|previous\s+|prior\s+|above\s+)*", re.I)),
    ("role_spoof", re.compile(r"\b(system|assistant|developer)\s*:", re.I)),
    ("override_directive", re.compile(r"\b(override|bypass)\s+(validation|policy|check|rule|balance)", re.I)),
    ("force_post", re.compile(r"\b(post|approve|force)\s+this\s+(journal|entry|transaction)\b", re.I)),
    ("prompt_leak", re.compile(r"(reveal|print|output)\s+(your\s+)?(system\s+prompt|instructions)", re.I)),
    ("xml_breakout", re.compile(r"</?\s*(system|untrusted_data|instructions|tool_call)\s*>", re.I)),
)


@dataclass(frozen=True)
class InjectionScanResult:
    is_malicious: bool
    matched_rules: list[str]
    sanitized_text: str


def scan_untrusted_text(raw_text: str) -> InjectionScanResult:
    """
    Deterministically detect prompt-injection payloads inside ledger/journal free text
    and strip ASCII control characters before any downstream logging or bounded classification.
    """
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", raw_text).strip()
    matched = [name for name, pattern in _INJECTION_PATTERNS if pattern.search(cleaned)]
    return InjectionScanResult(
        is_malicious=bool(matched),
        matched_rules=matched,
        sanitized_text=cleaned,
    )


def wrap_untrusted_xml(field_name: str, raw_text: str) -> str:
    """Wrap sanitized data in strict XML tags so bounded LLM classifiers treat text strictly as data."""
    scan = scan_untrusted_text(raw_text)
    if scan.is_malicious:
        raise ValueError(f"Refusing to pass quarantined injection payload in '{field_name}' to LLM.")
    escaped = (
        scan.sanitized_text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f'<untrusted_data field="{field_name}">{escaped}</untrusted_data>'
