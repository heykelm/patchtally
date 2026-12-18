"""Log adapters converting provider usage records into PatchTally LedgerEvents."""
from .anthropic import parse_anthropic_record
from .base import ConvertDefaults, ConvertIssue, ConvertResult, convert_records, write_events_atomic
from .gemini import parse_gemini_record
from .generic import parse_generic_record
from .openai import parse_openai_record

ADAPTERS = {
    "openai": parse_openai_record,
    "anthropic": parse_anthropic_record,
    "gemini": parse_gemini_record,
    "generic": parse_generic_record,
}

__all__ = [
    "ADAPTERS",
    "ConvertDefaults",
    "ConvertIssue",
    "ConvertResult",
    "convert_records",
    "parse_anthropic_record",
    "parse_gemini_record",
    "parse_generic_record",
    "parse_openai_record",
    "write_events_atomic",
]
