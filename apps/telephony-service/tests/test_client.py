import socket
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import pytest

from telephony.client import END, AMIClient, AMIError, connect
from telephony.protocol import parse_message
from telephony.transport import AMITransport


@pytest.fixture
def transport():
    return Mock(spec=AMITransport)


def test_rejected_login(transport):
    with patch("telephony.client.uuid4") as uuid:
        uuid.return_value.hex = "1"
        transport.read_until.return_value = (
            b"Response: Error\r\nActionID: 1\r\nMessage: Authentication failed"
        )
        with pytest.raises(AMIError, match="Authentication failed"):
            AMIClient(transport).login("agent", "fake")


def test_empty_queue(transport):
    with pytest.raises(ValueError):
        AMIClient(transport).queue_status(" ")
    transport.send.assert_not_called()


def test_unexpected_id(transport):
    transport.read_until.return_value = b"Response: Success\r\nActionID: other"
    with pytest.raises(AMIError, match="ActionID"):
        AMIClient(transport).ping()


def test_missing_completion(transport):
    with patch("telephony.client.uuid4") as uuid:
        uuid.return_value.hex = "1"
        transport.read_until.side_effect = [
            b"Response: Success\r\nActionID: 1",
            b"Event: QueueParams\r\nQueue: support\r\nActionID: 1",
            EOFError(),
        ]
        with pytest.raises(EOFError):
            AMIClient(transport).queue_status("support")


def serve_ami(listener):
    sock, _ = listener.accept()
    with sock:
        sock.settimeout(3)
        wire = AMITransport(sock)
        sock.sendall(b"Asterisk Call Manager/11.0.0\r\n")
        ids = set()
        for action in ("Login", "Ping", "QueueStatus", "Logoff"):
            request = parse_message(wire.read_until(END))
            assert request["Action"] == action
            action_id = request["ActionID"]
            assert action_id and action_id not in ids
            ids.add(action_id)
            suffix = f"\r\nActionID: {action_id}\r\n\r\n".encode()
            if action == "Login":
                assert request["Username"] == "agent"
                assert request["Secret"] == "fake"
                assert request["Events"] == "off"
                sock.sendall(b"Response: Success" + suffix)
            elif action == "Ping":
                sock.sendall(b"Response: Success\r\nPing: Pong" + suffix)
            elif action == "QueueStatus":
                assert request["Queue"] == "support"
                sock.sendall(
                    b"Response: Success\r\nEventList: start"
                    + suffix
                    + b"Event: QueueStatusComplete\r\nActionID: unrelated"
                    + END
                    + b"Event: QueueParams\r\nQueue: support\r\nCalls: 0"
                    + suffix
                    + b"Event: QueueMember\r\nName: 1001"
                    + suffix
                    + b"Event: QueueStatusComplete\r\nListItems: 2"
                    + suffix
                )
            else:
                sock.sendall(b"Response: Goodbye" + suffix)
        assert sock.recv(1) == b""


def test_session_over_tcp():
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(3)
        server = pool.submit(serve_ami, listener)
        with connect("agent", "fake", port=listener.getsockname()[1]) as client:
            assert client.ping() == "Pong"
            events = client.queue_status("support")
            assert [e["Event"] for e in events] == ["QueueParams", "QueueMember"]
            assert events[0]["Calls"] == "0"
        server.result()
