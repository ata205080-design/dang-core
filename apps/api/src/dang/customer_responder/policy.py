"""Public customer requests never receive staff scope or team memory."""
from __future__ import annotations

import re
import unicodedata

FA_TRANSLATION = str.maketrans("يك٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "یک01234567890123456789")


def public_words(value: str) -> frozenset[str]:
    value = unicodedata.normalize("NFKC", value).translate(FA_TRANSLATION).casefold()
    return frozenset(re.findall(r"[^\W_]+", value, re.UNICODE))


def normalize_order_ref(value: str) -> str:
    return value.strip().translate(FA_TRANSLATION).upper()
