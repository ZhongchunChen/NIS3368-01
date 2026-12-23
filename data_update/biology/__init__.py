"""Biology pilot. No network or database work at import time."""


def passed(c):
    n = c["requested"]
    return bool(
        n
        and c["matched"] >= 0.9 * n
        and c["title"] >= 0.7 * n
        and c["research_any"] >= 0.6 * n
    )
