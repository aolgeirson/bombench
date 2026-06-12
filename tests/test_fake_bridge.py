from tests.fake_bridge import FakeBomb


def test_correct_cut_defuses():
    bomb = FakeBomb()
    result = bomb.act(1, "cut 3")
    assert result == {"result": "success", "strikes": 0, "bomb": "defused"}
    assert bomb.observe()["modules"][0]["solved"] is True


def test_wrong_cuts_strike_then_explode():
    bomb = FakeBomb()
    assert bomb.act(1, "cut 1")["result"] == "strike"
    assert bomb.act(1, "cut 2")["result"] == "strike"
    result = bomb.act(1, "cut 4")
    assert result["strikes"] == 3 and result["bomb"] == "exploded"


def test_garbage_command_rejected_without_strike():
    bomb = FakeBomb()
    result = bomb.act(1, "wiggle it")
    assert result["result"] == "rejected" and result["strikes"] == 0


def test_module_observation_shows_wires_only():
    obs = FakeBomb().observe(module_id=1)
    assert obs == {"id": 1, "type": "wires", "solved": False,
                   "wires": ["red", "blue", "yellow", "blue"]}
