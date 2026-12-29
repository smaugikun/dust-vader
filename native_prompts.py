"""Play only the documented, parameter-free prompts from the installed Xiaomi voice pack."""

from robot import RobotError


def play_preview(robot):
    service, action = 2, 27
    request = {"did": f"call-{service}-{action}", "siid": service, "aiid": action, "in": []}
    reply = robot._call("action", request, timeout=1, tries=1)
    if reply.get("code") != 0:
        raise RobotError(f"Voice preview refused with code {reply.get('code')}")
