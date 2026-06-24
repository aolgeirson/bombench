import pytest

from bombench.game_client import GameClient, GameError
from tests.fake_bridge import FakeBridgeServer


@pytest.fixture
def client():
    server = FakeBridgeServer()
    client = GameClient("127.0.0.1", server.port)
    yield client
    client.close()
    server.close()


def test_observe_bomb_returns_modules_and_edgework(client):
    data = client.observe()
    assert data["serial"] == "AB3CD1"
    assert data["modules"][0]["type"] == "wires"


def test_observe_module(client):
    assert client.observe(module_id=1)["wires"] == ["red", "blue", "yellow", "blue"]


def test_act_success_queues_pushed_events(client):
    data = client.act(1, "cut 3")
    assert data["result"] == "success" and data["bomb"] == "defused"
    events = client.pop_events()
    assert [e.event for e in events] == ["module_solved", "bomb_defused"]
    assert client.pop_events() == []  # drained


def test_set_timer_round_trips(client):
    client.set_timer(True)
    client.set_timer(False)
    assert client.status()["state"] == "active"


def test_bridge_error_raises(client):
    with pytest.raises(GameError):
        client.request("dance")


def test_start_mission_returns_composition(client):
    data = client.start_mission("1*Wires time:5:00")
    assert [m["type"] for m in data["modules"]] == ["wires"]
    assert data["modules"][0]["id"] == 1
