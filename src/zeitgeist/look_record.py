"""Keep how the look of an edition was chosen, for its private record."""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


def keep_look(kept: Optional[Dict[str, Any]], name: str, value: Callable[[], Any]) -> None:
    """Keep one step of how the look was chosen. A fault here never reaches the choice or the plate."""
    if kept is None:
        return
    try:
        kept[name] = value()
    except Exception as error:
        logger.warning("the look is not kept: step=%s error_class=%s", name, type(error).__name__)
