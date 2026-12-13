"""The IFR backend (``-bifr``): an IFR data file for rustorb-ifr.

``rustorb-idl -bifr Foo.idl`` writes ``Foo.ifr.json``, the definitions of
``Foo.idl`` and of the files it includes, which rustorb's Interface
Repository (the rustorb-ifr crate) loads. The format is specified in
rustorb's ``docs/interface-repository.md`` ("IFR データファイル"); this is
version :data:`FORMAT_VERSION` of it.

In short, a definition is a JSON object with ``kind`` (a DefinitionKind of
the IFR: ``module``, ``constant``, ``struct``, ``union``, ``enum``,
``alias``, ``exception``, ``interface``, ``abstract_interface``,
``local_interface``, ``operation``, ``attribute``, ``value``,
``value_member``, ``value_box``, ``native``), ``name``, ``id`` (the
repository ID) and ``version``. Definitions directly in a module (or
outside modules), other than modules (which can be reopened in other
files), also have ``file``, the IDL file they are written in;
those nested in them are in the same file. Containers list what they
contain in ``contents``, in the order it is written. A type is
``{"kind": ...}`` for a type without a name and ``{"ref": ID}`` for a named
one.

The output is data, not a program: the GPL of the generator does not cover
it.
"""

import decimal
import json
import math
import os

from idl_parser import type as idl_type
from idl_parser import valuetype as idl_valuetype

from . import frontend as fe

#: The version of the data file format (``"rustorb_ifr"``).
FORMAT_VERSION = 1

#: The ``generator`` of the data files. It has no version number, so that
#: the output of a release does not change only because the release does.
GENERATOR = "rustorb-idl"

#: Basic types of :mod:`frontend` -> ``kind`` of a type without a name
#: (the PrimitiveKind of the IFR without its ``pk_``).
PRIMITIVE = {
    "void": "void",
    "short": "short",
    "long": "long",
    "ushort": "ushort",
    "ulong": "ulong",
    "longlong": "longlong",
    "ulonglong": "ulonglong",
    "float": "float",
    "double": "double",
    "longdouble": "longdouble",
    "boolean": "boolean",
    "char": "char",
    "wchar": "wchar",
    "octet": "octet",
    "any": "any",
    "Object": "objref",
    "TypeCode": "TypeCode",
    "Principal": "Principal",
}

_INTEGERS = ("short", "long", "ushort", "ulong", "octet")
_WIDE_INTEGERS = ("longlong", "ulonglong")
_FLOATS = ("float", "double", "longdouble")
_TEXT = ("char", "wchar", "string", "wstring")


class Options(object):
    pass


class IfrBackend(object):
    def __init__(self, spec, options=None):
        self.spec = spec
        self.options = options or Options()

    # -- the document ----------------------------------------------------

    def document(self):
        return {
            "rustorb_ifr": FORMAT_VERSION,
            "generator": GENERATOR,
            "source": os.path.basename(self.spec.path),
            "definitions": self.contents(self.spec.root),
        }

    def text(self):
        return json.dumps(self.document(), indent=2, ensure_ascii=False) + "\n"

    def contents(self, scope):
        out = []
        for d in fe.members_of(scope):
            item = self.definition(d)
            if item is not None:
                out.append(item)
        return out

    # -- definitions -----------------------------------------------------

    def head(self, node, kind, rid=None):
        rid = rid or fe.repository_id(node)
        item = {"kind": kind, "name": node.name, "id": rid, "version": version_of(rid)}
        parent = node.parent
        if kind != "module" and parent is not None and (parent.parent is None or fe.is_module(parent)):
            fp = getattr(node, "filepath", None)
            if fp:
                item["file"] = os.path.basename(fp)
        return item

    def definition(self, node):
        """The JSON object of a definition, or None for one that has no
        object of its own (a forward declaration)."""
        if fe.is_bitmask(node) or fe.is_bitset(node):
            raise fe.GeneratorError(
                "%s %s has no form in the Interface Repository" % (fe.kind_name(node), node.name), node
            )
        if fe.is_forward(node):
            self.check_defined(node)
            return None
        if fe.is_module(node):
            item = self.head(node, "module")
            item["contents"] = self.contents(node)
            return item
        if fe.is_const(node):
            return self.constant(node)
        if fe.is_enum(node):
            item = self.head(node, "enum")
            item["members"] = [v.name for v in node.values]
            return item
        if fe.is_typedef(node):
            item = self.head(node, "alias")
            item["type"] = self.type(node.type, node)
            return item
        if fe.is_exception(node):
            return self.struct(node, "exception")
        if fe.is_struct(node):
            return self.struct(node, "struct")
        if fe.is_union(node):
            return self.union(node)
        if fe.is_valuetype(node):
            if node.is_boxed:
                item = self.head(node, "value_box")
                item["type"] = self.type(node.boxed_type, node)
                return item
            return self.valuetype(node)
        if fe.is_interface(node):
            return self.interface(node)
        if fe.is_operation(node):
            return self.operation(node)
        if fe.is_attribute(node):
            return self.attribute(node)
        if fe.is_native(node):
            return self.head(node, "native")
        raise fe.GeneratorError(
            "%s definitions have no form in the Interface Repository" % fe.kind_name(node), node
        )

    def check_defined(self, fwd):
        """A forward declaration must be followed by the definition: the
        IFR has nothing to describe the type with otherwise."""
        for d in fwd.parent.definitions:
            if d is not fwd and d.name == fwd.name and type(d) is type(fwd) and not fe.is_forward(d):
                return
        raise fe.GeneratorError(
            "%s %s is declared but not defined, which the Interface Repository cannot describe"
            % (fe.kind_name(fwd), fwd.name),
            fwd,
        )

    def constant(self, node):
        item = self.head(node, "constant")
        t = fe.type_of(node.type, node)
        r = t.resolved()
        if r.kind == "fixed" and t.kind == "fixed" and not t.digits:
            # const fixed F = 1.50d; the type is that of the literal.
            digits, scale = fixed_digits(node.value)
            item["type"] = {"kind": "fixed", "digits": digits, "scale": scale}
        else:
            item["type"] = self.type(node.type, node)
        item["value"] = self.value(node.value, r, node)
        return item

    def struct(self, node, kind):
        if getattr(node, "base", None) is not None:
            raise fe.GeneratorError(
                "struct inheritance (%s) has no form in the Interface Repository" % node.name, node
            )
        item = self.head(node, kind)
        item["members"] = [{"name": m.name, "type": self.type(m.type, m)} for m in node.members]
        self.nested(node, item)
        return item

    def union(self, node):
        item = self.head(node, "union")
        disc = fe.type_of(node.discriminator_type, node)
        item["discriminator"] = self.type(node.discriminator_type, node)
        rdisc = disc.resolved()
        members = []
        for m in node.members:
            member = {
                "name": m.name,
                "type": self.type(m.type, m),
                "labels": [self.value(label, rdisc, m) for label in m.labels],
            }
            if m.is_default:
                member["default"] = True
            members.append(member)
        item["members"] = members
        self.nested(node, item)
        return item

    def nested(self, node, item):
        """The types defined in a struct, union or exception."""
        contents = self.contents(node)
        if contents:
            item["contents"] = contents

    def interface(self, node):
        if node.is_abstract:
            kind = "abstract_interface"
        elif node.is_local:
            kind = "local_interface"
        else:
            kind = "interface"
        item = self.head(node, kind)
        item["bases"] = [fe.repository_id(b) for b in interface_bases(node)]
        item["contents"] = self.contents(node)
        return item

    def operation(self, node):
        item = self.head(node, "operation")
        item["result"] = self.type(node.returns, node)
        item["mode"] = "oneway" if node.oneway else "normal"
        item["params"] = [
            {"name": a.name, "type": self.type(a.type, a), "mode": a.direction} for a in node.arguments
        ]
        item["exceptions"] = [fe.repository_id(e) for e in fe.raised_exceptions(node)]
        item["contexts"] = list(node.contexts or [])
        return item

    def attribute(self, node):
        item = self.head(node, "attribute")
        item["type"] = self.type(node.type, node)
        item["mode"] = "readonly" if node.readonly else "normal"
        item["get_exceptions"] = [fe.repository_id(e) for e in resolve_exceptions(node, node.getraises)]
        item["put_exceptions"] = [fe.repository_id(e) for e in resolve_exceptions(node, node.setraises)]
        return item

    def valuetype(self, node):
        item = self.head(node, "value")
        base = fe.concrete_base(node)
        item["abstract"] = bool(node.is_abstract)
        item["custom"] = bool(node.is_custom)
        item["truncatable"] = bool(node.is_truncatable)
        item["base"] = fe.repository_id(base) if base is not None else None
        item["abstract_bases"] = [fe.repository_id(b) for b in fe.value_bases(node) if b is not base]
        item["supports"] = [fe.repository_id(i) for i in fe.supported_interfaces(node)]
        initializers = []
        contents = []
        rid = fe.repository_id(node)
        for d in fe.members_of(node):
            if isinstance(d, idl_valuetype.IDLFactory):
                initializers.append(
                    {
                        "name": d.name,
                        "params": [{"name": a.name, "type": self.type(a.type, a)} for a in d.arguments],
                        "exceptions": [fe.repository_id(e) for e in (getattr(d, "exceptions", None) or [])],
                    }
                )
            elif isinstance(d, idl_valuetype.IDLStateMember):
                member = self.head(d, "value_member", member_id(rid, d.name))
                member["type"] = self.type(d.type, d)
                member["access"] = "public" if d.is_public else "private"
                contents.append(member)
            else:
                sub = self.definition(d)
                if sub is not None:
                    contents.append(sub)
        item["initializers"] = initializers
        item["contents"] = contents
        return item

    # -- types -----------------------------------------------------------

    def type(self, t, where):
        """The JSON of the idl_parser type node ``t``."""
        if isinstance(t, idl_type.IDLBasicType):
            if t.obj is None:
                raise fe.GeneratorError("Can not find the type %s" % t.ref_name, where)
            return self.type(t.obj, where)
        if isinstance(t, idl_type.IDLPrimitive) and " ".join(t.name.split()) == "ValueBase":
            return {"kind": "value_base"}
        if isinstance(t, idl_type.IDLSequence):
            return {"kind": "sequence", "bound": t.bound or 0, "element": self.type(t.inner_type, where)}
        if isinstance(t, idl_type.IDLArray):
            return {"kind": "array", "length": t.size, "element": self.type(t.inner_type, where)}
        ty = fe.type_of(t, where)
        k = ty.kind
        if k in PRIMITIVE:
            return {"kind": PRIMITIVE[k]}
        if k in ("string", "wstring"):
            out = {"kind": k}
            if ty.bound:
                out["bound"] = ty.bound
            return out
        if k == "fixed":
            return {"kind": "fixed", "digits": ty.digits, "scale": ty.scale}
        if k == "named":
            return {"ref": fe.repository_id(ty.node)}
        raise fe.GeneratorError(
            "the type %s has no form in the Interface Repository" % fe.CXX_ONLY.get(k, k), where
        )

    def value(self, value, r, where):
        """The JSON of a constant or union label ``value`` whose type, with
        typedefs followed, is the :class:`frontend.Type` ``r``."""
        k = r.kind
        if k == "named" and fe.is_enum(r.node):
            return getattr(value, "name", value)
        if k in _INTEGERS:
            return int(value)
        if k in _WIDE_INTEGERS:
            return str(int(value))
        if k in _FLOATS:
            v = float(value)
            if math.isnan(v):
                return "NaN"
            if math.isinf(v):
                return "Infinity" if v > 0 else "-Infinity"
            return v
        if k == "boolean":
            if isinstance(value, str):
                return value.strip().upper() == "TRUE"
            return bool(value)
        if k == "fixed":
            return format(decimal.Decimal(str(value)), "f")
        if k in _TEXT:
            return str(value)
        raise fe.GeneratorError("a constant of type %s has no value in the Interface Repository" % k, where)


# ---------------------------------------------------------------------------
# Helpers


def version_of(rid):
    """The version of a repository ID: what follows the last ``:`` of an
    ``IDL:`` ID, 1.0 for other formats."""
    if rid.startswith("IDL:") and rid.count(":") >= 2:
        return rid.rsplit(":", 1)[1]
    return "1.0"


def member_id(owner, name):
    """The repository ID of a state member of the valuetype whose ID is
    ``owner``: the member's name in the valuetype's scope, version 1.0."""
    if owner.startswith("IDL:") and owner.count(":") >= 2:
        body = owner[len("IDL:") :].rsplit(":", 1)[0]
        return "IDL:%s/%s:1.0" % (body, name)
    return "%s/%s" % (owner, name)


def fixed_digits(value):
    """``(digits, scale)`` of a fixed-point literal, without its leading
    and trailing zeros."""
    d = decimal.Decimal(str(value)).normalize()
    sign, digits, exponent = d.as_tuple()
    if d == 0:
        return 1, 0
    if exponent >= 0:
        return len(digits) + exponent, 0
    return max(len(digits), -exponent), -exponent


def interface_bases(node):
    out = []
    for b in node.inheritances:
        b = b if fe.is_interface(b) else b.obj
        if fe.is_forward(b):
            b = fe.full_definition(b) or b
        out.append(b)
    return out


def resolve_exceptions(node, names):
    """The exception definitions of the names in ``getraises`` /
    ``setraises``."""
    out = []
    for n in names or []:
        if hasattr(n, "repository_id"):
            out.append(n)
            continue
        find = getattr(node.root_node, "find_exceptions", None)
        found = find(str(n), scope=node) if find is not None else []
        if not found:
            raise fe.GeneratorError("Can not find the exception %s" % n, node)
        out.append(found[0])
    return out


def output_name(spec):
    return os.path.splitext(os.path.basename(spec.path))[0] + ".ifr.json"


def write_outputs(backend, outdir):
    path = os.path.join(outdir, output_name(backend.spec))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(backend.text())
