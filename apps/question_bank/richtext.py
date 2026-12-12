"""Structured rich text (ProseMirror/Tiptap-style JSON) with a strict whitelist.

Question content is never stored or rendered as raw HTML. Editors submit HTML,
which is parsed into a whitelisted JSON document; rendering escapes everything.
"""
from html import escape
from html.parser import HTMLParser

BLOCKS = {"paragraph", "heading", "bulletList", "orderedList", "blockquote", "table"}
ALIGNS = {"left", "center", "right", "justify"}
MARKS = {"bold", "italic", "underline"}
MAX_DEPTH = 8
MAX_TEXT = 50_000
EMPTY_DOC = {"type": "doc", "content": [{"type": "paragraph"}]}

_MARK_TAGS = {"strong": "bold", "b": "bold", "em": "italic", "i": "italic", "u": "underline"}
_VOID = {"br", "img", "hr", "input", "meta", "link"}
_DROP = {"script", "style", "iframe", "object", "embed", "template", "noscript"}


# ---------------------------------------------------------------- constructors
def from_plain(text):
    text = (text or "").strip()
    if not text:
        return {"type": "doc", "content": [{"type": "paragraph"}]}
    paras = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.rstrip()
        paras.append({"type": "paragraph", "content": [{"type": "text", "text": line}]} if line else {"type": "paragraph"})
    return {"type": "doc", "content": paras}


def is_empty(doc):
    return not plain_text(doc).strip() and not _has_image(doc)


def _has_image(node):
    if not isinstance(node, dict):
        return False
    if node.get("type") == "image":
        return True
    return any(_has_image(c) for c in node.get("content", []) or [])


# ---------------------------------------------------------------- plain text
def plain_text(doc):
    out = []

    def walk(node):
        t = node.get("type")
        if t == "text":
            out.append(node.get("text", ""))
        elif t == "hardBreak":
            out.append("\n")
        elif t == "image":
            out.append("[image]")
        elif t == "tableCell" or t == "tableHeader":
            for c in node.get("content", []) or []:
                walk(c)
            out.append(" | ")
        else:
            for c in node.get("content", []) or []:
                walk(c)
            if t in {"paragraph", "heading", "listItem", "tableRow", "blockquote"}:
                out.append("\n")

    if isinstance(doc, dict):
        walk(doc)
    return "".join(out).strip()


# ---------------------------------------------------------------- sanitising
def _clean_marks(marks):
    seen, out = set(), []
    for m in marks or []:
        t = m.get("type") if isinstance(m, dict) else None
        if t in MARKS and t not in seen:
            seen.add(t)
            out.append({"type": t})
    return out


def _clean_inline(node):
    t = node.get("type") if isinstance(node, dict) else None
    if t == "text":
        text = str(node.get("text", ""))[:MAX_TEXT]
        if not text:
            return None
        n = {"type": "text", "text": text}
        marks = _clean_marks(node.get("marks"))
        if marks:
            n["marks"] = marks
        return n
    if t == "hardBreak":
        return {"type": "hardBreak"}
    if t == "image":
        aid = str((node.get("attrs") or {}).get("asset_id", ""))
        if len(aid) == 36:
            return {"type": "image", "attrs": {"asset_id": aid, "alt": str((node.get("attrs") or {}).get("alt", ""))[:200]}}
    return None


def _clean_blocks(nodes, depth):
    out = []
    if depth > MAX_DEPTH:
        return out
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        t = node.get("type")
        if t in ("paragraph", "heading"):
            n = {"type": t}
            attrs = {}
            if t == "heading":
                lvl = (node.get("attrs") or {}).get("level", 2)
                attrs["level"] = lvl if lvl in (1, 2, 3, 4) else 2
            al = (node.get("attrs") or {}).get("textAlign")
            if al in ALIGNS:
                attrs["textAlign"] = al
            if attrs:
                n["attrs"] = attrs
            inl = [c for c in (_clean_inline(x) for x in node.get("content", []) or []) if c]
            if inl:
                n["content"] = inl
            out.append(n)
        elif t in ("bulletList", "orderedList"):
            items = []
            for li in node.get("content", []) or []:
                if isinstance(li, dict) and li.get("type") == "listItem":
                    items.append({"type": "listItem", "content": _clean_blocks(li.get("content"), depth + 1) or [{"type": "paragraph"}]})
            if items:
                out.append({"type": t, "content": items})
        elif t == "blockquote":
            out.append({"type": t, "content": _clean_blocks(node.get("content"), depth + 1) or [{"type": "paragraph"}]})
        elif t == "table":
            rows = []
            for r in node.get("content", []) or []:
                if isinstance(r, dict) and r.get("type") == "tableRow":
                    cells = []
                    for c in r.get("content", []) or []:
                        if isinstance(c, dict) and c.get("type") in ("tableCell", "tableHeader"):
                            cells.append({"type": c["type"], "content": _clean_blocks(c.get("content"), depth + 1) or [{"type": "paragraph"}]})
                    if cells:
                        rows.append({"type": "tableRow", "content": cells})
            if rows:
                out.append({"type": "table", "content": rows})
    return out


def sanitize_doc(doc):
    """Return a whitelisted copy of `doc` (never raises on hostile input)."""
    if not isinstance(doc, dict) or doc.get("type") != "doc":
        return {"type": "doc", "content": [{"type": "paragraph"}]}
    blocks = _clean_blocks(doc.get("content"), 0)
    return {"type": "doc", "content": blocks or [{"type": "paragraph"}]}


# ---------------------------------------------------------------- HTML -> JSON
class _El:
    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag, attrs=None):
        self.tag, self.attrs, self.children = tag, dict(attrs or []), []


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _El("root")
        self.stack = [self.root]
        self.drop_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in _DROP:
            self.drop_depth += 1
            return
        if self.drop_depth:
            return
        el = _El(tag, attrs)
        self.stack[-1].children.append(el)
        if tag not in _VOID:
            self.stack.append(el)

    def handle_startendtag(self, tag, attrs):
        if tag in _DROP or self.drop_depth:
            return
        self.stack[-1].children.append(_El(tag, attrs))

    def handle_endtag(self, tag):
        if tag in _DROP:
            self.drop_depth = max(0, self.drop_depth - 1)
            return
        if self.drop_depth or tag in _VOID:
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if not self.drop_depth:
            self.stack[-1].children.append(data)


def _inline(children, marks):
    out = []
    for ch in children:
        if isinstance(ch, str):
            text = ch.replace("\xa0", " ")
            if text:
                n = {"type": "text", "text": text}
                if marks:
                    n["marks"] = [{"type": m} for m in sorted(marks)]
                out.append(n)
            continue
        if ch.tag == "br":
            out.append({"type": "hardBreak"})
        elif ch.tag == "img":
            aid = ch.attrs.get("data-asset-id", "")
            if aid:
                out.append({"type": "image", "attrs": {"asset_id": aid, "alt": ch.attrs.get("alt", "")}})
        elif ch.tag in _MARK_TAGS:
            out.extend(_inline(ch.children, marks | {_MARK_TAGS[ch.tag]}))
        elif ch.tag == "span" or ch.tag in {"a", "font", "code", "small", "sub", "sup"}:
            out.extend(_inline(ch.children, marks))
        else:
            out.extend(_inline(ch.children, marks))
    return out


_BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "table", "tr", "td", "th", "thead", "tbody", "tfoot"}


def _align(el):
    style = el.attrs.get("style", "").replace(" ", "").lower()
    for a in ALIGNS:
        if f"text-align:{a}" in style:
            return a
    return None


def _blocks(children):
    out, run = [], []

    def flush():
        inl = _inline(run, set())
        if any(n["type"] != "text" or n["text"].strip() for n in inl):
            out.append({"type": "paragraph", "content": inl})
        run.clear()

    for ch in children:
        if isinstance(ch, str) or ch.tag not in _BLOCK_TAGS:
            run.append(ch)
            continue
        flush()
        tag = ch.tag
        if tag in ("p", "div"):
            if any(isinstance(c, _El) and c.tag in _BLOCK_TAGS for c in ch.children):
                out.extend(_blocks(ch.children))
            else:
                n = {"type": "paragraph"}
                if _align(ch):
                    n["attrs"] = {"textAlign": _align(ch)}
                inl = _inline(ch.children, set())
                if inl:
                    n["content"] = inl
                out.append(n)
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            n = {"type": "heading", "attrs": {"level": min(int(tag[1]), 4)}}
            inl = _inline(ch.children, set())
            if inl:
                n["content"] = inl
            out.append(n)
        elif tag in ("ul", "ol"):
            items = [{"type": "listItem", "content": _blocks(li.children) or [{"type": "paragraph"}]}
                     for li in ch.children if isinstance(li, _El) and li.tag == "li"]
            if items:
                out.append({"type": "bulletList" if tag == "ul" else "orderedList", "content": items})
        elif tag == "li":  # stray list item
            out.extend(_blocks(ch.children))
        elif tag == "blockquote":
            out.append({"type": "blockquote", "content": _blocks(ch.children) or [{"type": "paragraph"}]})
        elif tag in ("table", "thead", "tbody", "tfoot"):
            rows = []

            def collect(el):
                for c in el.children:
                    if isinstance(c, _El):
                        if c.tag == "tr":
                            cells = [{"type": "tableHeader" if cc.tag == "th" else "tableCell",
                                      "content": _blocks(cc.children) or [{"type": "paragraph"}]}
                                     for cc in c.children if isinstance(cc, _El) and cc.tag in ("td", "th")]
                            if cells:
                                rows.append({"type": "tableRow", "content": cells})
                        elif c.tag in ("thead", "tbody", "tfoot"):
                            collect(c)

            collect(ch)
            if rows:
                out.append({"type": "table", "content": rows})
        elif tag in ("tr", "td", "th"):
            out.extend(_blocks(ch.children))
    flush()
    return out


def from_html(html):
    """Parse editor HTML into a sanitised doc. Unknown/unsafe markup is dropped."""
    parser = _Tree()
    parser.feed((html or "")[:500_000])
    parser.close()
    return sanitize_doc({"type": "doc", "content": _blocks(parser.root.children)})


# ---------------------------------------------------------------- JSON -> HTML
def _html_inline(node, resolver):
    t = node.get("type")
    if t == "text":
        s = escape(node.get("text", ""))
        for m in node.get("marks", []) or []:
            tag = {"bold": "strong", "italic": "em", "underline": "u"}[m["type"]]
            s = f"<{tag}>{s}</{tag}>"
        return s
    if t == "hardBreak":
        return "<br>"
    if t == "image":
        attrs = node.get("attrs", {})
        url = resolver(attrs.get("asset_id")) if resolver else None
        if url:
            return f'<img src="{escape(url, quote=True)}" alt="{escape(attrs.get("alt", ""), quote=True)}" data-asset-id="{escape(attrs.get("asset_id", ""), quote=True)}">'
        return ""
    return ""


def _html_block(node, resolver):
    t = node.get("type")
    content = node.get("content", []) or []
    if t in ("paragraph", "heading"):
        inner = "".join(_html_inline(c, resolver) for c in content)
        attrs = node.get("attrs", {})
        style = f' style="text-align:{attrs["textAlign"]}"' if attrs.get("textAlign") in ALIGNS else ""
        tag = f"h{attrs.get('level', 2)}" if t == "heading" else "p"
        return f"<{tag}{style}>{inner or '<br>'}</{tag}>"
    inner = "".join(_html_block(c, resolver) for c in content)
    tag = {"bulletList": "ul", "orderedList": "ol", "listItem": "li", "blockquote": "blockquote",
           "table": "table", "tableRow": "tr", "tableCell": "td", "tableHeader": "th"}.get(t)
    return f"<{tag}>{inner}</{tag}>" if tag else ""


def to_html(doc, resolver=None):
    """Render a (sanitised) doc to HTML. `resolver(asset_id) -> url` supplies image URLs."""
    doc = sanitize_doc(doc)
    html = "".join(_html_block(b, resolver) for b in doc["content"])
    return html if html.strip() != "<p><br></p>" else ""
