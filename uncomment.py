"""Strip comments from the site's HTML, CSS and JavaScript at deploy (deploy.py).

The comments in site/ are for whoever works on it: they name the project's scripts and
local setup, which the public site has no need to show. Nothing else changes: no
renaming or minifying, so what's served reads like site/ less its comments.

A line left empty by a removed comment goes too; other blank lines stay. The JavaScript
pass reads strings, template literals (with ${...} inside) and regex literals as such,
so a // or /* inside one is kept.
"""
import re

HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
IDENT = re.compile(r"[\w$]")
# After these words a / starts a regex literal; after any other word it divides.
REGEX_AFTER_WORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void",
                     "throw", "yield", "await", "instanceof"}
REGEX_AFTER_CHARS = set("(,=:[!&|?{};+-*%<>~^")


class Output:
    """The text kept so far, with comments dropped tidily."""

    def __init__(self):
        self.parts = []
        self.blanked = False  # the current line held only a comment so far

    def add(self, text):
        self.parts.append(text)
        if text:
            self.blanked = False

    def drop_comment(self, src, end, newlines=False):
        """Drop a comment ending at src[end]: and the spaces before it, and its line if
        nothing else is on it. A block comment spanning lines keeps one line break."""
        text = "".join(self.parts)
        head = text.rstrip(" \t")
        line_empty = head == "" or head.endswith("\n")
        nxt = src[end] if end < len(src) else ""
        if line_empty:
            text = head
            self.blanked = True
        elif newlines:
            text = head + "\n"
        elif head and IDENT.match(head[-1]) and nxt and IDENT.match(nxt):
            text = head + " "  # a/**/b must not become ab
        elif nxt in ("\n", "\r", "", " ", "\t"):
            text = head  # what follows brings its own spacing, or there's nothing
        # else: code follows right after the comment; keep the space before it
        self.parts = [text]

    def newline(self, nl):
        if self.blanked:
            self.blanked = False  # the comment's line goes, break and all
            return
        self.add(nl)

    def text(self):
        return "".join(self.parts)


def _lines(src, out, i):
    """Copy a line break at src[i]; returns the index after it."""
    nl = "\r\n" if src.startswith("\r\n", i) else src[i]
    out.newline(nl)
    return i + len(nl)


def html(text):
    """index.html less its <!-- --> comments. The page has no inline script or style,
    which would need their own handling, so deploy checks that first."""
    out, i = Output(), 0
    for m in HTML_COMMENT_RE.finditer(text):
        i = _copy_plain(text, i, m.start(), out)
        out.drop_comment(text, m.end())
        i = m.end()
    _copy_plain(text, i, len(text), out)
    return out.text()


def _copy_plain(src, i, end, out):
    while i < end:
        if src[i] in "\r\n":
            i = _lines(src, out, i)
        else:
            j = i
            while j < end and src[j] not in "\r\n":
                j += 1
            out.add(src[i:j])
            i = j
    return i


def css(src):
    """style.css less its /* */ comments (strings kept whole)."""
    out, i, n = Output(), 0, len(src)
    while i < n:
        c = src[i]
        if c in "\"'":
            j = _string_end(src, i)
            out.add(src[i:j])
            i = j
        elif src.startswith("/*", i):
            j = _block_end(src, i)
            out.drop_comment(src, j, newlines="\n" in src[i:j])
            i = j
        elif c in "\r\n":
            i = _lines(src, out, i)
        else:
            out.add(c)
            i += 1
    return out.text()


def _string_end(src, i):
    q, j = src[i], i + 1
    while j < len(src) and src[j] != q:
        if src[j] == "\\":
            j += 1
        elif src[j] == "\n":
            raise ValueError(f"unterminated string at {i}")
        j += 1
    if j >= len(src):
        raise ValueError(f"unterminated string at {i}")
    return j + 1


def _block_end(src, i):
    j = src.find("*/", i + 2)
    if j < 0:
        raise ValueError(f"unterminated comment at {i}")
    return j + 2


def _regex_end(src, i):
    j, in_class = i + 1, False
    while j < len(src):
        c = src[j]
        if c == "\\":
            j += 1
        elif c == "\n":
            raise ValueError(f"unterminated regex at {i}")
        elif in_class:
            in_class = c != "]"
        elif c == "[":
            in_class = True
        elif c == "/":
            j += 1
            while j < len(src) and IDENT.match(src[j]):  # flags
                j += 1
            return j
        j += 1
    raise ValueError(f"unterminated regex at {i}")


def js(src):
    """A module less its // and /* */ comments. Raises ValueError on text it can't
    read (an unterminated string, template, regex or comment), so deploy stops."""
    out, i, n = Output(), 0, len(src)
    braces = []  # per open ${...}: the { depth inside it
    last = ""  # the last significant token: a word, or one punctuation character
    while i < n:
        c = src[i]
        if c == "`" or (c == "}" and braces and braces[-1] == 0):
            if c == "}":
                braces.pop()
            j = i + 1  # inside a template: up to its end or the next ${
            while True:
                if j >= n:
                    raise ValueError(f"unterminated template at {i}")
                if src[j] == "\\":
                    j += 2
                elif src[j] == "`":
                    j += 1
                    last = "`"
                    break
                elif src.startswith("${", j):
                    j += 2
                    braces.append(0)
                    last = "{"
                    break
                else:
                    j += 1
            out.add(src[i:j])
            i = j
        elif c in "\"'":
            j = _string_end(src, i)
            out.add(src[i:j])
            i, last = j, '"'
        elif src.startswith("//", i):
            j = i
            while j < n and src[j] not in "\r\n":
                j += 1
            out.drop_comment(src, j)
            i = j
        elif src.startswith("/*", i):
            j = _block_end(src, i)
            out.drop_comment(src, j, newlines="\n" in src[i:j])
            i = j
        elif c == "/" and (last == "" or last in REGEX_AFTER_CHARS or last in REGEX_AFTER_WORDS):
            j = _regex_end(src, i)
            out.add(src[i:j])
            i, last = j, "/re/"
        elif c in "\r\n":
            i = _lines(src, out, i)
        elif c in " \t":
            out.add(c)
            i += 1
        elif IDENT.match(c):
            j = i
            while j < n and IDENT.match(src[j]):
                j += 1
            out.add(src[i:j])
            i, last = j, src[i:j]
        else:
            if braces and c == "{":
                braces[-1] += 1
            elif braces and c == "}":
                braces[-1] -= 1
            out.add(c)
            i, last = i + 1, c
    if braces:
        raise ValueError("unterminated ${ in a template")
    return out.text()
