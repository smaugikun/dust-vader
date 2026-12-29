"""Xiaomi account access for the desktop setup panel.

The cloud calls follow Piotr Machowski's Xiaomi-cloud-tokens-extractor.
"""

import base64
import hashlib
import json
import os
import sys
import time
from collections.abc import Callable
from typing import Any

import requests
from Crypto.Cipher import ARC4

from controller.robot import CONFIG
from controller.settings import replace_json

SERVERS = ["de", "cn", "us", "ru", "tw", "sg", "in", "i2"]
CAMERA_CONNECTIONS = {1: "tutk", 3: "agora", 4: "cs2", 6: "mtp"}
USER_AGENT = "vacuum-drive APP/com.xiaomi.mihome APPV/10.5.201"


class Cloud:
    def __init__(self) -> None:
        self._session = requests.Session()
        self._session.headers["User-Agent"] = USER_AGENT
        self.user_id = ""
        self.pass_token = ""
        self._security = b""
        self._service_token = ""

    def login(self, show_qr: Callable[[bytes], None]) -> None:
        page = self._account_json(
            "https://account.xiaomi.com/longPolling/loginUrl",
            {
                "_qrsize": "480",
                "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue",
                "callback": "https://sts.api.io.mi.com/sts",
                "_hasLogo": "false",
                "sid": "xiaomiio",
                "serviceParam": "",
                "_locale": "en_GB",
                "_dc": str(int(time.time() * 1000)),
            },
        )
        picture = self._session.get(page["qr"], timeout=15)
        picture.raise_for_status()
        show_qr(picture.content)
        account = self._wait_for_login(page["lp"], time.monotonic() + int(page["timeout"]))

        self.user_id = str(account["userId"])
        self.pass_token = account["passToken"]
        self._security = base64.b64decode(account["ssecurity"])
        answer = self._session.get(account["location"], timeout=15)
        answer.raise_for_status()
        token = answer.cookies.get("serviceToken")
        if not token:
            sys.exit("Xiaomi accepted the login but gave no access. Run this again.")
        self._service_token = token

    def vacuums(self, server: str) -> list[dict[str, Any]]:
        own = self._api(
            server,
            "/v2/homeroom/gethome",
            {
                "fg": True,
                "fetch_share": True,
                "fetch_share_dev": True,
                "limit": 300,
                "app_ver": 7,
            },
        )
        homes = [(home["id"], self.user_id) for home in own.get("homelist") or []]
        shared = self._api(server, "/v2/user/get_device_cnt", {"fetch_own": True, "fetch_share": True})
        homes += [
            (h["home_id"], h["home_owner"]) for h in (shared.get("share") or {}).get("share_family") or []
        ]

        found = []
        for home, owner in homes:
            devices = self._api(
                server,
                "/v2/home/home_device_list",
                {
                    "home_owner": int(owner),
                    "home_id": int(home),
                    "limit": 200,
                    "get_split_device": True,
                    "support_smart_home": True,
                },
            )
            found += [d for d in devices.get("device_info") or [] if ".vacuum." in d.get("model", "")]
        return found

    def camera_connection(self, server: str, did: str) -> str:
        """Which video connection the device offers, or why it offers none."""
        answer = self._call(
            server,
            "/v2/device/miss_get_vendor",
            {
                "app_pubkey": os.urandom(32).hex(),
                "did": did,
                "support_vendors": "TUTK_CS2_MTP",
            },
        )
        vendor = ((answer.get("result") or {}).get("vendor") or {}).get("vendor")
        if vendor is None:
            return f"none ({answer.get('code')}: {answer.get('message')})"
        return CAMERA_CONNECTIONS.get(vendor, f"unknown ({vendor})")

    def _account_json(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        answer = self._session.get(url, params=params, timeout=15)
        answer.raise_for_status()
        return json.loads(answer.text.replace("&&&START&&&", ""))

    def _wait_for_login(self, url: str, deadline: float) -> dict[str, Any]:
        while time.monotonic() < deadline:
            try:
                answer = self._session.get(url, timeout=10)
            except requests.Timeout:
                continue
            if answer.ok:
                account = json.loads(answer.text.replace("&&&START&&&", ""))
                if account.get("ssecurity") and account.get("location"):
                    return account
            time.sleep(1)
        sys.exit("Nobody logged in in time. Run this again for a new QR code.")

    def _api(self, server: str, path: str, data: dict[str, Any]) -> dict[str, Any]:
        return self._call(server, path, data).get("result") or {}

    def _call(self, server: str, path: str, data: dict[str, Any]) -> dict[str, Any]:
        nonce = os.urandom(8) + int(time.time() / 60).to_bytes(4, "big")
        key = hashlib.sha256(self._security + nonce).digest()

        def sign(fields: dict[str, str]) -> str:
            parts = ["POST", path, *(f"{k}={v}" for k, v in fields.items()), base64.b64encode(key).decode()]
            return base64.b64encode(hashlib.sha1("&".join(parts).encode()).digest()).decode()

        fields = {"data": json.dumps(data)}
        fields["rc4_hash__"] = sign(fields)
        fields = {k: base64.b64encode(_rc4(key, v.encode())).decode() for k, v in fields.items()}
        fields["signature"] = sign(fields)
        fields["ssecurity"] = base64.b64encode(self._security).decode()
        fields["_nonce"] = base64.b64encode(nonce).decode()

        host = "api.io.mi.com" if server == "cn" else f"{server}.api.io.mi.com"
        answer = self._session.post(
            f"https://{host}/app{path}",
            data=fields,
            headers={
                "Accept-Encoding": "identity",
                "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2",
                "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4",
            },
            cookies={
                "userId": self.user_id,
                "yetAnotherServiceToken": self._service_token,
                "serviceToken": self._service_token,
                "locale": "en_GB",
                "channel": "MI_APP_STORE",
            },
            timeout=20,
        )
        answer.raise_for_status()
        return json.loads(_rc4(key, base64.b64decode(answer.text)))


def _rc4(key: bytes, data: bytes) -> bytes:
    cipher = ARC4.new(key, drop=1024)
    return cipher.encrypt(data)


def save_config(config: dict[str, Any]) -> None:
    """Replace the file only after the new configuration is completely written."""
    replace_json(CONFIG, config)
