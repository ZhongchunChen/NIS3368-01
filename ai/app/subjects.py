"""Public directory visibility and provider upload permission are separate."""

from collections.abc import Mapping

# Adapter prefix and explicit opt-in defaults, checked against the catalog in CI.
ADAPTERS = {
    "cs": ("CS", True),
    "math": ("MATH", False),
    "microelectronics": ("MICRO", False),
    "bio": ("BIO", False),
}


def selection(env: Mapping[str, str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    configured = env.get("V2_DISCIPLINES", "").strip() or ",".join(ADAPTERS)
    public = tuple(dict.fromkeys(x.strip().lower() for x in configured.split(",") if x.strip()))
    if not public or set(public).difference(ADAPTERS):
        raise ValueError("invalid V2_DISCIPLINES")
    uploads = []
    for name, (prefix, default) in ADAPTERS.items():
        flag = prefix + "_VECTOR_SYNC_ENABLED"
        raw = env.get(flag, "").strip().lower()
        if raw and raw not in {"true", "false"}:
            raise ValueError(f"invalid {flag}, use true or false")
        if name in public and (raw == "true" if raw else default):
            uploads.append(name)
    return public, tuple(uploads)
