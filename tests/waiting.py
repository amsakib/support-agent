import time
from collections.abc import Callable


def wait_until(condition: Callable[[], bool], seconds: float = 15) -> None:
    """For things another process does. The limit is only for a test that fails: a
    test that passes goes on as soon as the condition is true."""
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError(f"still not true after {seconds} seconds")
        time.sleep(0.01)
