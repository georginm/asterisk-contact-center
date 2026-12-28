import socket


class AMITransport:
    def __init__(self, connection: socket.socket, max_buffer_size: int = 64 * 1024):
        if max_buffer_size <= 0:
            raise ValueError("max_buffer_size must be positive")

        self._connection = connection
        self._max_buffer_size = max_buffer_size
        self._buffer = bytearray()

    def send(self, data: bytes) -> None:
        self._connection.sendall(data)

    def read_until(self, delimiter: bytes) -> bytes:
        if not delimiter:
            raise ValueError("Delimiter cannot be empty")

        while True:
            index = self._buffer.find(delimiter)
            if index != -1:
                result = bytes(self._buffer[:index])
                del self._buffer[: index + len(delimiter)]
                return result

            remaining = self._max_buffer_size - len(self._buffer)
            if remaining <= 0:
                raise BufferError("AMI buffer full without delimiter")

            data = self._connection.recv(min(4096, remaining))
            if not data:
                raise EOFError("Connection closed before delimiter")
            self._buffer.extend(data)
