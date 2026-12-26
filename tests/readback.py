"""Submit the read-back form the way a browser would (E1-T4)."""

from html.parser import HTMLParser


class _Form(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values: dict[str, str] = {}
        self._select: str | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "input" and a.get("name"):
            kind = a.get("type", "text")
            if kind in ("checkbox", "radio") and "checked" not in a:
                return
            self.values[a["name"]] = a.get("value", "on")
        elif tag == "select":
            self._select = a.get("name")
            self.values[self._select] = ""
        elif tag == "option" and self._select and "selected" in a:
            self.values[self._select] = a.get("value", "")

    def handle_endtag(self, tag):
        if tag == "select":
            self._select = None


def read_back_fields(page: str) -> dict[str, str]:
    """What the browser would send from the read-back form in `page`."""
    assert 'id="read-back"' in page, "no read-back card in this response"
    parser = _Form()
    parser.feed(page.split('id="read-back"', 1)[1])
    return parser.values


def confirm_facts(client, page: str, **changes):
    """Answer the read-back in `page`, changing the fields given."""
    return client.post(
        "/screen/facts", data={**read_back_fields(page), **changes}
    )
