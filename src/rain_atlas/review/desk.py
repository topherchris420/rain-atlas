"""Build a self-contained preview. No customer data is embedded in this file."""

from __future__ import annotations

import base64
import hashlib
import json
from importlib.resources import files

from .actions import examples, sample_update


def _hash(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def render_desk() -> bytes:
    def asset(name: str) -> str:
        return files(__package__).joinpath(name).read_text(encoding="utf-8")

    samples = json.dumps([v.decode("ascii") for v in (*examples(), sample_update())]).replace("<", r"\u003c")
    css = asset("desk.css")
    script = asset("preview.js") + "\n" + asset("desk.js").replace("/*CONTROLS*/", samples)
    page = (
        asset("desk.html")
        .replace("STYLE_HASH", _hash(css))
        .replace("SCRIPT_HASH", _hash(script))
        .replace("/*STYLE*/", css)
        .replace("/*APP*/", script)
    )
    return page.encode("utf-8")
