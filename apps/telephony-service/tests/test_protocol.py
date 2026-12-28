import pytest

from telephony.protocol import parse_message, serialize_message


def test_parse_valid_message():
    bytes_message = b"Event: QueueParams\r\nQueue: support\r\nCalls: 0"
    expected_output = {"Event": "QueueParams", "Queue": "support", "Calls": "0"}
    assert parse_message(bytes_message) == expected_output


@pytest.mark.parametrize(
    "bytes_message, expected_error",
    [
        (b"invalid message", "Invalid line: invalid message"),
        (b": invalid", "Invalid key: "),
    ],
)
def test_parse_invalid_message(bytes_message, expected_error):
    with pytest.raises(ValueError, match=expected_error):
        parse_message(bytes_message)


def test_serialize_valid_message():
    fields = {"Action": "Ping", "ActionID": "12345"}
    expected_output = b"Action: Ping\r\nActionID: 12345\r\n\r\n"
    assert serialize_message(fields) == expected_output


@pytest.mark.parametrize(
    "fields, expected_error",
    [
        ({"": "value"}, "Invalid key: "),
        ({"Key": "value\nwith newline"}, "Invalid value for key 'Key'"),
        ({"Key:WithColon": "value"}, "Invalid key: 'Key:WithColon'"),
        ({"   ": "value"}, "Invalid key"),
        ({"Key": "value\r\n"}, "Invalid value"),
    ],
)
def test_serialize_invalid_message(fields, expected_error):
    with pytest.raises(ValueError, match=expected_error):
        serialize_message(fields)
