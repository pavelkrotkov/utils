"""Reassemble styled inline text and paragraphs from native spans."""

import html
import re

from pdf_hybrid.geometry import lines


def _space(prev, s):
    return (
        s.space
        or s.box.x0 - prev.box.x1 > 0.6
        or (s.text[0].isalnum() and not prev.text[-1].isdigit())
    )


def inline(group, styled=False):
    # Escape PDF text before applying our own inline HTML.
    parts = []
    for i, s in enumerate(group):
        t = html.escape(s.text, quote=False)
        if styled:
            if s.flags & 16:
                t = f"<strong>{t}</strong>"
            if s.flags & 2:
                t = f"<em>{t}</em>"
            if s.flags & 1:
                t = f"<sup>{t}</sup>"
        if i and _space(group[i - 1], s):
            parts.append(" ")
        parts.append(t)
    return "".join(parts)


def cell(items):
    return "<br>".join(inline(g) for g in lines(items))


def row(values):
    return "<tr>" + "".join(f"<td>{v}</td>" for v in values) + "</tr>"


def wrap(rows):
    return "<table>\n" + "\n".join(rows) + "\n</table>"


def _label_width(g):
    # A bold left-hand heading can share a baseline with its paragraph.
    for i, s in enumerate(g[1:], 1):
        if s.box.x0 - g[i - 1].box.x1 > 10 and g[i - 1].flags & 16 and not s.flags & 16:
            return i
    return 0


def paragraph(items, label):
    groups = lines(items)
    # PP-DocLayoutV3 uses content for tables of contents. Keep entry
    # boundaries even when the entire index is a single detection.
    if label == "content":
        return "<br>".join(inline(group, True) for group in groups)
    prefix = {"doc_title": "# ", "paragraph_title": "## ", "title": "# "}.get(label, "")
    left = []
    body = []
    for g in groups:
        split = _label_width(g)
        if split:
            left.append(inline(g[:split]))
        body.append(inline(g[split:], not prefix))
    text = re.sub(r"(?<=-)\n(?=[A-Za-z])", "", "\n".join(body)).replace("\n", " ")
    if left:
        text = "**" + " ".join(left).replace("- ", "-") + "**\n\n" + text
    return prefix + text


def labelled_paragraphs(groups):
    # Two-column term sheets can be classified as a single table. Split
    # on paragraph spacing before collecting the multi-line left labels.
    if not any(_label_width(group) for group in groups):
        return ""
    chunks = []
    block = []
    for group in groups:
        first = group[0]
        if block and first.y - block[-1].y > first.size * 1.5:
            chunks.append(paragraph(block, "text"))
            block = []
        block.extend(group)
    chunks.append(paragraph(block, "text"))
    return "\n\n".join(chunks)
