"""What an agent did, step by step. Saved with every run and streamed while the agent works."""
from typing import Any, Callable, Dict

Step = Dict[str, Any]


class Trace(list):
    """The finished steps of one run. `notify` hears each step when it starts and when it ends:
    {"started": step} and {"step": step}."""

    def __init__(self, notify: Callable[[Dict[str, Step]], None] = lambda item: None):
        super().__init__()
        self._notify = notify

    def start(self, **step: Any) -> None:
        self._notify({"started": step})

    def append(self, step: Step) -> None:
        super().append(step)
        self._notify({"step": step})
