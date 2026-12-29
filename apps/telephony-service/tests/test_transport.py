import socket
from unittest.mock import Mock, call

import pytest

from telephony.transport import AMITransport

END = b"\r\n\r\n"


@pytest.fixture
def connection():
    return Mock(spec=socket.socket)


def test_send(connection):
    data = b"Action: Ping\r\n\r\n"
    AMITransport(connection).send(data)
    connection.sendall.assert_called_once_with(data)


@pytest.mark.parametrize(
    "chunks",
    [
        [b"Ping: Pong\r\n\r\n"],
        [b"Ping: Po", b"ng\r\n\r\n"],
        [b"Ping: Pong\r\n\r", b"\n"],
    ],
)
def test_read_until(connection, chunks):
    connection.recv.side_effect = chunks

    result = AMITransport(connection).read_until(END)

    assert isinstance(result, bytes)
    assert result == b"Ping: Pong"


def test_preserves_next_message(connection):
    connection.recv.return_value = b"A\r\n\r\nB\r\n\r\n"
    transport = AMITransport(connection)

    assert transport.read_until(END) == b"A"
    assert transport.read_until(END) == b"B"

    connection.recv.assert_called_once_with(4096)


def test_incomplete_message(connection):
    connection.recv.side_effect = [b"Ping: Po", b""]

    with pytest.raises(EOFError):
        AMITransport(connection).read_until(END)


def test_empty_delimiter(connection):
    with pytest.raises(ValueError):
        AMITransport(connection).read_until(b"")

    connection.recv.assert_not_called()


@pytest.mark.parametrize("size", [0, -1])
def test_invalid_limit(connection, size):
    with pytest.raises(ValueError):
        AMITransport(connection, max_buffer_size=size)


def test_exact_limit(connection):
    connection.recv.side_effect = [b"Ping", END]
    transport = AMITransport(connection, max_buffer_size=8)

    assert transport.read_until(END) == b"Ping"
    assert connection.recv.call_args_list == [call(8), call(4)]


def test_full_buffer_without_delimiter(connection):
    connection.recv.side_effect = [b"12345678"]
    transport = AMITransport(connection, max_buffer_size=8)

    with pytest.raises(BufferError):
        transport.read_until(END)

    connection.recv.assert_called_once_with(8)
