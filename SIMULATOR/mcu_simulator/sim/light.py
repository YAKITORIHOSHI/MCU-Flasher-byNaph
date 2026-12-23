"""Convert fast signal changes into a stable light level for the canvas."""

from collections import deque
from itertools import pairwise


class LightOutput:
    def __init__(self, frequency: int = 16_000_000, seconds: float = 0.060):
        self._window = round(frequency * seconds)
        self._steps = deque(maxlen=512)

    def clear(self) -> None:
        self._steps.clear()

    def record(self, cycles: int, level: float) -> None:
        steps = self._steps
        if steps:
            previous, _ = steps[-1]
            if cycles < previous:
                steps.clear()
            elif cycles == previous:
                steps.pop()
        if not steps or level != steps[-1][1]:
            steps.append((cycles, level))

    def brightness_at(self, cycles: int) -> float:
        steps = self._steps
        if not steps:
            return 0.0
        if cycles < steps[-1][0]:
            level = steps[-1][1]
            steps.clear()
            steps.append((cycles, level))
            return level
        cutoff = cycles - self._window
        while len(steps) > 1 and steps[1][0] <= cutoff:
            steps.popleft()
        last_cycle, last_level = steps[-1]
        # Slow digital on/off changes should stay sharp, including the Blink sketch.
        if len(steps) < 4:
            return last_level
        start = max(cutoff, steps[0][0])
        light = sum((end - max(begin, start)) * level for (begin, level), (end, _) in pairwise(steps))
        return (light + (cycles - last_cycle) * last_level) / (cycles - start)

    def lowest_at(self, cycles: int, default: float) -> float:
        """The lowest level within the window, so a dip shorter than a screen frame still shows."""
        steps = self._steps
        while len(steps) > 1 and steps[1][0] <= cycles - self._window:
            steps.popleft()
        return min((level for _, level in steps), default=default)
