# sexpr.py : a KiCad s-expression reader that keeps each node's place in the text, so a file can be changed by
# replacing spans (the rest of the file stays byte for byte as KiCad wrote it).
import re

_TOK = re.compile(r'\s*(\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+)')


class Node(list):
    """a list of atoms (str) and nodes; .a, .b: its span in the text"""

    def __init__(self, items, a, b):
        super().__init__(items)
        self.a = a; self.b = b

    @property
    def tag(self):
        return self[0] if self and isinstance(self[0], str) else None

    def find(self, tag):
        return [x for x in self if isinstance(x, Node) and x.tag == tag]

    def one(self, tag):
        r = self.find(tag)
        return r[0] if r else None

    def walk(self, tag):
        """every node of this tag below, depth first"""
        for x in self:
            if isinstance(x, Node):
                if x.tag == tag:
                    yield x
                yield from x.walk(tag)


def unquote(t):
    return re.sub(r'\\(.)', lambda m: {'n': '\n', 't': '\t'}.get(m.group(1), m.group(1)), t[1:-1])


def quote(s):
    return '"%s"' % s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')


def parse(text):
    stack, starts, pos, n = [[]], [], 0, len(text)
    while pos < n:
        m = _TOK.match(text, pos)
        if not m or m.end() == pos:
            break
        t = m.group(1); st = m.start(1); pos = m.end()
        if t == '(':
            stack.append([]); starts.append(st)
        elif t == ')':
            node = stack.pop(); a = starts.pop(); stack[-1].append(Node(node, a, pos))
        else:
            stack[-1].append(unquote(t) if t.startswith('"') else t)
    if len(stack) != 1 or not stack[0]:
        raise ValueError('unbalanced s-expression')
    return stack[0][0]


def splice(text, edits):
    """edits: [(a, b, new)]: text[a:b] replaced by new, applied from the end (spans must not overlap)"""
    for a, b, new in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        text = text[:a] + new + text[b:]
    return text
