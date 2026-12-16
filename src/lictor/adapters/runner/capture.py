"""What survives of a stream a process writes: its head and its tail, cut on line breaks.

Only the standard library: the service guard imports it, and starts with nothing else of Lictor.
"""

from collections import deque

# What survives of each stream: the first MiB and the last 15. The start says how a command began
# and the end how it finished; a stream of JSON lines needs both, and never half a line.
HEAD_BYTES = 1 << 20
TAIL_BYTES = 15 << 20


class Capture:
    """Keep the head and the tail of a stream, counting what falls in between."""

    def __init__(self) -> None:
        self.head = bytearray()
        self.tail: deque[bytes] = deque()
        self.tail_size = 0
        self.total = 0

    def add(self, data: bytes) -> None:
        self.total += len(data)
        room = HEAD_BYTES - len(self.head)
        if room > 0:
            self.head += data[:room]
            data = data[room:]
        if not data:
            return
        self.tail.append(data)
        self.tail_size += len(data)
        while self.tail_size - len(self.tail[0]) >= TAIL_BYTES:
            self.tail_size -= len(self.tail.popleft())

    def text(self) -> str:
        tail = b"".join(self.tail)[-TAIL_BYTES:]
        head = bytes(self.head)
        if self.total > len(head) + len(tail):
            # Cut on line breaks, so that no line reaches the result in pieces. A piece with no
            # line break stays raw: progress redrawn with `\r` is still the only clue it holds.
            if b"\n" in head:
                head = head[: head.rfind(b"\n") + 1]
            if b"\n" in tail:
                tail = tail[tail.find(b"\n") + 1 :]
            omitted = self.total - len(head) - len(tail)
            if head and not head.endswith(b"\n"):
                head += b"\n"
            head += f"[… {omitted} bytes omitidos …]\n".encode()
        return (head + tail).decode("utf-8", errors="replace")
