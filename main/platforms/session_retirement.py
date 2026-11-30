"""Completion receipts for workspace-owned terminal and assistant workers."""
from concurrent.futures import Future
import threading
import time


def start_session_worker(name, work, *, daemon=False):
    completion = Future()

    def run():
        try:
            work()
        except Exception as exc:
            completion.set_exception(exc)
        else:
            completion.set_result(None)

    thread = threading.Thread(target=run, name=name, daemon=daemon)
    thread.start()
    return completion


def pending_retirements(completions):
    """Keep failed retirements so a later save cannot skip their error."""
    return [completion for completion in completions
            if not completion.done() or completion.exception() is not None]


def wait_for_sessions(completions, *, timeout=12.0):
    deadline = time.monotonic() + timeout
    for completion in completions:
        try:
            completion.result(timeout=max(0.0, deadline - time.monotonic()))
        except TimeoutError as exc:
            raise TimeoutError("A project session did not finish stopping.") from exc
