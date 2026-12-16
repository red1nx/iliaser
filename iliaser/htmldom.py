"""Winziger DOM-Baum auf Basis von html.parser (Standardbibliothek)."""
from __future__ import annotations

from html.parser import HTMLParser
from typing import Callable, Iterator

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
        "param", "source", "track", "wbr"}
# Implizites Schließen: neues Tag -> (offene Tags, die geschlossen werden, Grenzen)
AUTO_CLOSE = {
    "li": ({"li"}, {"ul", "ol"}),
    "option": ({"option"}, {"select"}),
    "tr": ({"tr"}, {"table", "tbody", "thead"}),
    "td": ({"td", "th"}, {"tr"}),
    "th": ({"td", "th"}, {"tr"}),
    "p": ({"p"}, {"div", "section", "td", "li"}),
}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict | None = None, parent: "Node | None" = None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list["Node | str"] = []
        self.parent = parent

    # --- Abfragen ----------------------------------------------------------
    @property
    def classes(self) -> set[str]:
        return set(self.attrs.get("class", "").split())

    def has_class(self, *names: str) -> bool:
        c = self.classes
        return all(n in c for n in names)

    def get(self, name: str, default: str | None = None) -> str | None:
        return self.attrs.get(name, default)

    def iter(self) -> Iterator["Node"]:
        for ch in self.children:
            if isinstance(ch, Node):
                yield ch
                yield from ch.iter()

    def find_all(self, tag: str | None = None, cls: str | None = None,
                 pred: Callable[["Node"], bool] | None = None) -> list["Node"]:
        out = []
        for n in self.iter():
            if tag and n.tag != tag:
                continue
            if cls and cls not in n.classes:
                continue
            if pred and not pred(n):
                continue
            out.append(n)
        return out

    def find(self, tag: str | None = None, cls: str | None = None,
             pred: Callable[["Node"], bool] | None = None) -> "Node | None":
        for n in self.iter():
            if tag and n.tag != tag:
                continue
            if cls and cls not in n.classes:
                continue
            if pred and not pred(n):
                continue
            return n
        return None

    def ancestors(self) -> Iterator["Node"]:
        p = self.parent
        while p is not None:
            yield p
            p = p.parent

    def text(self) -> str:
        parts: list[str] = []
        self._collect(parts)
        return " ".join(" ".join(parts).split())

    def _collect(self, parts: list[str]) -> None:
        for ch in self.children:
            if isinstance(ch, str):
                parts.append(ch)
            elif ch.tag not in ("script", "style"):
                ch._collect(parts)

    def __repr__(self) -> str:
        return f"<{self.tag} {self.attrs.get('class', '')}>"


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        rule = AUTO_CLOSE.get(tag)
        if rule:
            targets, barriers = rule
            n = self.cur
            while n is not self.root and n.tag not in barriers:
                if n.tag in targets:
                    self.cur = n.parent
                    break
                n = n.parent
        node = Node(tag, {k: (v if v is not None else "") for k, v in attrs}, self.cur)
        self.cur.children.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        node = Node(tag, {k: (v if v is not None else "") for k, v in attrs}, self.cur)
        self.cur.children.append(node)

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root:
            if n.tag == tag:
                self.cur = n.parent
                return
            n = n.parent
        # unpassendes End-Tag ignorieren

    def handle_data(self, data):
        if data:
            self.cur.children.append(data)


def parse(html: str) -> Node:
    b = _Builder()
    b.feed(html)
    b.close()
    return b.root
