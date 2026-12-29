"""JSON that keeps decimals exactly as they were written. FHIR requires it: 2.50 is not 2.5.

Created On 29 December 2026
"""

from __future__ import annotations

from typing import Any

import simplejson


def dumps(data: Any, indent: int | None = None) -> str:
    return simplejson.dumps(data, use_decimal=True, ensure_ascii=False, indent=indent)


def loads(text: str | bytes) -> Any:
    return simplejson.loads(text, use_decimal=True)
