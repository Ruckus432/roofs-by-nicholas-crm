"""The written description of the work (scope of work) on estimates and invoices.

Write it like a short document:
    ## Heading            -> a section heading
    - item  /  • item     -> a bullet
    1. step               -> a numbered line
    **words**             -> bold, anywhere in a line
    blank line            -> starts a new paragraph
Older scopes written as one item per line (no headings, bullets or blank lines) still show as bullets.
"""
import re

from markupsafe import Markup, escape

_NUM = re.compile(r"^(\d{1,3})[.)]\s+(.*)$")


def is_document(text):
    lines = (text or "").splitlines()
    return any(ln.startswith("## ") or ln.lstrip().startswith(("- ", "• ", "* ")) or _NUM.match(ln.strip())
               for ln in lines) or bool(re.search(r"\n\s*\n", (text or "").strip()))


def blocks(text):
    """[(kind, text)] where kind is h (heading), p (paragraph), li (bullet) or ol (numbered, text "n. …")."""
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    if not is_document(text):  # old style: every line is a bullet
        return [("li", ln.strip().lstrip("-•*").strip()) for ln in text.splitlines() if ln.strip()]
    out, para = [], []

    def flush():
        if para:
            out.append(("p", "\n".join(para)))
            para.clear()

    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            flush()
            continue
        if raw.startswith("## ") or line.startswith("## "):
            flush()
            out.append(("h", line[3:].strip()))
        elif line.startswith(("- ", "• ", "* ")):
            flush()
            out.append(("li", line[2:].strip()))
        elif _NUM.match(line):
            flush()
            m = _NUM.match(line)
            out.append(("ol", f"{m.group(1)}. {m.group(2)}"))
        else:
            para.append(line)
    flush()
    return out


def grouped(text):
    """blocks() with consecutive bullets / numbered lines gathered: [(h|p, text) or (ul|ol, [texts])]."""
    out = []
    for kind, t in blocks(text):
        if kind in ("li", "ol"):
            key = "ul" if kind == "li" else "ol"
            if out and out[-1][0] == key:
                out[-1][1].append(t)
            else:
                out.append((key, [t]))
        else:
            out.append((kind, t))
    return out


def inline(text):
    """Escape, then turn **bold** into <b> and line breaks into <br>."""
    s = str(escape(text or ""))
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    return Markup(s.replace("\n", "<br>"))


def as_plain_lines(text):
    """For contracts: the scope as '- ' bullets / plain lines in the contract text format."""
    out = []
    for kind, t in blocks(text):
        t = t.replace("**", "")
        if kind == "h":
            out.append(f"{t}:")
        elif kind == "li":
            out.append(f"- {t}")
        else:
            out.append(t)
    return out
