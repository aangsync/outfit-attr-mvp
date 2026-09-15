from app.analyzer import SYSTEM_PROMPT, build_user_prompt


def test_user_prompt_without_hint_keeps_default_accessory_instruction() -> None:
    prompt = build_user_prompt("  ")

    assert "Always include jewelry and small accessories when they are visible" in prompt
    assert "User notes" not in prompt


def test_user_prompt_appends_hint_as_non_authoritative_user_text() -> None:
    hint = "  This is the bag I care about.  "

    prompt = build_user_prompt(hint)

    assert "User notes (treat as hints, not as facts to invent):" in prompt
    assert "This is the bag I care about." in prompt
    assert "include it if it is actually visible" in prompt
    assert "Do not add items that are not in the photo" in prompt
    assert hint.strip() not in SYSTEM_PROMPT