"""Count caps (owner 2026-12-16: "no limits on anything except Koda's image generation"; Grok Bot review the same day).

A cap setting of None (or any negative number) means NO cap; 0 means none allowed. Settings that already had their own meaning
for 0 keep it and do not go through here (imagegen_max_per_video: 0 = no cap since owner 2026-11-08). Per-try timeouts are not
caps: they stay."""


def cap(cfg, key, default=None):
    """-> the cap as an int (0 = none allowed), or None when there is no cap."""
    v = (cfg or {}).get(key, default)
    if v is None or isinstance(v, bool): return None
    try: v = int(v)
    except (TypeError, ValueError): return None
    return None if v < 0 else v


def over(cfg, key, count, default=None):
    """True when `count` has reached the cap (never with no cap)."""
    c = cap(cfg, key, default)
    return c is not None and count >= c
