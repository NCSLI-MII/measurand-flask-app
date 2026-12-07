"""Jinja helpers shared by the HTML views and the admin."""

import re

from markupsafe import Markup, escape

_URL = re.compile(r"https?://[^\s,;]+")


def linkify(text):
    """Escape text and turn any http(s) URLs in it into links (for `sources`)."""
    if not text:
        return ""
    out, pos = [], 0
    for m in _URL.finditer(text):
        out.append(escape(text[pos:m.start()]))
        out.append(Markup('<a href="{0}">{0}</a>').format(m.group(0)))
        pos = m.end()
    out.append(escape(text[pos:]))
    return Markup("").join(out)
