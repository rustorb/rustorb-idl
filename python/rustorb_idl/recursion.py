"""Recursive types for the DDS backends: the types that depend on
themselves, through forward declarations (``struct Node;``).

A type that refers to itself, directly or through other types, belongs to
a strongly connected component (SCC) of the graph of the definitions,
whose types DDS-XTypes 1.3 describes together (7.3.4.8). The DDS backends
use :func:`scc` to find them and declare the types of an SCC before they
define them.
"""

from . import frontend as fe


def full(node):
    """The full definition of a forward-declared struct or union."""
    if (fe.is_struct(node) or fe.is_union(node)) and fe.is_forward(node):
        for d in node.parent.definitions:
            if type(d) is type(node) and d.name == node.name and not fe.is_forward(d):
                return d
        raise fe.GeneratorError("%s is declared but not defined" % node.name, node)
    return node


def named_types(types):
    """The definitions that the types ``types`` name, through sequences and
    arrays, as their full definitions."""
    out = []
    todo = list(types)
    while todo:
        t = todo.pop(0)
        if t.kind in ("sequence", "array"):
            todo.append(t.content)
        elif t.kind == "named":
            out.append(full(t.node))
    return out


def deps(n):
    """The definitions that the definition ``n`` (a typedef, struct or
    union) refers to."""
    if fe.is_typedef(n):
        return named_types([fe.type_of(n.type, n)])
    if fe.is_struct(n):
        return named_types(fe.type_of(m.type, m) for m in n.members)
    if fe.is_union(n):
        return named_types(
            [fe.type_of(n.discriminator_type, n)] + [fe.type_of(m.type, m) for m in n.members]
        )
    return []


def reachable(start, edges=deps):
    """The definitions that ``start`` reaches through ``edges``, without
    ``start`` itself unless it reaches itself."""
    seen = {}
    todo = list(edges(start))
    while todo:
        n = todo.pop()
        if id(n) in seen:
            continue
        seen[id(n)] = n
        todo.extend(edges(n))
    return seen


def qualified(node):
    return "::".join(fe.scope_path(node))


def scc(node, edges=deps):
    """The definitions of the strongly connected component of ``node``
    (its full definition), ordered by qualified name, or ``[]`` when it
    does not depend on itself."""
    start = full(node)
    out = reachable(start, edges)
    if id(start) not in out:
        return []
    members = [n for n in out.values() if n is start or id(start) in reachable(n, edges)]
    return sorted(members, key=qualified)


def is_recursive(node, edges=deps):
    """Whether ``node`` depends on itself."""
    start = full(node)
    return id(start) in reachable(start, edges)


def held_by_value(node, skip=lambda m: False):
    """The first member of the struct or union ``node`` that holds a type
    of its strongly connected component by value (not through a
    sequence), with that type, or ``None``; members for which ``skip`` is
    true are not looked at."""
    group = scc(node)
    if not group:
        return None
    for m in node.members:
        if skip(m):
            continue
        t = fe.type_of(m.type, m)
        while True:
            while t.kind == "array":
                t = t.content
            if t.kind == "named" and fe.is_typedef(t.node):
                t = fe.type_of(t.node.type, t.node)
                continue
            break
        if t.kind == "named" and any(full(t.node) is g for g in group):
            return m, t.node
    return None
