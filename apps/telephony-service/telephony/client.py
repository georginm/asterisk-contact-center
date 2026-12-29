"""Synchronous AMI client for the local Asterisk lab, one action at a time."""

import os
import socket
from collections.abc import Generator
from contextlib import contextmanager
from getpass import getpass
from uuid import uuid4

from telephony.protocol import parse_message, serialize_message
from telephony.transport import AMITransport

END = b"\r\n\r\n"


class AMIError(Exception):
    """Asterisk rejected an action or sent an unexpected response."""


class AMIClient:
    def __init__(self, transport: AMITransport):
        self._transport = transport

    def _read_for(self, action_id: str) -> dict[str, str]:
        while True:
            message = parse_message(self._transport.read_until(END))
            if message.get("ActionID") == action_id:
                return message
            # A separate event listener would be needed for unsolicited events.
            if "Response" in message:
                raise AMIError("Unexpected ActionID in response")

    def _action(self, action: str, **fields: str) -> dict[str, str]:
        action_id = uuid4().hex
        request = {"Action": action, "ActionID": action_id, **fields}
        self._transport.send(serialize_message(request))
        response = self._read_for(action_id)
        expected = "Goodbye" if action == "Logoff" else "Success"
        if response.get("Response") != expected:
            reason = response.get("Message", "Unexpected response")
            raise AMIError(f"{action}: {reason}")
        return response

    def login(self, username: str, secret: str) -> None:
        if not username.strip() or not secret:
            raise ValueError("AMI credentials are required")
        self._action("Login", Username=username, Secret=secret, Events="off")

    def ping(self) -> str:
        response = self._action("Ping")
        if response.get("Ping") != "Pong":
            raise AMIError("Missing Pong")
        return response["Ping"]

    def queue_status(self, queue: str) -> list[dict[str, str]]:
        if not queue.strip():
            raise ValueError("Queue name is required")
        response = self._action("QueueStatus", Queue=queue)
        events = []
        while True:
            event = self._read_for(response["ActionID"])
            if event.get("Event") == "QueueStatusComplete":
                return events
            if "Event" not in event:
                raise AMIError("Expected a QueueStatus event")
            events.append(event)

    def logoff(self) -> None:
        self._action("Logoff")


@contextmanager
def connect(
    username: str, secret: str, *, port: int = 5038, timeout: float = 5
) -> Generator[AMIClient, None, None]:
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        transport = AMITransport(sock)
        banner = transport.read_until(b"\r\n")
        if not banner.startswith(b"Asterisk Call Manager/"):
            raise AMIError("Unexpected AMI banner")
        client = AMIClient(transport)
        client.login(username, secret)
        yield client
        # On failure the socket closes directly, preserving the original error.
        client.logoff()


def main() -> None:
    username = os.getenv("AMI_USERNAME") or input("AMI username: ")
    secret = os.getenv("AMI_SECRET") or getpass("AMI secret: ")
    with connect(username, secret) as client:
        print("Ping:", client.ping())
        events = client.queue_status("support")
        for event in events:
            if event["Event"] == "QueueParams":
                print(f"Queue: {event['Queue']} | Calls: {event['Calls']}")
        print("Members:", sum(e["Event"] == "QueueMember" for e in events))
        if not any(e["Event"] == "QueueParams" for e in events):
            print("No QueueParams returned for support")


if __name__ == "__main__":
    main()
