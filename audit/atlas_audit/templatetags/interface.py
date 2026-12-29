"""Small local icon set and non-authoritative display formatting."""

from django import template
from django.utils.html import format_html

register = template.Library()

PATHS = {
    "overview": "M3 3h7v8H3z M14 3h7v5h-7z M3 15h7v6H3z M14 12h7v9h-7z",
    "builds": "M8 4H5v17h14V4h-3 M9 3h6v4H9z M8 14l3 3 5-6",
    "suites": "M3 7l9-4 9 4-9 4z M3 12l9 4 9-4 M3 17l9 4 9-4",
    "support": "M3 4h18v13H9l-5 4V4 M8 10l3 3 5-5",
    "controls": "M12 2l8 3v6q0 7-8 11Q4 18 4 11V5z M10 9v6 M14 9v6",
    "log": "M5 3h14v18H5z M9 8h6 M9 12h6 M9 16h3",
    "usage": "M4 20V10 M11 20V4 M18 20v-7",
    "team": "M11 8a4 4 0 1 0 0 .1 M1 20v-1a6 5 0 0 1 12 0v1 M15 4a4 4 0 0 1 0 8 M17 15q5 0 5 5",
    "connect": "M8 5l-7 7 7 7 M16 5l7 7-7 7 M10 21l4-18",
    "logout": "M10 4H4v16h6 M10 12h11 M16 7l5 5-5 5",
    "right": "M9 6l6 6-6 6",
    "arrow": "M3 12h17 M14 6l6 6-6 6",
    "left": "M15 6l-6 6 6 6",
    "down": "M6 9l6 6 6-6",
    "updown": "M7 9l5-5 5 5 M7 15l5 5 5-5",
    "search": "M17 10a7 7 0 1 0 0 .1 M15 15l6 6",
    "clock": "M22 12a10 10 0 1 0 0 .1 M12 6v6l4 2",
    "pause": "M22 12a10 10 0 1 0 0 .1 M10 9v6 M14 9v6",
    "yes": "M22 12a10 10 0 1 0 0 .1 M7 12l3 3 7-7",
    "shield": "M12 2l8 3v6q0 7-8 11Q4 18 4 11V5z M8 12l3 3 5-6",
    "hash": "M10 3L6 21 M18 3l-4 18 M4 9h17 M3 15h17",
    "key": "M22 8a6 6 0 1 0-11 3L2 20v2h5v-3h3v-3l3-3a6 6 0 0 0 9-5 M17 7h.1",
    "workspace": "M4 22V3h11v19 M15 10h5v12 M8 8h3 M8 12h3 M8 16h3 M2 22h20",
    "external": "M10 5H4v15h15v-6 M13 4h7v7 M9 15L20 4",
    "download": "M12 3v12 M7 10l5 5 5-5 M4 15v5h16v-5",
    "upload": "M12 15V3 M7 8l5-5 5 5 M4 15v5h16v-5",
    "copy": "M9 9h12v12H9z M15 5V3H3v12h2",
    "info": "M22 12a10 10 0 1 0 0 .1 M12 11v6 M12 7v.3",
    "lock": "M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3 M12 14v3",
    "menu": "M3 6h18 M3 12h18 M3 18h18",
    "close": "M5 5l14 14 M5 19L19 5",
    "plus": "M12 4v16 M4 12h16",
    "activity": "M2 12h5l3-8 4 16 3-8h5",
    "alert": "M12 3l10 17H2z M12 9v4 M12 16v.2",
}


@register.simple_tag
def icon(name):
    return format_html(
        '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" '
        'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="{}"/></svg>',
        PATHS[name],
    )


@register.filter
def brief(value):
    value = str(value).removeprefix("sha256:")
    return value if len(value) < 21 else f"{value[:10]}…{value[-6:]}"


@register.filter
def title_event(value):
    fields = str(value).split(".")
    fields[0] = {"run": "Build", "key": "Credential", "screening": "Batch"}.get(fields[0], fields[0])
    return " ".join(fields).replace("_", " ").capitalize()


@register.filter
def initials(value):
    return "".join(s[0] for s in str(value).split()[:2]).upper()


@register.filter
def pretty(value):
    return f"{value:,}" if isinstance(value, int) else value
