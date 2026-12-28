def parse_message(data: bytes) -> dict[str, str]:
    message = data.decode("utf-8")
    lines = message.splitlines()

    fields = {}

    for line in lines:
        key, separator, value = line.partition(":")
        key = key.strip()
        if not separator:
            raise ValueError(f"Invalid line: {line}")
        elif not key:
            raise ValueError(f"Invalid key: {key}")
        fields[key] = value.strip()

    return fields


def serialize_message(fields: dict[str, str]) -> bytes:
    lines = []

    for key, value in fields.items():
        if not key.strip() or any(c in key for c in "\r\n:"):
            raise ValueError(f"Invalid key: {key!r}")

        if any(c in value for c in "\r\n"):
            raise ValueError(f"Invalid value for key '{key}'")

        lines.append(f"{key.strip()}: {value}")

    message = "\r\n".join(lines) + "\r\n\r\n"
    return message.encode("utf-8")
