"""Find a rule's before.sv in a source file, and fill in its after.sv. Text in, text out: tokens, no syntax tree.

  $x        one operand: a name, number, cast, call or (...), with any .field and [index] after it
  $x:any    any balanced text up to the next token of the pattern
  $new.x    after.sv only: a local name that occurs nowhere in the file

The same $x twice must be the same text. An operand never swallows an operator, so `$r <= $a + $b;` cannot take
`c ? p + q : r` apart in the wrong place."""
import re
from collections import namedtuple

Tok = namedtuple("Tok", "text start end")
Match = namedtuple("Match", "start end line action bind text")
LEX = re.compile(r"""(?P<skip>\s+|//[^\n]*|/\*.*?\*/)|"(?:\\.|[^"\\])*"|\$new\.\w+|\$\w+:any|(?:\d+)?'[sS]?[bodhBODH][\w?]+
    |[$`]?[A-Za-z_][\w$]*|\d[\w.]*|<<<|>>>|===|!==|<=|>=|==|!=|&&|\|\||<<|>>|\+\+|--|[-+*/&|^]=|::|\+:|-:|.""", re.S | re.X)
OPEN, CLOSE = {"(": ")", "[": "]", "{": "}", "begin": "end"}, {")", "]", "}", "end"}


def lex(text):
    return [Tok(m.group(), m.start(), m.end()) for m in LEX.finditer(text) if not m.group("skip")]


def closing(t, i):
    """The index after the bracket that closes t[i]."""
    stack = []
    while i < len(t):
        if t[i].text in OPEN:
            stack.append(OPEN[t[i].text])
        elif t[i].text in CLOSE:
            if not stack or t[i].text != stack.pop():
                return None
            if not stack:
                return i + 1
        i += 1
    return None


def operand(t, i):
    """The index after the operand at t[i], or None."""
    if i >= len(t):
        return None
    if t[i].text in ("(", "{"):
        j = closing(t, i)
    elif re.match(r"[$`]?\w|'", t[i].text) and t[i].text not in ("begin", "end", "if", "else", "'"):
        j = i + 1
    else:
        return None
    while j is not None and j < len(t):
        if t[j].text in (".", "::") and j + 1 < len(t):
            j += 2
        elif t[j].text in ("(", "["):
            j = closing(t, j)
        elif t[j].text == "'" and j + 1 < len(t) and t[j + 1].text in ("(", "{"):
            j = closing(t, j + 1)
        else:
            break
    return j


def match_at(p, t, i, bind):
    """Match pattern tokens p at t[i]. (index after, bindings as token index ranges) or None."""
    if not p:
        return i, bind
    if p[0].text.startswith("$"):
        name, _, any_ = p[0].text[1:].partition(":")
        if any_:
            ends, j = [], i
            while j < len(t) and t[j].text not in CLOSE:
                j = closing(t, j) if t[j].text in OPEN else j + 1
                if j is None:
                    break
                ends.append(j)
        else:
            j = operand(t, i)
            ends = [] if j is None else [j]
        for j in ends:
            words = [x.text for x in t[i:j]]
            if name in bind and [x.text for x in t[slice(*bind[name])]] != words:
                continue
            r = match_at(p[1:], t, j, {**bind, name: bind.get(name, (i, j))})
            if r:
                return r
        return None
    if i < len(t) and t[i].text == p[0].text:
        return match_at(p[1:], t, i + 1, bind)
    return None


def action_at(t, i):
    """The label of the innermost named block around t[i]."""
    stack = []
    for k in range(i):
        if t[k].text == "begin":
            stack.append(t[k + 2].text if t[k + 1].text == ":" else None)
        elif t[k].text == "end" and stack:
            stack.pop()
    return next((x for x in reversed(stack) if x), None)


def starts_statement(t, i):
    """So that `y <= a + b;` inside `x = y <= a + b;`, a comparison, is not taken for an assignment."""
    prev = t[i - 1].text if i else ";"
    label = i > 2 and t[i - 2].text == ":" and t[i - 3].text == "begin"
    return label or prev in (";", "begin", "end", "else", ")", "`endif", "`else")


def find(before, text):
    """Every match of the pattern, in order; matches do not overlap. A pattern is one or more whole statements, or the
    head of one (`if (...) begin : x`)."""
    p, t, out, i = lex(before), lex(text), [], 0
    while i < len(t):
        r = match_at(p, t, i, {}) if starts_statement(t, i) else None
        if r:
            j, b = r
            s, e = t[i].start, t[j - 1].end
            opens = j - i > 3 and [x.text for x in t[j - 3:j - 1]] == ["begin", ":"]     # the match is a block's head
            out.append(Match(s, e, text.count("\n", 0, s) + 1, t[j - 1].text if opens else action_at(t, i),
                             {n: text[t[x].start:t[y - 1].end] for n, (x, y) in b.items()}, text[s:e]))
        i = r[0] if r else i + 1
    return out


def fill(after, bind, avoid=""):
    """after.sv with every $name replaced. `avoid`: text whose names $new.x must not capture."""
    used = {x.text for x in lex(avoid)}
    out, pos = [], 0
    for k in lex(after):
        out.append(after[pos:k.start])
        pos = k.end
        if k.text.startswith("$new."):
            n = k.text[5:]
            while n in used:
                n += "_"
            out.append(n)
        elif k.text.startswith("$") and k.text[1:] in bind:
            out.append(str(bind[k.text[1:]]))
        elif k.text.startswith("$") and k.text not in ("$bits", "$clog2", "$signed", "$unsigned"):
            raise ValueError(f"after.sv uses {k.text}, which nothing binds")
        else:
            out.append(k.text)
    return "".join(out + [after[pos:]]).strip()
