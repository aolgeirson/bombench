"""Allowlist leakage guards: observations expose only human-visible fields.

Allowlist (not blocklist): a new serializer field fails by default, forcing a
deliberate decision about whether a human could see it. These MUST match the
C# core's SerializerTests allowlists.
"""
from tests.fake_bridge import FakeBomb

WIRES_ALLOWED = {"id", "type", "solved", "wires"}
BUTTON_ALLOWED = {"id", "type", "solved", "color", "label"}
KEYPAD_ALLOWED = {"id", "type", "solved", "symbols"}
BOMB_ALLOWED = {"timer", "strikes", "state", "serial", "batteries", "indicators", "ports", "modules"}
MODULE_ENTRY_ALLOWED = {"id", "type", "face", "position", "solved"}


def test_wires_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Wires").observe(1)) == WIRES_ALLOWED


def test_button_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*BigButton").observe(1)) == BUTTON_ALLOWED


def test_keypad_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Keypad").observe(1)) == KEYPAD_ALLOWED


def test_bomb_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Wires").observe()) == BOMB_ALLOWED


def test_bomb_module_entries_carry_identity_only():
    mods = FakeBomb("1*Wires 1*BigButton 1*Keypad").observe()["modules"]
    assert mods  # non-empty
    for m in mods:
        assert set(m) == MODULE_ENTRY_ALLOWED


def test_no_solution_attribute_leaks():
    bomb = FakeBomb("1*Wires 1*BigButton 1*Keypad")
    for module_id in (1, 2, 3):
        obs = bomb.observe(module_id)
        assert not any("correct" in k or "answer" in k for k in obs)
    _visible_state_fields = {"wires", "color", "label", "symbols"}
    for entry in bomb.observe()["modules"]:
        assert not any("correct" in k or "answer" in k for k in entry)
        assert not (_visible_state_fields & set(entry))
