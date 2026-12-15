"""``rustorb-ifr2idl``: write the contents of Interface Repositories back
out as IDL.

::

    rustorb-ifr2idl [options] SOURCE...

A SOURCE is an IFR data file (``Foo.ifr.json``, what ``rustorb-idl -bifr``
writes) or the object reference of an Interface Repository
(``corbaloc::host:12809/InterfaceRepository``, ``corbaname:...``,
``IOR:...``). Reading a repository needs the ``rustorb`` Python package
(``pip install rustorb-idl[ifr]``); data files need no ORB.

The tool works in two steps: each source becomes the model of the data
file (a repository is walked with ``contents`` and ``describe``), and the
models become IDL text. With several sources, the definitions of the same
repository ID must be the same; otherwise the tool reports each conflict,
writes nothing and exits with 1. The same scoped name with different IDs is
a conflict too. A definition that only one source has is not.

The IDL keeps the meaning of the definitions, not their text: comments,
the ``#include`` layout, annotations, macros and constant expressions (only
the values are in a repository) are lost. Repository IDs that are not the
default ones come back as ``#pragma prefix``, ``#pragma ID`` and
``#pragma version``. rustorb's ``docs/interface-repository.md`` has the
design.

This module needs neither idl_parser nor an ORB unless asked to: the
repository reader imports ``rustorb`` and ``-b`` imports the generator.
"""

import argparse
import copy
import json
import os
import re
import sys

#: The data file format versions this tool reads (``"rustorb_ifr"``).
FORMAT_VERSIONS = (1,)

#: The file of the definitions outside modules (``-o DIR``).
GLOBAL_FILE = "_GlobalIDL.idl"

INTERFACE_KINDS = ("interface", "abstract_interface", "local_interface")
#: Kinds that a forward declaration can name before the definition.
FORWARDABLE = INTERFACE_KINDS + ("value", "struct", "union")
#: Kinds that a reference does not need the definition of (an object
#: reference or a value), only a forward declaration.
REFERENCE_KINDS = INTERFACE_KINDS + ("value",)

PRIMITIVE_IDL = {
    "void": "void",
    "short": "short",
    "long": "long",
    "ushort": "unsigned short",
    "ulong": "unsigned long",
    "longlong": "long long",
    "ulonglong": "unsigned long long",
    "float": "float",
    "double": "double",
    "longdouble": "long double",
    "boolean": "boolean",
    "char": "char",
    "wchar": "wchar",
    "octet": "octet",
    "any": "any",
    "objref": "Object",
    "TypeCode": "CORBA::TypeCode",
    "Principal": "Principal",
    "value_base": "ValueBase",
}

_INTEGERS = ("short", "long", "ushort", "ulong", "octet", "longlong", "ulonglong")
_FLOATS = ("float", "double", "longdouble")


class Ifr2IdlError(Exception):
    """An error the tool reports and stops on (exit code 1)."""


# ---------------------------------------------------------------------------
# Sources


class Source(object):
    """The definitions of one SOURCE: ``definitions`` as in a data file."""

    def __init__(self, name, definitions):
        self.name = name
        self.definitions = definitions


def is_reference(text):
    return text.startswith(("IOR:", "corbaloc:", "corbaname:", "file:"))


def load_file(path):
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        raise Ifr2IdlError("%s: %s" % (path, e))
    if not isinstance(doc, dict) or "rustorb_ifr" not in doc:
        raise Ifr2IdlError("%s: not an IFR data file (no \"rustorb_ifr\")" % path)
    if doc["rustorb_ifr"] not in FORMAT_VERSIONS:
        raise Ifr2IdlError(
            "%s: data file format %r is not known to this version of rustorb-ifr2idl" % (path, doc["rustorb_ifr"])
        )
    return Source(path, doc.get("definitions") or [])


def load_sources(names, orb_args=()):
    """The :class:`Source` of each SOURCE name, in order. The ORB (for
    object references) is made once, when the first reference comes."""
    sources = []
    reader = None
    try:
        for name in names:
            if is_reference(name):
                if reader is None:
                    reader = RepositoryReader(orb_args)
                sources.append(Source(name, reader.read(name)))
            else:
                sources.append(load_file(name))
    finally:
        if reader is not None:
            reader.close()
    return sources


# ---------------------------------------------------------------------------
# Reading a repository (needs the rustorb package)


class RepositoryReader(object):
    """Walks a remote Interface Repository with the IFR stubs of the
    ``rustorb`` package and builds the ``definitions`` of a data file."""

    def __init__(self, orb_args=()):
        try:
            from rustorb import CORBA
        except ImportError as e:
            raise Ifr2IdlError(
                "reading an Interface Repository needs the rustorb package (pip install rustorb-idl[ifr]): %s" % e
            )
        if getattr(CORBA, "_native", True) is None:
            raise Ifr2IdlError("reading an Interface Repository needs the native module of the rustorb package")
        self.CORBA = CORBA
        self.orb = CORBA.ORB_init(list(orb_args), "rustorb-ifr2idl")
        C = CORBA
        self.kinds = {
            C.dk_Module: "module",
            C.dk_Constant: "constant",
            C.dk_Struct: "struct",
            C.dk_Union: "union",
            C.dk_Enum: "enum",
            C.dk_Alias: "alias",
            C.dk_Exception: "exception",
            C.dk_Interface: "interface",
            C.dk_AbstractInterface: "abstract_interface",
            C.dk_LocalInterface: "local_interface",
            C.dk_Operation: "operation",
            C.dk_Attribute: "attribute",
            C.dk_Value: "value",
            C.dk_ValueMember: "value_member",
            C.dk_ValueBox: "value_box",
            C.dk_Native: "native",
        }

    def close(self):
        self.orb.destroy()

    def read(self, ref):
        C = self.CORBA
        try:
            obj = self.orb.string_to_object(ref)
            repo = obj._narrow(C.Repository) if obj is not None else None
            if repo is None:
                raise Ifr2IdlError("%s: not a reference to a Repository" % ref)
            return self.contents(repo)
        except C.Exception as e:
            raise Ifr2IdlError("%s: %s" % (ref, e))

    def contents(self, container):
        out = []
        for c in container.contents(self.CORBA.dk_all, True):
            item = self.definition(c)
            if item is not None:
                out.append(item)
        return out

    def definition(self, c):
        C = self.CORBA
        kind = self.kinds.get(c._get_def_kind())
        if kind is None:
            # Kinds the data file has no form for (CCM, say): left out.
            return None
        desc = c.describe().value.value()
        item = {"kind": kind, "name": desc.name, "id": desc.id, "version": desc.version}
        if kind == "module":
            item["contents"] = self.contents(c._narrow(C.Container))
        elif kind == "constant":
            tc = desc.type
            item["type"] = self.type(tc)
            item["value"] = self.value(desc.value.value(), tc)
        elif kind in ("struct", "exception"):
            d = c._narrow(C.StructDef if kind == "struct" else C.ExceptionDef)
            item["members"] = [{"name": m.name, "type": self.type(m.type)} for m in d._get_members()]
            self.nested(d, item)
        elif kind == "union":
            d = c._narrow(C.UnionDef)
            disc = d._get_discriminator_type()
            item["discriminator"] = self.type(disc)
            members = []
            for m in d._get_members():
                label_tc = m.label.typecode()
                is_default = label_tc.kind() == C.tk_octet
                if not members or members[-1]["name"] != m.name:
                    members.append({"name": m.name, "type": self.type(m.type), "labels": []})
                if is_default:
                    members[-1]["default"] = True
                else:
                    members[-1]["labels"].append(self.value(m.label.value(), disc))
            item["members"] = members
            self.nested(d, item)
        elif kind == "enum":
            item["members"] = list(c._narrow(C.EnumDef)._get_members())
        elif kind == "alias":
            item["type"] = self.type(c._narrow(C.AliasDef)._get_type().content_type())
        elif kind in INTERFACE_KINDS:
            item["bases"] = list(desc.base_interfaces)
            item["contents"] = self.contents(c._narrow(C.Container))
        elif kind == "operation":
            item["result"] = self.type(desc.result)
            item["mode"] = "oneway" if desc.mode == C.OP_ONEWAY else "normal"
            modes = {C.PARAM_IN: "in", C.PARAM_OUT: "out", C.PARAM_INOUT: "inout"}
            item["params"] = [
                {"name": p.name, "type": self.type(p.type), "mode": modes[p.mode]} for p in desc.parameters
            ]
            item["exceptions"] = [e.id for e in desc.exceptions]
            item["contexts"] = list(desc.contexts)
        elif kind == "attribute":
            item["type"] = self.type(desc.type)
            item["mode"] = "readonly" if desc.mode == C.ATTR_READONLY else "normal"
            ext = c._narrow(C.ExtAttributeDef)
            if ext is not None:
                d = ext.describe_attribute()
                item["get_exceptions"] = [e.id for e in d.get_exceptions]
                item["put_exceptions"] = [e.id for e in d.put_exceptions]
            else:
                item["get_exceptions"] = []
                item["put_exceptions"] = []
        elif kind == "value":
            self.value_def(c, item)
        elif kind == "value_member":
            item["type"] = self.type(desc.type)
            item["access"] = "public" if desc.access == C.PUBLIC_MEMBER else "private"
        elif kind == "value_box":
            item["type"] = self.type(c._narrow(C.ValueBoxDef)._get_type().content_type())
        return item

    def nested(self, container_def, item):
        contents = self.contents(container_def._narrow(self.CORBA.Container))
        if contents:
            item["contents"] = contents

    def value_def(self, c, item):
        C = self.CORBA
        ext = c._narrow(C.ExtValueDef)
        if ext is not None:
            d = ext.describe_ext_value()
            initializers = [
                {
                    "name": i.name,
                    "params": [{"name": m.name, "type": self.type(m.type)} for m in i.members],
                    "exceptions": [e.id for e in i.exceptions],
                }
                for i in d.initializers
            ]
        else:
            d = c._narrow(C.ValueDef).describe_value()
            initializers = [
                {"name": i.name, "params": [{"name": m.name, "type": self.type(m.type)} for m in i.members], "exceptions": []}
                for i in d.initializers
            ]
        base = d.base_value or None
        item["abstract"] = bool(d.is_abstract)
        item["custom"] = bool(d.is_custom)
        item["truncatable"] = bool(d.is_truncatable)
        item["base"] = base
        item["abstract_bases"] = list(d.abstract_base_values)
        item["supports"] = list(d.supported_interfaces)
        item["initializers"] = initializers
        item["contents"] = self.contents(c._narrow(C.Container))

    # -- TypeCodes -> types of the data file -------------------------------

    def type(self, tc):
        C = self.CORBA
        k = tc.kind()
        simple = {
            C.tk_void: "void",
            C.tk_short: "short",
            C.tk_long: "long",
            C.tk_ushort: "ushort",
            C.tk_ulong: "ulong",
            C.tk_longlong: "longlong",
            C.tk_ulonglong: "ulonglong",
            C.tk_float: "float",
            C.tk_double: "double",
            C.tk_longdouble: "longdouble",
            C.tk_boolean: "boolean",
            C.tk_char: "char",
            C.tk_wchar: "wchar",
            C.tk_octet: "octet",
            C.tk_any: "any",
            C.tk_TypeCode: "TypeCode",
            C.tk_Principal: "Principal",
        }
        if k in simple:
            return {"kind": simple[k]}
        if k in (C.tk_string, C.tk_wstring):
            out = {"kind": "string" if k == C.tk_string else "wstring"}
            if tc.length():
                out["bound"] = tc.length()
            return out
        if k == C.tk_sequence:
            return {"kind": "sequence", "bound": tc.length(), "element": self.type(tc.content_type())}
        if k == C.tk_array:
            return {"kind": "array", "length": tc.length(), "element": self.type(tc.content_type())}
        if k == C.tk_fixed:
            return {"kind": "fixed", "digits": tc.fixed_digits(), "scale": tc.fixed_scale()}
        rid = tc.id()
        if k == C.tk_objref and rid in ("", "IDL:omg.org/CORBA/Object:1.0"):
            return {"kind": "objref"}
        if k == C.tk_value and rid == "IDL:omg.org/CORBA/ValueBase:1.0":
            return {"kind": "value_base"}
        if rid:
            return {"ref": rid}
        raise Ifr2IdlError("a type without a repository id or IDL form (TypeCode kind %s)" % k)

    def value(self, v, tc):
        """The data file value of the constant or label ``v`` of type
        ``tc``."""
        C = self.CORBA
        while tc.kind() == C.tk_alias:
            tc = tc.content_type()
        k = tc.kind()
        if k == C.tk_enum:
            if hasattr(v, "_n"):
                return v._n
            return tc.member_name(int(v))
        if k in (C.tk_longlong, C.tk_ulonglong):
            return str(int(v))
        if k in (C.tk_short, C.tk_long, C.tk_ushort, C.tk_ulong, C.tk_octet):
            return int(v)
        if k in (C.tk_float, C.tk_double, C.tk_longdouble):
            f = float(v)
            if f != f:
                return "NaN"
            if f in (float("inf"), float("-inf")):
                return "Infinity" if f > 0 else "-Infinity"
            return f
        if k == C.tk_boolean:
            return bool(v)
        if k == C.tk_fixed:
            import decimal

            d = decimal.Decimal(str(v))
            return format(d.quantize(decimal.Decimal(1).scaleb(-tc.fixed_scale())), "f")
        if isinstance(v, bytes):
            return v.decode("latin-1")
        return str(v)


# ---------------------------------------------------------------------------
# The merged model


class Item(object):
    """A definition directly in a module (or outside modules), with what is
    nested in it: the unit the writer orders and emits."""

    def __init__(self, d, path, source):
        self.d = d
        self.path = path  # the scoped name, a tuple of names
        self.source = source
        self.order = 0

    @property
    def kind(self):
        return self.d["kind"]

    @property
    def id(self):
        return self.d["id"]

    def __repr__(self):
        return "Item(%s)" % "::".join(self.path)


class Module(object):
    def __init__(self, d, path, source):
        self.d = d
        self.path = path
        self.source = source
        self.children = []  # Module and Item, in order
        self.modules = {}

    @property
    def id(self):
        return self.d["id"] if self.d else None


class Conflict(object):
    def __init__(self, rid, name, sources, details):
        self.id = rid
        self.name = name
        self.sources = sources
        self.details = details

    def text(self):
        lines = ["conflict: %s (%s)" % (self.id, self.name), "  between %s" % " and ".join(self.sources)]
        lines += ["  " + d for d in self.details]
        return "\n".join(lines)


class Model(object):
    """The definitions of all sources, merged. ``conflicts`` lists what
    could not be merged."""

    def __init__(self, sources):
        self.root = Module(None, (), None)
        self.items = []
        self.by_id = {}  # id -> (normalized, Item or Module, source name)
        self.by_path = {}  # scoped name -> (id, source name)
        self.owner = {}  # id of any definition -> its Item
        self.defs = {}  # id -> (definition, scoped name)
        self.conflicts = []
        self.names = set()  # every scoped name, enumerators included
        for src in sources:
            self.merge(self.root, src.definitions, (), src.name)
        for i, item in enumerate(self.items):
            item.order = i
        self.defs_at = {p: d for d, p in self.defs.values()}

    # -- merging -------------------------------------------------------------

    def merge(self, module, defs, path, src):
        for d in defs:
            p = path + (d["name"],)
            if d["kind"] == "module":
                if not self.check_path(p, d["id"], src):
                    continue
                sub = module.modules.get(d["name"])
                if sub is None:
                    sub = Module(d, p, src)
                    module.modules[d["name"]] = sub
                    module.children.append(sub)
                    self.defs[d["id"]] = (d, p)
                    self.names.add(p)
                self.merge(sub, d.get("contents") or [], p, src)
                continue
            if not self.check_path(p, d["id"], src):
                continue
            norm = normalize(d)
            seen = self.by_id.get(d["id"])
            if seen is not None:
                if seen[0] != norm:
                    self.conflicts.append(
                        Conflict(d["id"], "::".join(p), [seen[2], src], difference(seen[0], norm, seen[2], src))
                    )
                continue
            item = Item(d, p, src)
            self.by_id[d["id"]] = (norm, item, src)
            module.children.append(item)
            self.items.append(item)
            self.index(d, p, item, src)

    def check_path(self, p, rid, src):
        seen = self.by_path.get(p)
        if seen is None:
            self.by_path[p] = (rid, src)
            return True
        if seen[0] != rid:
            name = "::".join(p)
            self.conflicts.append(
                Conflict(
                    rid,
                    name,
                    [seen[1], src],
                    ["%s is %s in %s but %s in %s" % (name, seen[0], seen[1], rid, src)],
                )
            )
            return False
        return True

    def index(self, d, p, item, src):
        self.owner[d["id"]] = item
        self.defs[d["id"]] = (d, p)
        self.names.add(p)
        if d["kind"] == "enum":
            for e in d["members"]:
                self.names.add(p[:-1] + (e,))
        for c in d.get("contents") or []:
            cp = p + (c["name"],)
            seen = self.by_path.get(cp)
            if seen is None:
                self.by_path[cp] = (c["id"], src)
            self.index(c, cp, item, src)

    # -- lookups ---------------------------------------------------------------

    def definition(self, rid):
        found = self.defs.get(rid)
        if found is None:
            raise Ifr2IdlError("no definition of %s (it is referred to but no source has it)" % rid)
        return found

    def item_of(self, rid):
        item = self.owner.get(rid)
        if item is None:
            self.definition(rid)
            raise Ifr2IdlError("%s is a module, not a type" % rid)
        return item

    def resolve(self, t):
        """The type ``t`` with typedefs followed."""
        while "ref" in t:
            d, _ = self.definition(t["ref"])
            if d["kind"] != "alias":
                return t
            t = d["type"]
        return t

    def deps(self, item):
        """``(id, strong)`` for what ``item`` refers to outside itself.
        A strong reference needs the definition first; a weak one (an
        object reference or a value) a forward declaration."""
        out = []

        def ty(t, in_sequence=False):
            if "ref" in t:
                rid = t["ref"]
                d, _ = self.definition(rid)
                weak = d["kind"] in REFERENCE_KINDS
                # A struct or union in a sequence can be declared first and
                # defined later (how recursive types are written), unless
                # it is nested in another definition.
                if in_sequence and d["kind"] in ("struct", "union"):
                    owner = self.owner.get(rid)
                    weak = owner is not None and owner.d is d
                out.append((rid, not weak))
            elif "element" in t:
                ty(t["element"], in_sequence or t.get("kind") == "sequence")

        def strong(rid):
            if rid:
                out.append((rid, True))

        def walk(d):
            k = d["kind"]
            for key in ("type", "result", "discriminator"):
                if key in d:
                    ty(d[key])
            for m in d.get("members") or []:
                if isinstance(m, dict):
                    ty(m["type"])
            for prm in d.get("params") or []:
                ty(prm["type"])
            for key in ("exceptions", "get_exceptions", "put_exceptions", "bases", "abstract_bases", "supports"):
                for rid in d.get(key) or []:
                    strong(rid)
            if k == "value":
                strong(d.get("base"))
                for init in d.get("initializers") or []:
                    for prm in init["params"]:
                        ty(prm["type"])
                    for rid in init.get("exceptions") or []:
                        strong(rid)
            for c in d.get("contents") or []:
                walk(c)

        walk(item.d)
        return [(rid, s) for rid, s in out if self.owner.get(rid) is not item]

    # -- selection ---------------------------------------------------------------

    def select(self, ids=(), modules=()):
        """The items of ``ids`` and of the modules ``modules`` (scoped
        names) with everything they depend on, or every item when both are
        empty."""
        if not ids and not modules:
            return list(self.items)
        todo = []
        for rid in ids:
            d, _ = self.definition(rid)
            if d["kind"] == "module":
                todo += self.items_in(self.find_module_by_id(rid))
            else:
                todo.append(self.item_of(rid))
        for name in modules:
            path = tuple(n for n in name.split("::") if n)
            m = self.root
            for n in path:
                m = m.modules.get(n) if m is not None else None
            if m is None or not path:
                raise Ifr2IdlError("no module %s" % name)
            todo += self.items_in(m)
        chosen = set()
        while todo:
            item = todo.pop()
            if item in chosen:
                continue
            chosen.add(item)
            for rid, _ in self.deps(item):
                todo.append(self.item_of(rid))
        return sorted(chosen, key=lambda i: i.order)

    def find_module_by_id(self, rid):
        def walk(m):
            for c in m.children:
                if isinstance(c, Module):
                    if c.id == rid:
                        return c
                    found = walk(c)
                    if found is not None:
                        return found
            return None

        return walk(self.root)

    def items_in(self, module):
        out = []
        for c in module.children:
            if isinstance(c, Module):
                out += self.items_in(c)
            else:
                out.append(c)
        return out

    def module_id(self, path):
        m = self.root
        for n in path:
            m = m.modules[n]
        return m.id


def normalize(d):
    """``d`` without what does not change its meaning: the file it is
    written in and the order of the contents of a container."""
    d = copy.deepcopy(d)

    def walk(x):
        x.pop("file", None)
        cs = x.get("contents")
        if cs:
            for c in cs:
                walk(c)
            x["contents"] = sorted(cs, key=lambda c: c.get("id", ""))
        elif "contents" in x and x["kind"] in ("struct", "union", "exception"):
            del x["contents"]

    walk(d)
    return d


def difference(a, b, sa, sb, limit=10):
    """Where the normalized definitions ``a`` (of ``sa``) and ``b`` differ."""
    out = []

    def short(v):
        if v is _MISSING:
            return "(none)"
        s = json.dumps(v, ensure_ascii=False, sort_keys=True)
        return s if len(s) <= 80 else s[:77] + "..."

    def walk(x, y, where):
        if len(out) > limit:
            return
        if isinstance(x, dict) and isinstance(y, dict):
            for k in sorted(set(x) | set(y)):
                if k == "contents" and isinstance(x.get(k), list) and isinstance(y.get(k), list):
                    xs = {c.get("id"): c for c in x[k]}
                    ys = {c.get("id"): c for c in y[k]}
                    for rid in sorted(set(xs) | set(ys)):
                        name = (xs.get(rid) or ys.get(rid)).get("name", rid)
                        walk(xs.get(rid, _MISSING), ys.get(rid, _MISSING), "%s%s" % (where + "." if where else "", name))
                    continue
                walk(x.get(k, _MISSING), y.get(k, _MISSING), "%s%s" % (where + "." if where else "", k))
            return
        if isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
            for i, (p, q) in enumerate(zip(x, y)):
                label = p.get("name") if isinstance(p, dict) and p.get("name") == (q.get("name") if isinstance(q, dict) else None) else None
                walk(p, q, "%s[%s]" % (where, label if label else i))
            return
        if x != y:
            out.append("%s: %s in %s, %s in %s" % (where or "definition", short(x), sa, short(y), sb))

    walk(a, b, "")
    if len(out) > limit:
        out = out[:limit] + ["..."]
    return out


_MISSING = object()


# ---------------------------------------------------------------------------
# Writing IDL


class Ordering(object):
    """The order to write items in: definitions before what needs them,
    forward declarations where an item refers to one not yet written (or
    where structs refer to each other through sequences). ``available``
    are items of files included before (defined already); other items not in
    ``items`` are declared forward when referred to."""

    def __init__(self, model, items, available=()):
        self.model = model
        self.items = items
        self.mine = set(items)
        self.available = set(available)
        self.state = {}
        self.out = []  # ("fwd" | "def", Item)
        self.forwarded = set()
        for item in items:
            self.visit(item)

    def forward(self, item):
        if item not in self.forwarded and self.state.get(item) != "done":
            self.forwarded.add(item)
            self.out.append(("fwd", item))

    def visit(self, item):
        if self.state.get(item):
            return
        self.state[item] = "visiting"
        for rid, strong in self.model.deps(item):
            dep = self.model.item_of(rid)
            if dep not in self.mine:
                if not strong and dep not in self.available:
                    # Declared here, defined in the file included at the end.
                    self.forward(dep)
                continue
            if not strong:
                self.forward(dep)
                continue
            if self.state.get(dep) == "visiting":
                if dep.kind not in FORWARDABLE:
                    raise Ifr2IdlError(
                        "%s and %s depend on each other" % ("::".join(item.path), "::".join(dep.path))
                    )
                self.forward(dep)
                continue
            self.visit(dep)
        self.state[item] = "done"
        self.out.append(("def", item))


class IdlWriter(object):
    """Writes the IDL text of a list of items (one output file)."""

    def __init__(self, model, indent="  "):
        self.model = model
        self.ind = indent
        self.scope = ()

    # -- files ---------------------------------------------------------------

    def text(self, items, available=(), includes_first=(), includes_last=(), guard=None, header=()):
        order = Ordering(self.model, items, available).out
        lines = ["// " + h if h else "//" for h in header]
        if header:
            lines.append("")
        if guard:
            lines += ["#ifndef " + guard, "#define " + guard, ""]
        for inc in includes_first:
            lines.append('#include "%s"' % inc)
        if includes_first:
            lines.append("")
        self.open = []
        self.prefix = ""
        self.pragmas_done = set()
        last_long = False
        for what, item in order:
            before = len(lines)
            self.goto(item.path[:-1], lines, item)
            depth = len(self.open)
            self.scope = item.path[:-1]
            if what == "fwd":
                body = [self.ind * depth + self.forward_decl(item)]
            else:
                body = self.item(item.d, depth) + self.pragmas(item, depth)
            long = len(body) > 1
            if len(lines) == before and (long or last_long) and lines and lines[-1].strip():
                lines.append("")
            lines += body
            last_long = long
        self.goto((), lines, None)
        while lines and not lines[-1].strip():
            lines.pop()
        if includes_last:
            lines.append("")
            # An included file starts without a prefix.
            self.set_prefix("", lines)
            for inc in includes_last:
                lines.append('#include "%s"' % inc)
        if guard:
            lines += ["", "#endif // " + guard]
        return "\n".join(lines).rstrip("\n") + "\n"

    def goto(self, path, lines, item):
        """Close and open modules so that ``path`` is open."""
        common = 0
        while common < len(self.open) and common < len(path) and self.open[common] == path[common]:
            common += 1
        while len(self.open) > common:
            closed = tuple(self.open)
            self.open.pop()
            lines.append(self.ind * len(self.open) + "};")
            lines += self.module_pragma(closed, len(self.open))
            if not self.open:
                lines.append("")
        if not path and item is not None and not self.open:
            self.set_prefix(prefix_of(item.id, item.path), lines)
        for i in range(common, len(path)):
            if lines and lines[-1].strip() and not lines[-1].endswith("{"):
                lines.append("")
            if i == 0:
                mid = self.model.module_id(path[:1])
                self.set_prefix(prefix_of(mid, path[:1]), lines)
            lines.append(self.ind * i + "module %s {" % path[i])
            self.open.append(path[i])

    def set_prefix(self, prefix, lines):
        if prefix != self.prefix:
            lines.append('#pragma prefix "%s"' % prefix)
            self.prefix = prefix

    def module_pragma(self, path, depth):
        if path in self.pragmas_done:
            return []
        self.pragmas_done.add(path)
        return self.pragma_for(self.model.module_id(path), path, path[-1], depth)

    def pragmas(self, item, depth):
        """``#pragma ID`` / ``version`` for the item and what is nested in
        it whose repository ID is not the default one."""
        out = []

        def walk(d, rel, path):
            if d["kind"] != "value_member":
                out.extend(self.pragma_for(d["id"], path, "::".join(rel), depth))
            for c in d.get("contents") or []:
                walk(c, rel + (c["name"],), path + (c["name"],))

        walk(item.d, (item.d["name"],), item.path)
        return out

    def pragma_for(self, rid, path, name, depth):
        expected = default_id(self.top_prefix(path), path)
        if rid == expected:
            return []
        if rid.startswith("IDL:") and rid.rsplit(":", 1)[0] == expected.rsplit(":", 1)[0]:
            return [self.ind * depth + "#pragma version %s %s" % (name, rid.rsplit(":", 1)[1])]
        return [self.ind * depth + '#pragma ID %s "%s"' % (name, rid)]

    def top_prefix(self, path):
        """The prefix in force for the scoped name ``path``: that of its
        top-level module (or of its top-level definition, outside
        modules)."""
        top = path[:1]
        if path[0] in self.model.root.modules:
            return prefix_of(self.model.module_id(top), top)
        return prefix_of(self.model.by_path[top][0], top)

    # -- definitions -------------------------------------------------------------

    def forward_decl(self, item):
        k = item.kind
        d = item.d
        if k == "interface":
            return "interface %s;" % d["name"]
        if k == "abstract_interface":
            return "abstract interface %s;" % d["name"]
        if k == "local_interface":
            return "local interface %s;" % d["name"]
        if k == "value":
            return ("abstract valuetype %s;" if d.get("abstract") else "valuetype %s;") % d["name"]
        return "%s %s;" % (k, d["name"])

    def item(self, d, depth):
        """The lines of the definition ``d`` at nesting ``depth``."""
        k = d["kind"]
        pad = self.ind * depth
        if k == "constant":
            t = d["type"]
            ctype = "fixed" if t.get("kind") == "fixed" else self.type(t)
            return [pad + "const %s %s = %s;" % (ctype, d["name"], self.value(d["value"], t))]
        if k == "enum":
            return [pad + "enum %s { %s };" % (d["name"], ", ".join(d["members"]))]
        if k == "alias":
            return [pad + "typedef %s;" % self.declarator(d["type"], d["name"])]
        if k == "native":
            return [pad + "native %s;" % d["name"]]
        if k in ("struct", "exception"):
            return self.struct(d, depth)
        if k == "union":
            return self.union(d, depth)
        if k in INTERFACE_KINDS:
            return self.interface(d, depth)
        if k == "operation":
            return [pad + self.operation(d)]
        if k == "attribute":
            return [pad + self.attribute(d)]
        if k == "value":
            return self.valuetype(d, depth)
        if k == "value_box":
            return [pad + "valuetype %s %s;" % (d["name"], self.type(d["type"]))]
        if k == "value_member":
            return [pad + "%s %s;" % (d["access"], self.declarator(d["type"], d["name"]))]
        raise Ifr2IdlError("%s: a definition of kind %r has no IDL form here" % (d.get("id"), k))

    def enter(self, d):
        """Makes ``d`` the scope that names are written relative to;
        returns the scope to go back to."""
        outer = self.scope
        self.scope = self.model.defs[d["id"]][1]
        return outer

    def struct(self, d, depth):
        pad = self.ind * depth
        nested = Nested(d)
        if not d["members"]:
            return [pad + "%s %s {};" % (d["kind"], d["name"])]
        lines = [pad + "%s %s {" % (d["kind"], d["name"])]
        outer = self.enter(d)
        for m in d["members"]:
            lines += self.member(m["type"], m["name"], nested, depth + 1)
        self.scope = outer
        nested.check()
        lines.append(pad + "};")
        return lines

    def member(self, t, name, nested, depth, prefix=""):
        """A member declaration; a type nested in the definition is written
        in place at its first use."""
        pad = self.ind * depth
        inner = nested.take(t)
        if inner is not None:
            body = self.item(inner, depth)
            body[0] = pad + prefix + body[0][len(pad):]
            body[-1] = body[-1][:-1] + " " + name + ";"
            return body
        return [pad + prefix + "%s;" % self.declarator(t, name)]

    def union(self, d, depth):
        pad = self.ind * depth
        nested = Nested(d)
        disc_t = d["discriminator"]
        inner = nested.take(disc_t)
        if inner is not None:
            disc = " ".join(s.strip() for s in self.item(inner, 0))[:-1]
        else:
            disc = self.type(disc_t)
        lines = [pad + "union %s switch (%s) {" % (d["name"], disc)]
        rdisc = self.model.resolve(disc_t)
        outer = self.enter(d)
        for m in d["members"]:
            for label in m["labels"]:
                lines.append(pad + self.ind + "case %s:" % self.value(label, rdisc))
            if m.get("default"):
                lines.append(pad + self.ind + "default:")
            lines += self.member(m["type"], m["name"], nested, depth + 2)
        self.scope = outer
        nested.check()
        lines.append(pad + "};")
        return lines

    def interface(self, d, depth):
        pad = self.ind * depth
        k = d["kind"]
        head = {"interface": "", "abstract_interface": "abstract ", "local_interface": "local "}[k]
        head += "interface " + d["name"]
        if d.get("bases"):
            head += " : " + ", ".join(self.name(b) for b in d["bases"])
        return self.body(d, pad + head, depth)

    def body(self, d, head, depth, extra=()):
        outer = self.enter(d)
        inner = []
        for c in d.get("contents") or []:
            inner += self.item(c, depth + 1)
        inner += [self.ind * (depth + 1) + line for line in extra]
        self.scope = outer
        if not inner:
            return [head + " {};"]
        return [head + " {"] + inner + [self.ind * depth + "};"]

    def operation(self, d):
        params = ", ".join("%s %s" % (p["mode"], self.declarator(p["type"], p["name"])) for p in d["params"])
        text = "%s%s %s(%s)" % ("oneway " if d.get("mode") == "oneway" else "", self.type(d["result"]), d["name"], params)
        if d.get("exceptions"):
            text += " raises (%s)" % ", ".join(self.name(e) for e in d["exceptions"])
        if d.get("contexts"):
            text += " context (%s)" % ", ".join(self.string(c) for c in d["contexts"])
        return text + ";"

    def attribute(self, d):
        readonly = d.get("mode") == "readonly"
        text = "%sattribute %s %s" % ("readonly " if readonly else "", self.type(d["type"]), d["name"])
        get = d.get("get_exceptions") or []
        put = d.get("put_exceptions") or []
        if readonly:
            if put:
                raise Ifr2IdlError("%s: a readonly attribute with set exceptions" % d["id"])
            if get:
                text += " raises (%s)" % ", ".join(self.name(e) for e in get)
        else:
            if get:
                text += " getraises (%s)" % ", ".join(self.name(e) for e in get)
            if put:
                text += " setraises (%s)" % ", ".join(self.name(e) for e in put)
        return text + ";"

    def valuetype(self, d, depth):
        pad = self.ind * depth
        if d.get("abstract"):
            head = "abstract valuetype "
        elif d.get("custom"):
            head = "custom valuetype "
        else:
            head = "valuetype "
        head += d["name"]
        inherits = []
        if d.get("base"):
            inherits.append(("truncatable " if d.get("truncatable") else "") + self.name(d["base"]))
        inherits += [self.name(b) for b in d.get("abstract_bases") or []]
        if inherits:
            head += " : " + ", ".join(inherits)
        if d.get("supports"):
            head += " supports " + ", ".join(self.name(i) for i in d["supports"])
        outer = self.enter(d)
        factories = []
        for init in d.get("initializers") or []:
            params = ", ".join("in %s" % self.declarator(p["type"], p["name"]) for p in init["params"])
            text = "factory %s(%s)" % (init["name"], params)
            if init.get("exceptions"):
                text += " raises (%s)" % ", ".join(self.name(e) for e in init["exceptions"])
            factories.append(text + ";")
        self.scope = outer
        return self.body(d, pad + head, depth, factories)

    # -- types and values ----------------------------------------------------------

    def name(self, rid):
        _, path = self.model.definition(rid)
        return self.relative(path)

    def relative(self, target):
        """The shortest name that means the scoped name ``target`` where
        :attr:`scope` is open, or the absolute name."""
        for k in range(len(target) - 1, -1, -1):
            cand = target[k:]
            if self.lookup(cand) == target:
                return "::".join(cand)
        return "::" + "::".join(target)

    def lookup(self, name):
        """What the relative ``name`` (a tuple) means in :attr:`scope`:
        the first enclosing scope (or base of an enclosing interface or
        valuetype) that has its first part."""
        names = self.model.names
        scope = self.scope
        while True:
            found = scope + (name[0],) if scope + (name[0],) in names else self.inherited(scope, name[0], set())
            if found is not None:
                full = found + name[1:]
                return full if full in names else None
            if not scope:
                return None
            scope = scope[:-1]

    def inherited(self, scope, first, seen):
        d = self.model.defs_at.get(scope)
        if d is None:
            return None
        bases = list(d.get("bases") or []) + list(d.get("abstract_bases") or [])
        if d.get("base"):
            bases.insert(0, d["base"])
        for rid in bases:
            found = self.model.defs.get(rid)
            if found is None or found[1] in seen:
                continue
            seen.add(found[1])
            if found[1] + (first,) in self.model.names:
                return found[1] + (first,)
            deeper = self.inherited(found[1], first, seen)
            if deeper is not None:
                return deeper
        return None

    def type(self, t):
        if "ref" in t:
            return self.name(t["ref"])
        k = t["kind"]
        if k in PRIMITIVE_IDL:
            return PRIMITIVE_IDL[k]
        if k in ("string", "wstring"):
            return "%s<%d>" % (k, t["bound"]) if t.get("bound") else k
        if k == "sequence":
            inner = self.type(t["element"])
            if inner.endswith(">"):
                inner += " "
            return "sequence<%s, %d>" % (inner, t["bound"]) if t.get("bound") else "sequence<%s>" % inner
        if k == "fixed":
            return "fixed<%d, %d>" % (t["digits"], t["scale"])
        if k == "array":
            raise Ifr2IdlError("an array type can only be written as a declarator (a typedef or a member)")
        raise Ifr2IdlError("the type %r has no IDL form" % (k,))

    def declarator(self, t, name):
        dims = ""
        while t.get("kind") == "array":
            dims += "[%d]" % t["length"]
            t = t["element"]
        return "%s %s%s" % (self.type(t), name, dims)

    def value(self, v, t):
        r = self.model.resolve(t)
        if "ref" in r:
            d, path = self.model.definition(r["ref"])
            if d["kind"] != "enum":
                raise Ifr2IdlError("a constant of type %s" % self.name(r["ref"]))
            if v not in d["members"]:
                raise Ifr2IdlError("%s is not an enumerator of %s" % (v, self.name(r["ref"])))
            return self.relative(path[:-1] + (v,))
        k = r["kind"]
        if k in _INTEGERS:
            return str(int(v))
        if k in _FLOATS:
            if isinstance(v, str):
                raise Ifr2IdlError("the floating-point value %s has no IDL literal" % v)
            text = repr(float(v))
            if "e" in text and "." not in text.split("e")[0]:
                m, e = text.split("e")
                text = m + ".0e" + e
            return text
        if k == "boolean":
            return "TRUE" if v else "FALSE"
        if k == "char":
            return "'%s'" % escape(v, "'", wide=False)
        if k == "wchar":
            return "L'%s'" % escape(v, "'", wide=True)
        if k == "string":
            return self.string(v)
        if k == "wstring":
            return 'L"%s"' % escape(v, '"', wide=True)
        if k == "fixed":
            return "%sd" % v
        raise Ifr2IdlError("a constant of type %s" % k)

    def string(self, s):
        return '"%s"' % escape(s, '"', wide=False)


class Nested(object):
    """The types nested in a struct, union or exception: IDL writes each
    in place, at the member that first uses it."""

    def __init__(self, d):
        self.d = d
        self.pending = {c["id"]: c for c in d.get("contents") or []}

    def take(self, t):
        if "ref" in t and t["ref"] in self.pending:
            return self.pending.pop(t["ref"])
        return None

    def check(self):
        if self.pending:
            names = ", ".join(c["name"] for c in self.pending.values())
            raise Ifr2IdlError(
                "%s: the nested type %s is not the type of a member, which IDL cannot write" % (self.d["id"], names)
            )


def escape(s, quote, wide):
    out = []
    for ch in s:
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == quote:
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif 0x20 <= o < 0x7F:
            out.append(ch)
        elif o < 0x100:
            out.append("\\x%02x" % o)
        elif wide and o <= 0xFFFF:
            out.append("\\u%04x" % o)
        else:
            raise Ifr2IdlError("the character U+%04X has no IDL escape here" % o)
    return "".join(out)


_ID_RE = re.compile(r"^IDL:(.*):([^:]*)$")


def prefix_of(rid, path):
    """The ``#pragma prefix`` that gives ``rid`` to the scoped name
    ``path`` (of one or more names), or "" when none does."""
    m = _ID_RE.match(rid or "")
    if not m:
        return ""
    body = m.group(1)
    tail = "/".join(path)
    if body == tail:
        return ""
    if body.endswith("/" + tail):
        return body[: -len(tail) - 1]
    return ""


def default_id(prefix, path):
    return "IDL:%s%s:1.0" % (prefix + "/" if prefix else "", "/".join(path))


# ---------------------------------------------------------------------------
# Output files


def file_of(item):
    return (item.path[0] + ".idl") if len(item.path) > 1 else GLOBAL_FILE


def write_single(model, items, header):
    return IdlWriter(model).text(items, header=header)


def write_files(model, items, header):
    """``{file name: text}``: one file per top-level module (the
    definitions outside modules in :data:`GLOBAL_FILE`). Files whose
    definitions need each other's go into one file (the first one's)."""
    files = []
    groups = {}
    for item in items:
        f = file_of(item)
        if f not in groups:
            groups[f] = []
            files.append(f)
        groups[f].append(item)
    # Files that need each other's definitions (not only forward
    # declarations) are merged.
    strong = {f: set() for f in files}
    for item in items:
        for rid, s in model.deps(item):
            g = file_of(model.item_of(rid))
            if s and g != file_of(item):
                strong[file_of(item)].add(g)
    merged = {f: f for f in files}
    for scc in strongly_connected(files, strong):
        if len(scc) > 1:
            first = min(scc, key=files.index)
            for f in scc:
                merged[f] = first
    out_files = []
    out_items = {}
    for f in files:
        g = merged[f]
        if g not in out_items:
            out_items[g] = []
            out_files.append(g)
        out_items[g] += groups[f]
    texts = {}
    for f in out_files:
        mine = sorted(out_items[f], key=lambda i: i.order)
        first, last = [], []
        for item in mine:
            for rid, s in model.deps(item):
                g = merged[file_of(model.item_of(rid))]
                if g == f:
                    continue
                if s:
                    if g not in first:
                        first.append(g)
                elif g not in last:
                    last.append(g)
        last = [g for g in last if g not in first]
        first = sorted(first, key=out_files.index)
        available = [i for g in first for i in out_items[g]]
        guard = "_IFR2IDL_%s_" % re.sub(r"[^A-Za-z0-9]", "_", f)
        texts[f] = IdlWriter(model).text(
            mine,
            available=available,
            includes_first=first,
            includes_last=sorted(last, key=out_files.index),
            guard=guard,
            header=header,
        )
    return texts


def strongly_connected(nodes, edges):
    """Tarjan's strongly connected components of a small graph."""
    index = {}
    low = {}
    stack = []
    on = set()
    out = []
    counter = [0]

    def visit(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in sorted(edges.get(v, ())):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            scc = []
            while True:
                w = stack.pop()
                on.discard(w)
                scc.append(w)
                if w == v:
                    break
            out.append(scc)

    for v in nodes:
        if v not in index:
            visit(v)
    return out


def header_of(sources):
    lines = ["Written by rustorb-ifr2idl from:"]
    lines += ["  " + os.path.basename(s) if not is_reference(s) else "  " + s for s in sources]
    lines += [
        "Comments, the #include layout, annotations and constant expressions",
        "of the original IDL are not in an Interface Repository.",
    ]
    return lines


# ---------------------------------------------------------------------------
# Command line


def parse_args(argv):
    ap = argparse.ArgumentParser(
        prog="rustorb-ifr2idl",
        description="Write the contents of Interface Repositories (or IFR data files) as IDL.",
        epilog=(
            "SOURCE is an IFR data file (Foo.ifr.json, of rustorb-idl -bifr) or the object "
            "reference of an Interface Repository (corbaloc::host:12809/InterfaceRepository, "
            "IOR:...; needs the rustorb package: pip install rustorb-idl[ifr]). Without -o or "
            "--single, the IDL goes to standard output. Definitions of the same repository ID "
            "in several sources must be the same: otherwise the conflicts are reported, nothing "
            "is written and the exit code is 1."
        ),
    )
    ap.add_argument("sources", nargs="+", metavar="SOURCE")
    ap.add_argument("-o", dest="outdir", metavar="DIR", help="write one file per top-level module into DIR")
    ap.add_argument("--single", metavar="FILE", help="write everything into one file")
    ap.add_argument(
        "--id", dest="ids", action="append", default=[], metavar="ID",
        help="only this definition and what it needs (repeatable)",
    )
    ap.add_argument(
        "--module", dest="modules", action="append", default=[], metavar="NAME",
        help="only this module (a scoped name such as RTC or A::B) and what it needs (repeatable)",
    )
    ap.add_argument(
        "-b", dest="backend", metavar="BACKEND",
        help="pass the IDL on to rustorb-idl -bBACKEND (python, c++11, java, rust...)",
    )
    ap.add_argument("-W", dest="backend_options", action="append", default=[], metavar="bOPTION",
                    help="an option for the backend, as rustorb-idl takes it (-Wbpackage=...)")
    ap.add_argument("-C", dest="backend_outdir", default=".", metavar="DIR",
                    help="where the backend writes (default: the current directory)")
    ap.add_argument("--orb-arg", dest="orb_args", action="append", default=[], metavar="ARG",
                    help="an argument for the ORB that reads repositories (-ORB... options; repeatable)")
    return ap.parse_args(argv)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    if args.outdir and args.single:
        sys.stderr.write("rustorb-ifr2idl: -o and --single cannot go together\n")
        return 2
    try:
        sources = load_sources(args.sources, args.orb_args)
        model = Model(sources)
        if model.conflicts:
            for c in model.conflicts:
                sys.stderr.write("rustorb-ifr2idl: %s\n" % c.text())
            sys.stderr.write("rustorb-ifr2idl: %d conflict(s); no IDL written\n" % len(model.conflicts))
            return 1
        items = model.select(args.ids, args.modules)
        header = header_of(args.sources)
        tmp = None
        outdir = args.outdir
        if not outdir and not args.single and args.backend:
            # Only for the backend: one file per module, as with -o.
            import tempfile

            tmp = outdir = tempfile.mkdtemp(prefix="rustorb-ifr2idl-")
        if outdir:
            texts = write_files(model, items, header)
        else:
            name = args.single or "-"
            texts = {os.path.basename(name): write_single(model, items, header)}
            outdir = os.path.dirname(args.single) if args.single else None
        if outdir is None:
            sys.stdout.write(texts["-"])
        else:
            if outdir:
                os.makedirs(outdir, exist_ok=True)
            for name, text in texts.items():
                with open(os.path.join(outdir, name), "w", encoding="utf-8", newline="\n") as f:
                    f.write(text)
        status = 0
        if args.backend:
            from . import cli

            for name in texts:
                gen = ["-b" + args.backend, "-C", args.backend_outdir, "-I", outdir or "."]
                gen += ["-W" + o for o in args.backend_options]
                gen.append(os.path.join(outdir or ".", name))
                status = cli.main(gen) or status
        if tmp:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)
        return status
    except Ifr2IdlError as e:
        sys.stderr.write("rustorb-ifr2idl: %s\n" % e)
        return 1


def main_exit():
    sys.exit(main())


if __name__ == "__main__":
    main_exit()
