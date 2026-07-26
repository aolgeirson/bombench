import pytest

from bombench.game_client import GameClient
from tests.fake_bridge import FakeBridgeServer
from tests.scripted_player import play_solution


@pytest.fixture
def connect():
    servers = []

    def _connect(spec):
        server = FakeBridgeServer(spec)
        servers.append(server)
        return GameClient("127.0.0.1", server.port)

    yield _connect
    for s in servers:
        s.close()


def test_player_defuses_single_wires(connect):
    assert play_solution(connect("1*Wires"), {1: ["cut 3"]}) == "defused"


def test_player_defuses_multi_module_bomb(connect):
    client = connect("1*Wires 1*BigButton 1*Keypad")
    assert play_solution(client, {1: ["cut 3"], 2: ["tap"], 3: ["press 2 4 1 3"]}) == "defused"


def test_player_surfaces_explosion(connect):
    assert play_solution(connect("1*Wires"), {1: ["cut 1", "cut 2", "cut 4"]}) == "exploded"
