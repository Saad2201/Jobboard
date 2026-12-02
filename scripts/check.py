"""Check the static links and the browser-rendered default view before deploying."""
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

class Board(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cards = []
        self.links = []
        self.filters = None
        self.current = None

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        if attrs.get("id") == "filters":
            self.filters = "hidden" not in attrs
        if tag == "article":
            self.current = attrs
            self.cards.append(attrs)
        if tag == "a" and self.current is not None:
            self.links.append(attrs["href"])
            assert attrs["href"] == self.current["data-id"]
            assert urlsplit(attrs["href"]).scheme == "https"

    def handle_endtag(self, tag):
        if tag == "article":
            self.current = None

dom = Board()
dom.feed(Path(sys.argv[1]).read_text(encoding="utf-8"))
assert dom.filters is True, "The interactive filters did not start"
assert dom.cards and len(dom.cards) == len(dom.links) == len(set(dom.links))
for card in dom.cards:
    assert ("hidden" not in card) == (card["data-status"] in ("Employer listing", "Portal listing"))
print(f"Verified {len(dom.links)} unique application/source links and the default view")
