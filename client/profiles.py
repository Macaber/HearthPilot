"""Multi-deck / multi-model profile resolution for Advisor configuration."""

if __package__:
    from .autoplay import DEFAULT_AUTOMATION_CONFIG, normalize_automation_config
else:
    from autoplay import DEFAULT_AUTOMATION_CONFIG, normalize_automation_config

PROFILE_KEYS = (
    "deck_name",
    "deck_code",
    "decks",
    "model",
    "blend",
    "floor",
    "backend_cwd",
    "backend_command",
    "own_deck_cards",
    "automation",
)

DEFAULT_GLOBAL_CONFIG = {
    "active_profile": "防战",
    "profiles": {},
    "deck_name": "防战",
    "deck_code": "",
    "decks": "",
    "model": "",
    "blend": 0.5,
    "floor": 0.15,
    "backend_cwd": ".",
    "backend_command": [],
    "own_deck_cards": [],
    "logs_root": "",
    "alpha": 0.88,
    "x": 20,
    "y": 60,
    "automation": dict(DEFAULT_AUTOMATION_CONFIG),
}


def list_profiles(cfg):
    """Return ordered list of available profile names."""
    profiles = cfg.get("profiles")
    if isinstance(profiles, dict) and profiles:
        return list(profiles.keys())
    name = (cfg.get("active_profile") or cfg.get("deck_name") or "防战").strip() or "防战"
    return [name]


def _merge_automation(base_auto, override_auto):
    merged = normalize_automation_config(base_auto if isinstance(base_auto, dict) else None)
    if isinstance(override_auto, dict):
        merged.update(override_auto)
    return normalize_automation_config(merged)


def resolve_profile_config(cfg, profile_name=None):
    """Resolve (active_name, effective_config) by merging global config with the active profile.

    Fully backwards-compatible with legacy flat config.json files that have no 'profiles' dict.
    """
    profiles = cfg.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        name = (profile_name or cfg.get("active_profile") or cfg.get("deck_name") or "防战").strip() or "防战"
        merged = dict(DEFAULT_GLOBAL_CONFIG)
        merged.update(cfg)
        merged["automation"] = _merge_automation(DEFAULT_AUTOMATION_CONFIG, cfg.get("automation"))
        merged["active_profile"] = name
        return name, merged

    chosen = profile_name or cfg.get("active_profile")
    if chosen not in profiles:
        chosen = next(iter(profiles))

    merged = dict(DEFAULT_GLOBAL_CONFIG)
    for key, value in cfg.items():
        if key != "profiles":
            merged[key] = value
    base_auto = _merge_automation(DEFAULT_AUTOMATION_CONFIG, cfg.get("automation"))
    override = profiles.get(chosen)
    if isinstance(override, dict):
        for key, value in override.items():
            if key == "automation":
                continue
            merged[key] = value
        merged["automation"] = _merge_automation(base_auto, override.get("automation"))
    else:
        merged["automation"] = base_auto
    merged["active_profile"] = chosen
    if not merged.get("deck_name"):
        merged["deck_name"] = chosen
    return chosen, merged
