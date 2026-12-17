"""Bus de eventos en memoria: el runner publica, la página en vivo consume (SSE)."""
import json, threading, time
from bisect import bisect_left
from collections import deque

MAX_CONSOLE_EVENTS = 2000
_CONSOLE_PRUNE_BATCH = 256


class EventBus:
    def __init__(self):
        self.events = []
        self._event_sequences = []
        self._next_sequence = 0
        self._console_sequences = deque()
        self.cond = threading.Condition()

    def emit(self, type_, **data):
        ev = dict(data)
        if "type" in ev:
            ev["rtype"] = ev.pop("type")
        ev["type"] = type_
        ev["ts"] = time.time()
        with self.cond:
            sequence = self._next_sequence
            self._next_sequence += 1
            self.events.append(ev)
            self._event_sequences.append(sequence)
            if type_ == "console":
                self._console_sequences.append(sequence)
                if len(self._console_sequences) > MAX_CONSOLE_EVENTS:
                    expired = set(
                        self._console_sequences.popleft()
                        for _ in range(_CONSOLE_PRUNE_BATCH)
                    )
                    retained = [
                        (event_sequence, event)
                        for event_sequence, event in zip(
                            self._event_sequences, self.events
                        )
                        if event_sequence not in expired
                    ]
                    self._event_sequences = [item[0] for item in retained]
                    self.events = [item[1] for item in retained]
            self.cond.notify_all()

    def stream(self):
        yield ": connected\n\n"
        cursor = 0
        while True:
            with self.cond:
                if cursor >= self._next_sequence:
                    self.cond.wait(timeout=15)
                index = bisect_left(self._event_sequences, cursor)
                batch = self.events[index:]
                cursor = self._next_sequence
            if not batch:
                yield ": keepalive\n\n"
            for ev in batch:
                yield f"data: {json.dumps(ev, default=str)}\n\n"


bus = EventBus()
