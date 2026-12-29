"""What the window and the phone page share: the commands, and how sticks are read."""

from controller.robot import FORWARD, LEFT, RIGHT, Button

TURN_AROUND = "turn around"
CANCEL = "cancel"
HOME = "go home"
HUNT = "hunt"
STOP = "stop"
VOICE_COMMANDS = ("source", "talk", "voice", "language", "announce", "louder", "quieter", "test")


def sticks_to_buttons(left: tuple[float, float], right_x: float) -> dict[Button, float]:
    """Left stick up drives, right stick sideways turns. Axes go from -1 to 1, down is positive."""
    x, y = left
    buttons = {}
    if y < -0.4 and abs(x) < 2 * -y:
        buttons[FORWARD] = 1.0
    if abs(right_x) > 0.25:
        buttons[RIGHT if right_x > 0 else LEFT] = abs(right_x)
    return buttons


def together(*sources: dict[Button, float]) -> dict[Button, float]:
    """Everything wanted at once. Left and right cancel each other out."""
    wanted: dict[Button, float] = {}
    for source in sources:
        for button, strength in source.items():
            wanted[button] = max(strength, wanted.get(button, 0.0))
    if LEFT in wanted and RIGHT in wanted:
        del wanted[LEFT], wanted[RIGHT]
    return wanted


class PullBack:
    """Counts each pull back of a stick once, until it is let go."""

    def __init__(self) -> None:
        self._pulled = False

    def just_pulled(self, pull: float) -> bool:
        before = self._pulled
        self._pulled = pull > 0.7 or (before and pull >= 0.4)
        return self._pulled and not before
