from tests.fake_bridge import FakeBomb


def test_default_spec_is_single_wires():
    assert [m["type"] for m in FakeBomb().observe()["modules"]] == ["wires"]


def test_multi_module_spec_assigns_sequential_ids():
    mods = FakeBomb("1*Wires 1*BigButton 1*Keypad").observe()["modules"]
    assert [(m["id"], m["type"]) for m in mods] == [
        (1, "wires"), (2, "button"), (3, "keypad")]


def test_wires_correct_cut_solves_only_that_module():
    bomb = FakeBomb("1*Wires 1*BigButton")
    assert bomb.act(1, "cut 3")["result"] == "success"
    assert bomb.observe()["state"] == "active"


def test_bomb_defuses_when_all_modules_solved():
    bomb = FakeBomb("1*Wires 1*BigButton")
    bomb.act(1, "cut 3")
    assert bomb.act(2, "tap")["bomb"] == "defused"


def test_button_observation_shows_color_and_label_only():
    assert FakeBomb("1*BigButton").observe(module_id=1) == {
        "id": 1, "type": "button", "solved": False, "color": "red", "label": "HOLD"}


def test_keypad_observation_shows_symbols_only():
    assert FakeBomb("1*Keypad").observe(module_id=1) == {
        "id": 1, "type": "keypad", "solved": False,
        "symbols": ["copyright", "filledstar", "hollowstar", "smileyface"]}


def test_wrong_keypad_press_strikes():
    assert FakeBomb("1*Keypad").act(1, "press 4 3 2 1")["result"] == "strike"


def test_three_strikes_explode():
    bomb = FakeBomb("1*Wires 1*Keypad")
    bomb.act(1, "cut 1"); bomb.act(1, "cut 2")
    assert bomb.act(1, "cut 4")["bomb"] == "exploded"
