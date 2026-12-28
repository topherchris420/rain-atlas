"""Build a self-contained, network-disabled verifier from the installed release's assets."""

import base64
import hashlib
from importlib.resources import files


def _hash(text):
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode("ascii")


def verifier():
    root = files("atlas_audit") / "assets"
    style = (root / "verify.css").read_text(encoding="utf-8")
    script = (root / "verify.js").read_text(encoding="utf-8")
    page = (root / "verify.html").read_text(encoding="utf-8")
    return (
        page.replace("@STYLE_HASH@", _hash(style))
        .replace("@SCRIPT_HASH@", _hash(script))
        .replace("@STYLE@", style)
        .replace("@SCRIPT@", script)
        .encode("utf-8")
    )
