"""Automatic, read-only Xiaomi map refresh. No camera, motor or settings commands."""

import base64
import json
from urllib.parse import urlparse

import requests

from controller.robot import CONFIG, LOGS, Robot
from hunt.exploration import room_inventory
from hunt.floorplan import FloorPlan
from setup.get_token import Cloud


def download(obj):
    cfg = json.loads(CONFIG.read_bytes())
    c = Cloud()
    c.user_id = str(cfg["user_id"])
    if obj.split("/")[1] != str(cfg["did"]):
        raise ValueError("device")
    response = c._session.get(
        "https://account.xiaomi.com/pass/serviceLogin",
        params={"sid": "xiaomiio", "_json": "true"},
        cookies={"userId": c.user_id, "passToken": cfg["pass_token"]},
        timeout=10,
    )
    account = json.loads(response.text.removeprefix("&&&START&&&"))
    if not account.get("ssecurity"):
        raise ValueError("login")
    c._security = base64.b64decode(account["ssecurity"])
    loc = account["location"]
    if urlparse(loc).scheme != "https" or not urlparse(loc).hostname.endswith((".mi.com", ".xiaomi.com")):
        raise ValueError("login host")
    token = c._session.get(loc, timeout=10).cookies.get("serviceToken")
    if not token:
        raise ValueError("session")
    c._service_token = token
    reply = c._call(
        cfg["server"], "/v2/home/get_interim_file_url_pro", {"obj_name": obj, "did": str(cfg["did"])}
    )
    if reply.get("code") != 0:
        raise ValueError("url", reply.get("code"))
    url = reply["result"]["url"]
    if not (urlparse(url).hostname.endswith((".xiaomi.com", ".mi.com")) and url.startswith("https://")):
        raise ValueError("map host")
    data = requests.get(url, timeout=15, allow_redirects=False)
    data.raise_for_status()
    from hunt.xiaomi_parser_adapter import decrypt

    raw = data.json()
    return json.loads(
        decrypt(base64.urlsafe_b64decode(raw["data"] + "===").hex(), cfg["model"][-16:], str(cfg["did"]))
    )


def build(m, inventory, map_id):
    uid, names = inventory
    if not names or uid is None or m["map_id"] != map_id:
        raise ValueError("Map changed")
    if {r["id"]: r["room_name"].strip() for r in m["room_attrs"]} != names:
        raise ValueError("Room mismatch")
    keys = "map_id origin_x origin_y width height resolution map_data fb_regions fb_walls"
    data = {k: m[k] for k in keys.split()}
    data.update(
        uid=uid,
        names={str(k): v for k, v in names.items()},
        openings=[
            [room["room_id"], line["segment"]]
            for room in m["map_3d_info"]["rooms"]
            for line in room["lines"]
            if line["type"] == 1
        ],
    )
    plan = FloorPlan(data, inventory)
    if any(plan.room_at(r["name_pos_x"], r["name_pos_y"]) != r["id"] for r in m["room_attrs"]):
        raise ValueError("Unverified room coordinates")
    return plan, data


def refresh(brain, log):
    """Only enable a newly verified map for hunts started after refresh."""
    from contextlib import closing

    try:
        with closing(Robot.from_config()) as robot:
            inventory = brain.inventory
            obj, map_id = robot.get((10, 1), (10, 6))
            _, data = build(download(json.loads(obj)["obj_name"]), inventory, map_id)
            if robot.get((10, 6))[0] != map_id or room_inventory(robot) != inventory:
                raise ValueError("Active map changed")
            LOGS.mkdir(exist_ok=True)
            file = LOGS / "xiaomi-floor.json"
            tmp = file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(file)
            brain.map_ready = True
            log.add("Floor refreshed", rooms=len(inventory[1]))
    except Exception as exc:
        log.add("Map unavailable", kind=type(exc).__name__)
