"""DDS type support in the Rust backend: ``-Wbdds`` and ``-Wbdds_only``.

Structs, unions, enums and bitmasks get an impl of
``rustorb_typesupport::TypeSupport`` (XCDR1 and XCDR2, DDS-XTypes 1.3
clause 7.4), and the structs and unions that are not nested (DDS-XTypes
7.3.1.2.1.7, 7.3.1.2.1.16) an impl of ``rustorb_typesupport::TopicType``.
The code refers to the runtime only by the absolute path of
``-Wbtypesupport`` (``::rustorb_typesupport`` by default).

With ``-Wbdds`` the same Rust types also have the CORBA impls; with
``-Wbdds_only`` they do not, and the annotations GIOP has no form for
(``@optional``, ``@external``, ``@value``) and the types only DDS has
(``int8``, ``bitmask``) can be used.

The annotations read here are ``@key``, ``@id``, ``@autoid``, ``@hashid``,
``@optional``, ``@external``, ``@must_understand``, ``@final``,
``@appendable``, ``@mutable``, ``@extensibility``, ``@nested``,
``@default_nested``, ``@topic``, ``@bit_bound``, ``@value``,
``@position`` and ``@default_literal`` (see frontend.py).

Recursive types (DDS-XTypes 7.3.4.8) and bitsets are written as
rustorb-dds describes them; see recursion.py and :meth:`DdsMixin.bitset`.
"""

from . import frontend as fe
from . import recursion

# basic IDL type -> descriptor (a TypeSupport) of rustorb-typesupport, or a
# Rust type that is its own descriptor.
DDS_BASIC = {
    "boolean": "bool",
    "octet": "u8",
    "int8": "i8",
    "short": "i16",
    "ushort": "u16",
    "long": "i32",
    "ulong": "u32",
    "longlong": "i64",
    "ulonglong": "u64",
    "float": "f32",
    "double": "f64",
}

# Kinds that have no form in DDS.
NO_DDS = {
    "any": "any",
    "Object": "Object",
    "TypeCode": "TypeCode",
    "Principal": "Principal",
    "fixed": "fixed",
    "void": "void",
}


# Member annotations that change what is written or read, which the DDS
# code does not implement yet: refused rather than ignored.
NOT_YET = ("non_serialized", "default", "try_construct")


def enum_holder(bits):
    """The integer type an enum of ``bits`` bits is written as
    (DDS-XTypes Table 32)."""
    if bits <= 8:
        return "i8"
    if bits <= 16:
        return "i16"
    return "i32"


def bitmask_holder(bits):
    """The integer type a bitmask of ``bits`` bits is written as
    (DDS-XTypes Table 33)."""
    if bits <= 8:
        return "u8"
    if bits <= 16:
        return "u16"
    if bits <= 32:
        return "u32"
    return "u64"


class DdsMember(object):
    """A member of a struct, as the DDS code sees it."""

    def __init__(self, node, field, t, mid):
        self.node = node
        self.field = field
        self.type = t
        self.id = mid
        self.key = fe.is_key(node)
        self.optional = fe.is_optional(node)
        self.external = fe.is_external(node)
        self.must_understand = fe.must_understand(node)
        if self.key and self.optional:
            raise fe.GeneratorError("%s cannot be both @key and @optional" % node.name, node)
        for name in NOT_YET:
            if fe.annotation(node, name) is not None:
                raise fe.GeneratorError(
                    "@%s (on %s) is not supported for DDS yet" % (name, node.name), node
                )


class DdsMixin(object):
    """The DDS part of :class:`rust_backend.RustBackend`."""

    @property
    def TS(self):
        return self.opt.typesupport

    @property
    def TST(self):
        return self.TS + "::TypeSupport"

    def default_extensibility(self):
        return self.opt.extensibility

    def check_dds(self, t, where):
        if t.kind in NO_DDS:
            raise fe.GeneratorError("%s has no form in DDS" % NO_DDS[t.kind], where)

    def dds_desc(self, t, cur, where=None):
        """The TypeSupport descriptor of ``t``."""
        k = t.kind
        TS = self.TS
        self.check_dds(t, where)
        if k in DDS_BASIC:
            return DDS_BASIC[k]
        if k == "char":
            return TS + "::Char8"
        if k == "wchar":
            return TS + "::Char16"
        if k == "longdouble":
            return TS + "::LongDouble"
        if k == "string":
            return "%s::BoundedStr<%d>" % (TS, t.bound) if t.bound else TS + "::Str"
        if k == "wstring":
            return "%s::BoundedWStr<%d>" % (TS, t.bound) if t.bound else TS + "::WStr"
        if k == "sequence":
            inner = self.dds_desc(t.content, cur, where)
            if t.bound:
                return "%s::BoundedSeq<%s, %d>" % (TS, inner, t.bound)
            return "%s::Seq<%s>" % (TS, inner)
        if k == "array":
            return "%s::Array<%s, %d>" % (TS, self.dds_desc(t.content, cur, where), t.length)
        if k in ("bitmask", "bitset"):
            return self.ref(t.node, cur)
        if k == "named":
            n = self.full(t.node)
            if fe.is_typedef(n):
                return self.dds_desc(fe.type_of(n.type, n), cur, where)
            if fe.is_struct(n) or fe.is_union(n) or fe.is_enum(n) or fe.is_bitmask(n):
                return self.ref(n, cur)
            raise fe.GeneratorError(
                "the %s %s has no form in DDS" % (fe.kind_name(n), n.name), where
            )
        raise fe.GeneratorError("no DDS type for %r" % t, where)

    def dds_call(self, t, cur, fn, where=None, external=False):
        d = self.dds_desc(t, cur, where)
        if external:
            d = "%s::External<%s>" % (self.TS, d)
        return "<%s as %s>::%s" % (d, self.TST, fn)

    def dds_member_desc(self, m, cur, where):
        d = self.dds_desc(m.type, cur, where)
        if m.external:
            d = "%s::External<%s>" % (self.TS, d)
        return d

    def dds_field_type(self, node, t, cur):
        """The Rust type of a struct member, with ``@external`` (a Box) and
        ``@optional`` (an Option)."""
        rt = self.rtype(t, cur, node)
        if self.corba:
            return rt
        if fe.is_external(node):
            rt = "::std::boxed::Box<%s>" % rt
        if fe.is_optional(node):
            rt = "::std::option::Option<%s>" % rt
        return rt

    def dds_field_props(self, node, t, seen):
        p = self.props(t, seen)
        if self.corba:
            return p
        copy, peq, eq, dflt = p
        if fe.is_external(node):
            copy = False
        if fe.is_optional(node):
            dflt = True
        return (copy, peq, eq, dflt)

    def extensibility_expr(self, kind):
        return "%s::Extensibility::%s" % (self.TS, kind.capitalize())

    # -- structs ---------------------------------------------------------

    def dds_members(self, node, fields):
        ms = list(node.members)
        ids = fe.member_ids(node, ms)
        return [
            DdsMember(m, f, fe.type_of(m.type, m), mid) for m, f, mid in zip(ms, fields, ids)
        ]

    def check_by_value(self, node):
        """Refuses a recursive type that holds itself (or another type of
        its group) by value: a Rust type cannot, but through a sequence or
        ``@external`` (a Box)."""
        held = recursion.held_by_value(node, lambda m: not self.corba and fe.is_external(m))
        if held:
            m, t = held
            raise fe.GeneratorError(
                "%s holds %s, which depends on %s, by value: in Rust a recursive type is held "
                "only through a sequence or @external" % (node.name, t.name, node.name), m)

    def dds_struct(self, w, node, cur, name, fields):
        self.check_by_value(node)
        members = self.dds_members(node, fields)
        kind = fe.extensibility(node, self.default_extensibility())
        TS, TST = self.TS, self.TST
        agg = TS + "::aggregate"
        keys = [m for m in members if m.key]
        holder = sorted(keys or members, key=lambda m: m.id)
        mv = "v" if members else "_v"

        w("impl %s for %s {" % (TST, name))
        w.indent()
        w("type Rust = %s;" % name)
        w()
        # write
        w("fn write(%s: &%s, enc: &mut %s::Encoder) -> %s::Result<()> {" % (mv, name, TS, TS))
        w.indent()
        w("let s = %s::begin(enc, %s);" % (agg, self.extensibility_expr(kind)))
        for m in members:
            d = self.dds_member_desc(m, cur, node)
            mu = "true" if m.must_understand else "false"
            if kind == "mutable":
                if m.optional:
                    w("if let Some(x) = &v.%s {" % m.field)
                    w("    %s::write_member::<%s>(x, %d, %s, enc)?;" % (agg, d, m.id, mu))
                    w("}")
                else:
                    w("%s::write_member::<%s>(&v.%s, %d, %s, enc)?;" % (agg, d, m.field, m.id, mu))
            elif m.optional:
                w("%s::write_optional::<%s>(v.%s.as_ref(), %d, %s, enc)?;" % (agg, d, m.field, m.id, mu))
            else:
                w("<%s as %s>::write(&v.%s, enc)?;" % (d, TST, m.field))
        w("%s::end(enc, s)" % agg)
        w.dedent()
        w("}")
        w()
        # read
        w("fn read(dec: &mut %s::Decoder<'_>) -> %s::Result<%s> {" % (TS, TS, name))
        w.indent()
        w("let s = %s::begin_read(dec, %s)?;" % (agg, self.extensibility_expr(kind)))
        if kind == "mutable":
            for m in members:
                w("let mut m_%s = None;" % m.field.replace("r#", ""))
            w("while let Some(m) = %s::next_member(dec, &s)? {" % agg)
            w.indent()
            w("match m.id() {")
            w.indent()
            for m in members:
                d = self.dds_member_desc(m, cur, node)
                w("%d => m_%s = Some(<%s as %s>::read(dec)?)," % (m.id, m.field.replace("r#", ""), d, TST))
            w("_ => m.unknown()?,")
            w.dedent()
            w("}")
            w("%s::end_member(dec, m)?;" % agg)
            w.dedent()
            w("}")
            w("%s::end_read(dec, s)?;" % agg)
            w("Ok(%s {" % name)
            for m in members:
                local = "m_" + m.field.replace("r#", "")
                p = self.dds_field_props(m.node, m.type, (self.full(node),))
                if m.optional:
                    w("    %s: %s," % (m.field, local))
                elif p[3] and not m.key:
                    w("    %s: %s.unwrap_or_default()," % (m.field, local))
                else:
                    w("    %s: %s.ok_or(%s::Error::MissingMember(%d))?," % (m.field, local, TS, m.id))
            w("})")
        else:
            # The members an older version of an appendable type did not
            # have take their default values.
            w("let v = %s {" % name)
            for m in members:
                d = self.dds_member_desc(m, cur, node)
                if m.optional:
                    read = "%s::read_optional::<%s>(dec)?" % (agg, d)
                    absent = "None"
                else:
                    read = "<%s as %s>::read(dec)?" % (d, TST)
                    p = self.dds_field_props(m.node, m.type, (self.full(node),))
                    absent = "Default::default()" if p[3] and not m.key else None
                if kind == "appendable" and absent is not None:
                    w("    %s: if %s::has_more(dec, &s) {" % (m.field, agg))
                    w("        %s" % read)
                    w("    } else {")
                    w("        %s" % absent)
                    w("    },")
                else:
                    w("    %s: %s," % (m.field, read))
            w("};")
            w("%s::end_read(dec, s)?;" % agg)
            w("Ok(v)")
        w.dedent()
        w("}")
        w()
        # key holder
        hv = "v" if holder else "_v"
        w("fn write_key(%s: &%s, %senc: &mut %s::Encoder) -> %s::Result<()> {" % (hv, name, "" if holder else "_", TS, TS))
        w.indent()
        for m in holder:
            d = self.dds_member_desc(m, cur, node)
            if m.optional:
                w("%s::write_optional_key::<%s>(v.%s.as_ref(), enc)?;" % (agg, d, m.field))
            else:
                w("<%s as %s>::write_key(&v.%s, enc)?;" % (d, TST, m.field))
        w("Ok(())")
        w.dedent()
        w("}")
        w()
        if recursion.is_recursive(node, key_deps):
            self.dds_unbounded_key(w)
            w.dedent()
            w("}")
            w()
            self.dds_topic(w, node, name, kind, bool(keys))
            if self.opt.xtypes:
                self.xtypes_impl(w, node, cur, name)
            return
        w("fn max_key_end(offset: usize) -> Option<usize> {")
        w.indent()
        for m in holder:
            d = self.dds_member_desc(m, cur, node)
            if m.optional:
                w("let offset = <bool as %s>::max_key_end(offset)?;" % TST)
            w("let offset = <%s as %s>::max_key_end(offset)?;" % (d, TST))
        w("Some(offset)")
        w.dedent()
        w("}")
        w.dedent()
        w("}")
        w()
        self.dds_topic(w, node, name, kind, bool(keys))
        if self.opt.xtypes:
            self.xtypes_impl(w, node, cur, name)

    def dds_unbounded_key(self, w):
        """``max_key_end`` of a type whose key holder contains itself: it
        has no bound."""
        w("fn max_key_end(_offset: usize) -> Option<usize> {")
        w("    None")
        w("}")

    def dds_topic(self, w, node, name, kind, keyed):
        if fe.is_nested(node):
            return
        w("impl %s::TopicType for %s {" % (self.TS, name))
        w('    const TYPE_NAME: &\'static str = "%s";' % "::".join(fe.scope_path(node)))
        w("    const EXTENSIBILITY: %s::Extensibility = %s;" % (self.TS, self.extensibility_expr(kind)))
        w("    const KEYED: bool = %s;" % ("true" if keyed else "false"))
        w("}")
        w()

    def check_dds_struct_members(self, node):
        if self.corba:
            return
        for m in node.members:
            if fe.annotation(m, "value") is not None:
                raise fe.GeneratorError("@value applies to enumerators, not to %s" % m.name, m)

    # -- unions ----------------------------------------------------------

    def dds_union(self, w, node, cur, name, disc, cases, default_index, variants, carries,
                  has_implicit, lit, covered):
        kind = fe.extensibility(node, self.default_extensibility())
        if kind == "mutable":
            raise fe.GeneratorError(
                "mutable unions are not supported for DDS yet (union %s)" % node.name, node
            )
        for m in node.members:
            if fe.is_optional(m) or fe.is_external(m) or fe.is_key(m):
                raise fe.GeneratorError(
                    "@optional, @external and @key are not supported on union members (%s)" % m.name,
                    m,
                )
        self.check_by_value(node)
        TS, TST = self.TS, self.TST
        agg = TS + "::aggregate"
        dd = self.dds_desc(disc, cur, node)
        labels = [l for ls, _, _ in cases for l in ls]
        all_labels = [lit(l) for l in labels]

        def body(w, fn):
            w("match v {")
            w.indent()
            for i, (ls, m, t) in enumerate(cases):
                md = self.dds_desc(t, cur, node)
                if carries[i]:
                    w("%s::%s(d, m) => {" % (name, variants[i]))
                    w.indent()
                    if i == default_index:
                        if all_labels:
                            w("if matches!(*d, %s) {" % " | ".join(all_labels))
                            w("    return Err(%s::Error::InvalidDiscriminator);" % TS)
                            w("}")
                    else:
                        w("if !matches!(*d, %s) {" % " | ".join(lit(l) for l in ls))
                        w("    return Err(%s::Error::InvalidDiscriminator);" % TS)
                        w("}")
                    w("<%s as %s>::write(d, enc)?;" % (dd, TST))
                    w("<%s as %s>::%s(m, enc)?;" % (md, TST, fn))
                    w.dedent()
                    w("}")
                else:
                    w("%s::%s(m) => {" % (name, variants[i]))
                    w("    <%s as %s>::write(&%s, enc)?;" % (dd, TST, lit(ls[0])))
                    w("    <%s as %s>::%s(m, enc)?;" % (md, TST, fn))
                    w("}")
            if has_implicit:
                w("%s::Default(d) => {" % name)
                w.indent()
                if all_labels:
                    w("if matches!(*d, %s) {" % " | ".join(all_labels))
                    w("    return Err(%s::Error::InvalidDiscriminator);" % TS)
                    w("}")
                w("<%s as %s>::write(d, enc)?;" % (dd, TST))
                w.dedent()
                w("}")
            w.dedent()
            w("}")

        w("#[allow(clippy::manual_range_patterns)]")
        w("impl %s for %s {" % (TST, name))
        w.indent()
        w("type Rust = %s;" % name)
        w()
        w("fn write(v: &%s, enc: &mut %s::Encoder) -> %s::Result<()> {" % (name, TS, TS))
        w.indent()
        w("let s = %s::begin(enc, %s);" % (agg, self.extensibility_expr(kind)))
        body(w, "write")
        w("%s::end(enc, s)" % agg)
        w.dedent()
        w("}")
        w()
        w("fn read(dec: &mut %s::Decoder<'_>) -> %s::Result<%s> {" % (TS, TS, name))
        w.indent()
        w("let s = %s::begin_read(dec, %s)?;" % (agg, self.extensibility_expr(kind)))
        w("let d = <%s as %s>::read(dec)?;" % (dd, TST))
        w("let v = match d {")
        w.indent()
        for i, (ls, m, t) in enumerate(cases):
            if i == default_index:
                continue
            mr = "<%s as %s>::read(dec)?" % (self.dds_desc(t, cur, node), TST)
            pat = " | ".join(lit(l) for l in ls)
            if carries[i]:
                w("%s => %s::%s(d, %s)," % (pat, name, variants[i], mr))
            else:
                w("%s => %s::%s(%s)," % (pat, name, variants[i], mr))
        if default_index >= 0:
            t = cases[default_index][2]
            w("_ => %s::%s(d, <%s as %s>::read(dec)?)," % (name, variants[default_index], self.dds_desc(t, cur, node), TST))
        elif has_implicit:
            w("_ => %s::Default(d)," % name)
        elif not covered:
            w("_ => return Err(%s::Error::InvalidDiscriminator)," % TS)
        w.dedent()
        w("};")
        w("%s::end_read(dec, s)?;" % agg)
        w("Ok(v)")
        w.dedent()
        w("}")
        w()
        w("fn write_key(v: &%s, enc: &mut %s::Encoder) -> %s::Result<()> {" % (name, TS, TS))
        w.indent()
        body(w, "write_key")
        w("Ok(())")
        w.dedent()
        w("}")
        w()
        if recursion.is_recursive(node, key_deps):
            self.dds_unbounded_key(w)
        else:
            w("fn max_key_end(offset: usize) -> Option<usize> {")
            w.indent()
            w("let offset = <%s as %s>::max_key_end(offset)?;" % (dd, TST))
            w("let end = offset;")
            for _, _, t in cases:
                w("let end = end.max(<%s as %s>::max_key_end(offset)?);" % (self.dds_desc(t, cur, node), TST))
            w("Some(end)")
            w.dedent()
            w("}")
        w.dedent()
        w("}")
        w()
        self.dds_topic(w, node, name, kind, False)
        if self.opt.xtypes:
            self.xtypes_impl(w, node, cur, name)

    # -- enums -----------------------------------------------------------

    def enum_values(self, node):
        """``(name, value)`` of the enumerators: their ``@value``, else the
        previous value plus one (DDS-XTypes 7.3.1.2.1.5); idl_parser
        computes these."""
        return [(v.name, v.value) for v in node.values]

    def dds_enum_methods(self, w, node, name, values):
        """``value`` and ``from_value``, in the inherent impl of the enum."""
        pairs = [(variant, value) for variant, (_, value) in zip(values, self.enum_values(node))]
        w()
        w("/// The value of the enumerator (its `@value`).")
        w("pub fn value(self) -> i32 {")
        w("    match self {")
        for variant, value in pairs:
            w("        %s::%s => %d," % (name, variant, value))
        w("    }")
        w("}")
        w()
        w("/// The enumerator of value `v`.")
        w("pub fn from_value(v: i32) -> Option<%s> {" % name)
        w("    match v {")
        for variant, value in pairs:
            w("        %d => Some(%s::%s)," % (value, name, variant))
        w("        _ => None,")
        w("    }")
        w("}")

    def dds_enum(self, w, node, name, cur):
        bits = fe.bit_bound(node, 32, 1, 32)
        holder = enum_holder(bits)
        lo, hi = -(1 << (int(holder[1:]) - 1)), (1 << (int(holder[1:]) - 1)) - 1
        for vname, value in self.enum_values(node):
            if not lo <= value <= hi:
                raise fe.GeneratorError(
                    "the value %d of %s does not fit in @bit_bound(%d)" % (value, vname, bits), node
                )
        TS, TST = self.TS, self.TST
        w("impl %s for %s {" % (TST, name))
        w.indent()
        w("type Rust = %s;" % name)
        w()
        value = "v.value()" if holder == "i32" else "(v.value() as %s)" % holder
        widened = "v" if holder == "i32" else "i32::from(v)"
        w("fn write(v: &%s, enc: &mut %s::Encoder) -> %s::Result<()> {" % (name, TS, TS))
        w("    <%s as %s>::write(&%s, enc)" % (holder, TST, value))
        w("}")
        w()
        w("fn read(dec: &mut %s::Decoder<'_>) -> %s::Result<%s> {" % (TS, TS, name))
        w("    let v = <%s as %s>::read(dec)?;" % (holder, TST))
        w("    %s::from_value(%s).ok_or(%s::Error::InvalidEnumValue(i64::from(v)))" % (name, widened, TS))
        w("}")
        w()
        w("fn max_key_end(offset: usize) -> Option<usize> {")
        w("    <%s as %s>::max_key_end(offset)" % (holder, TST))
        w("}")
        w.dedent()
        w("}")
        w()
        if self.opt.xtypes:
            self.xtypes_impl(w, node, cur, name)

    # -- bitmasks --------------------------------------------------------

    def bitmask(self, w, node, cur):
        if not self.dds:
            raise fe.GeneratorError(
                "bitmask %s is mapped to Rust only for DDS (-Wbdds or -Wbdds_only)" % node.name, node
            )
        name = self.item_name(node)
        self.claim(cur, name, "bitmask %s" % node.name, node)
        bits = node.bit_bound
        holder = bitmask_holder(bits)
        from .rust_backend import ident, screaming

        flags = [(ident(screaming(v.name)), v.position, v.name) for v in node.values]
        if len(set(f for f, _, _ in flags)) != len(flags):
            raise fe.GeneratorError("values of %s map to the same Rust name" % node.name, node)
        for _, pos, vname in flags:
            if pos >= bits:
                raise fe.GeneratorError(
                    "the position %d of %s is not below @bit_bound(%d)" % (pos, vname, bits), node
                )
        TS, TST = self.TS, self.TST
        self.doc(w, node, "IDL bitmask")
        w("#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default)]")
        w("pub struct %s(pub %s);" % (name, holder))
        w()
        w("impl %s {" % name)
        w.indent()
        for f, pos, vname in flags:
            w("/// `%s` (bit %d)." % (vname, pos))
            w("pub const %s: %s = %s(1 << %d);" % (f, name, name, pos))
        w("/// No flag.")
        w("pub const EMPTY: %s = %s(0);" % (name, name))
        w()
        w("/// The bits.")
        w("pub const fn bits(self) -> %s {" % holder)
        w("    self.0")
        w("}")
        w()
        w("/// Whether every flag of `other` is set in `self`.")
        w("pub const fn contains(self, other: %s) -> bool {" % name)
        w("    self.0 & other.0 == other.0")
        w("}")
        w.dedent()
        w("}")
        w()
        for trait, op in (("BitOr", "|"), ("BitAnd", "&"), ("BitXor", "^")):
            w("impl ::std::ops::%s for %s {" % (trait, name))
            w("    type Output = %s;" % name)
            w("    fn %s(self, rhs: %s) -> %s {" % (_snake_op(trait), name, name))
            w("        %s(self.0 %s rhs.0)" % (name, op))
            w("    }")
            w("}")
            w()
            w("impl ::std::ops::%sAssign for %s {" % (trait, name))
            w("    fn %s_assign(&mut self, rhs: %s) {" % (_snake_op(trait), name))
            w("        self.0 %s= rhs.0;" % op)
            w("    }")
            w("}")
            w()
        w("impl %s for %s {" % (TST, name))
        w.indent()
        w("type Rust = %s;" % name)
        w()
        w("fn write(v: &%s, enc: &mut %s::Encoder) -> %s::Result<()> {" % (name, TS, TS))
        w("    <%s as %s>::write(&v.0, enc)" % (holder, TST))
        w("}")
        w()
        w("fn read(dec: &mut %s::Decoder<'_>) -> %s::Result<%s> {" % (TS, TS, name))
        w("    <%s as %s>::read(dec).map(%s)" % (holder, TST, name))
        w("}")
        w()
        w("fn max_key_end(offset: usize) -> Option<usize> {")
        w("    <%s as %s>::max_key_end(offset)" % (holder, TST))
        w("}")
        w.dedent()
        w("}")
        w()
        if self.opt.xtypes:
            self.xtypes_impl(w, node, cur, name)

    # -- bitsets ---------------------------------------------------------

    def bitset(self, w, node, cur):
        """A struct of the named bitfields, sent as the smallest unsigned
        integer that holds them, the first bitfield in the least
        significant bits (rustorb-xtypes's BitsetType)."""
        if not self.dds:
            raise fe.GeneratorError(
                "bitset %s is mapped to Rust only for DDS (-Wbdds or -Wbdds_only)" % node.name, node
            )
        from .rust_backend import ident, snake

        name = self.item_name(node)
        self.claim(cur, name, "bitset %s" % node.name, node)
        fields = fe.bitset_fields(node)
        names = [ident(snake(f.name)) for f in fields]
        if len(set(names)) != len(names):
            raise fe.GeneratorError("bitfields of %s map to the same Rust name" % node.name, node)
        bits = fe.bitset_holder_bits(fields)
        holder = "u%d" % bits
        TS, TST = self.TS, self.TST
        self.doc(w, node, "IDL bitset")
        w("#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default)]")
        w("pub struct %s {" % name)
        for f, n in zip(fields, names):
            w("    /// `bitfield<%d>` at bit %d." % (f.bits, f.position))
            w("    pub %s: %s," % (n, RUST_BITFIELD[f.kind]))
        w("}")
        w()
        w("impl %s {" % name)
        w.indent()
        w("/// The bits, as they are sent: each bitfield at its position.")
        w("pub fn to_bits(self) -> %s {" % holder)
        w.indent()
        if fields:
            parts = []
            for f, n in zip(fields, names):
                rt = RUST_BITFIELD[f.kind]
                if rt == "bool" or not f.signed:
                    v = "u64::from(self.%s)" % n
                else:
                    v = "(self.%s as u64)" % n
                if f.kind != "boolean" and f.bits < 64:
                    v = "(%s & 0x%x)" % (v, (1 << f.bits) - 1)
                if f.position:
                    v = "(%s << %d)" % (v, f.position)
                parts.append(v)
            expr = " | ".join(parts)
            w("(%s) as %s" % (expr, holder) if bits < 64 else expr)
        else:
            w("0")
        w.dedent()
        w("}")
        w()
        w("/// The bitfields of the bits `bits`; the bits beyond them are dropped.")
        w("pub fn from_bits(%s: %s) -> %s {" % ("bits" if fields else "_bits", holder, name))
        w.indent()
        if fields:
            w("let b = u64::from(bits);" if bits < 64 else "let b = bits;")
        w("%s {" % name)
        for f, n in zip(fields, names):
            rt = RUST_BITFIELD[f.kind]
            v = "(b >> %d)" % f.position if f.position else "b"
            if f.kind == "boolean":
                w("    %s: %s & 1 != 0," % (n, v))
            elif f.signed:
                # Sign-extended: the top bit of the field is its sign.
                shift = 64 - f.bits
                if shift:
                    w("    %s: (((%s << %d) as i64) >> %d) as %s," % (n, v, shift, shift, rt))
                else:
                    w("    %s: %s as %s," % (n, v, rt))
            else:
                if f.bits < 64:
                    w("    %s: (%s & 0x%x) as %s," % (n, v, (1 << f.bits) - 1, rt))
                else:
                    w("    %s: %s," % (n, v))
        w("}")
        w.dedent()
        w("}")
        w.dedent()
        w("}")
        w()
        w("impl %s for %s {" % (TST, name))
        w.indent()
        w("type Rust = %s;" % name)
        w()
        w("fn write(v: &%s, enc: &mut %s::Encoder) -> %s::Result<()> {" % (name, TS, TS))
        w("    <%s as %s>::write(&v.to_bits(), enc)" % (holder, TST))
        w("}")
        w()
        w("fn read(dec: &mut %s::Decoder<'_>) -> %s::Result<%s> {" % (TS, TS, name))
        w("    <%s as %s>::read(dec).map(%s::from_bits)" % (holder, TST, name))
        w("}")
        w()
        w("fn max_key_end(offset: usize) -> Option<usize> {")
        w("    <%s as %s>::max_key_end(offset)" % (holder, TST))
        w("}")
        w.dedent()
        w("}")
        w()
        if self.opt.xtypes:
            self.xtypes_impl(w, node, cur, name)

    # -- DDS-XTypes descriptions (-Wbxtypes) ---------------------------------
    #
    # Each struct, union, enum and bitmask gets an impl of
    # rustorb_xtypes::types::DescribeType, and each typedef a function, that
    # return its description (rustorb_xtypes::types::Type), from which
    # rustorb-xtypes builds the TypeObjects. The description is built once
    # and shared, so that a type used in several places is one type.

    @property
    def XT(self):
        return self.opt.xtypes + "::types"

    def xtypes_once(self, w, header, body):
        """``header { <cached body> }``: a function returning the
        description that ``body`` (a list of lines) builds."""
        XT = self.XT
        w(header + " {")
        w.indent()
        w("static TYPE: ::std::sync::OnceLock<%s::Type> = ::std::sync::OnceLock::new();" % XT)
        w("TYPE.get_or_init(|| {")
        w.indent()
        for line in body:
            w(line)
        w.dedent()
        w("})")
        w(".clone()")
        w.dedent()
        w("}")

    def xtypes_scc_ref(self, group, node, cur):
        """``path()[i]``: the description of ``node`` (a member of the
        recursive types ``group``) from the function of ``group``."""
        leader = group[0]
        path = self.ref(leader, cur, name=xtypes_scc_fn(self.item_name(leader)))
        i = [id(n) for n in group].index(id(self.full(node)))
        return "%s()[%d].clone()" % (path, i)

    def xtypes_impl(self, w, node, cur, name):
        """The impl of DescribeType of a struct, union, enum, bitmask or
        bitset."""
        group = recursion.scc(node)
        w("impl %s::DescribeType for %s {" % (self.XT, name))
        w.indent()
        header = "fn describe_type() -> %s::Type" % self.XT
        if group:
            w(header + " {")
            w("    " + self.xtypes_scc_ref(group, node, cur))
            w("}")
        else:
            self.xtypes_once(w, header, self.xtypes_body(node, cur))
        w.dedent()
        w("}")
        w()
        if group and group[0] is self.full(node):
            self.xtypes_scc(w, group, cur)

    def xtypes_typedef(self, w, node, cur, name, t):
        group = recursion.scc(node)
        w("/// The DDS-XTypes description of the typedef `%s`." % name)
        w("#[doc(hidden)]")
        w("#[allow(non_snake_case)]")
        header = "pub fn %s() -> %s::Type" % (xtypes_typedef_fn(name), self.XT)
        if group:
            w(header + " {")
            w("    " + self.xtypes_scc_ref(group, node, cur))
            w("}")
        else:
            self.xtypes_once(w, header, self.xtypes_body(node, cur))
        w()
        if group and group[0] is node:
            self.xtypes_scc(w, group, cur)

    def xtypes_scc(self, w, group, cur):
        """The function that describes the types of ``group``, which depend
        on each other (DDS-XTypes 7.3.4.8): each struct and union is
        declared first (``Type::forward``), the descriptions refer to the
        declarations, and the declarations are then defined."""
        XT = self.XT
        leader = group[0]
        if any(self.extern_of(n) is not None for n in group):
            raise fe.GeneratorError(
                "%s depends on itself through types of another IDL file" % leader.name, leader)
        fn = xtypes_scc_fn(self.item_name(leader))
        names = ", ".join("`%s`" % _qualified(n) for n in group)
        w("/// The DDS-XTypes descriptions of %s, which depend on each other." % names)
        w("#[doc(hidden)]")
        w("#[allow(non_snake_case)]")
        w("pub fn %s() -> &'static [%s::Type; %d] {" % (fn, XT, len(group)))
        w.indent()
        w("static TYPES: ::std::sync::OnceLock<[%s::Type; %d]> = ::std::sync::OnceLock::new();" % (XT, len(group)))
        w("TYPES.get_or_init(|| {")
        w.indent()
        local = {}
        declared = []
        for i, n in enumerate(group):
            if not fe.is_typedef(n):
                w("let f%d = %s::Type::forward(%s);" % (i, XT, _rust_str(_qualified(n))))
                local[id(n)] = "f%d.clone()" % i
                declared.append(i)
        # The typedefs first, each after those it names; then the structs
        # and unions, which refer to the typedefs.
        order = []
        typedefs = [i for i, n in enumerate(group) if fe.is_typedef(n)]
        while typedefs:
            for i in typedefs:
                inner = [d for d in recursion.deps(group[i]) if fe.is_typedef(d)]
                if all(id(d) in local or not any(d is g for g in group) for d in inner):
                    order.append(i)
                    local[id(group[i])] = "t%d.clone()" % i
                    typedefs.remove(i)
                    break
        order.extend(i for i, n in enumerate(group) if not fe.is_typedef(n))
        for i, n in enumerate(group):
            if not fe.is_typedef(n):
                local[id(n)] = "f%d.clone()" % i
        self.xtypes_local = local
        try:
            for i in order:
                body = self.xtypes_body(group[i], cur)
                w("let t%d = %s" % (i, body[0]))
                for line in body[1:-1]:
                    w(line)
                w(body[-1] + ";")
        finally:
            self.xtypes_local = {}
        for i in declared:
            w('f%d.define(t%d.clone()).expect("a new declaration");' % (i, i))
        w("[%s]" % ", ".join("t%d" % i for i in range(len(group))))
        w.dedent()
        w("})")
        w.dedent()
        w("}")
        w()

    def xtypes_body(self, node, cur):
        """The lines of the Rust expression that describes the definition
        ``node``."""
        if fe.is_typedef(node):
            return [
                "%s::Type::from(%s::AliasType {" % (self.XT, self.XT),
                "    name: %s.into()," % _rust_str(_qualified(node)),
                "    related: %s," % self.xtypes_expr(fe.type_of(node.type, node), cur, node),
                "})",
            ]
        if fe.is_struct(node):
            return self.xtypes_struct(node, cur)
        if fe.is_union(node):
            return self.xtypes_union(node, cur)
        if fe.is_enum(node):
            return self.xtypes_enum(node)
        if fe.is_bitmask(node):
            return self.xtypes_bitmask(node)
        if fe.is_bitset(node):
            return self.xtypes_bitset(node)
        raise fe.GeneratorError("no DDS-XTypes description for %s" % node.name, node)

    def xtypes_extensibility(self, kind):
        return "%s::Extensibility::%s" % (self.XT, kind.capitalize())

    def xtypes_expr(self, t, cur, where, external=False):
        """A Rust expression for the description of the type ``t``."""
        XT = self.XT
        k = t.kind
        if k in XTYPES_PRIMITIVE:
            return "%s::Type::Primitive(%s::Primitive::%s)" % (XT, XT, XTYPES_PRIMITIVE[k])
        if k in ("string", "wstring"):
            return "%s::Type::String { wide: %s, bound: %d }" % (
                XT, "true" if k == "wstring" else "false", t.bound or 0)
        if k == "sequence":
            return "%s::Type::Sequence(::std::sync::Arc::new(%s::SequenceType { element: %s::Element::new(%s), bound: %d }))" % (
                XT, XT, XT, self.xtypes_expr(t.content, cur, where), t.bound or 0)
        if k == "array":
            dims = [t.length]
            content = t.content
            while content.kind == "array":
                dims.append(content.length)
                content = content.content
            return "%s::Type::Array(::std::sync::Arc::new(%s::ArrayType { element: %s::Element::new(%s), dimensions: vec![%s] }))" % (
                XT, XT, XT, self.xtypes_expr(content, cur, where), ", ".join(str(d) for d in dims))
        if k in ("bitmask", "bitset"):
            return "<%s as %s::DescribeType>::describe_type()" % (self.ref(t.node, cur), XT)
        if k == "named":
            n = self.full(t.node)
            local = getattr(self, "xtypes_local", {}).get(id(n))
            if local is not None:
                return local
            if fe.is_typedef(n):
                path = self.ref(n, cur)
                head, sep, last = path.rpartition("::")
                return "%s%s%s()" % (head, sep, xtypes_typedef_fn(last))
            return "<%s as %s::DescribeType>::describe_type()" % (self.ref(n, cur), XT)
        raise fe.GeneratorError("no DDS-XTypes description for %r" % t, where)

    def xtypes_struct(self, node, cur):
        XT = self.XT
        TO = self.opt.xtypes + "::type_object"
        members = self.dds_members(node, [None] * len(node.members))
        kind = fe.extensibility(node, self.default_extensibility())
        mode = fe.autoid(node)
        body = [
            "%s::Type::from(%s::StructType {" % (XT, XT),
            "    name: %s.into()," % _rust_str(_qualified(node)),
            "    extensibility: %s," % self.xtypes_extensibility(kind),
            "    nested: %s," % _bool(fe.is_nested(node)),
            "    autoid_hash: %s," % _bool(mode == "hash"),
            "    base: None,",
            "    members: vec![",
        ]
        for m in members:
            ty = self.xtypes_expr(m.type, cur, node)
            hashid = fe.annotation(m.node, "hashid")
            body.append("        %s::StructMember {" % XT)
            body.append("            key: %s," % _bool(m.key))
            body.append("            optional: %s," % _bool(m.optional))
            body.append("            must_understand: %s," % _bool(m.must_understand))
            body.append("            external: %s," % _bool(m.external))
            if hashid is not None:
                body.append(
                    "            annotations: %s::AppliedBuiltinMemberAnnotations { hash_id: Some(%s.into()), ..::std::default::Default::default() },"
                    % (TO, _rust_str(fe._string_arg(hashid) or "")))
            body.append("            ..%s::StructMember::new(%s, %d, %s)" % (XT, _rust_str(m.node.name), m.id, ty))
            body.append("        },")
        body.append("    ],")
        body.append("})")
        return body

    def xtypes_union(self, node, cur):
        XT = self.XT
        disc, cases, default_index = self.union_cases(node)
        kind = fe.extensibility(node, self.default_extensibility())
        ids = fe.member_ids(node, list(node.members))
        rdisc = disc.resolved()

        def label_value(l):
            if rdisc.kind == "named" and fe.is_enum(rdisc.node):
                for v in rdisc.node.values:
                    if v.name == l.name:
                        return v.value
                raise fe.GeneratorError("unknown label %s" % l.name, node)
            if rdisc.kind == "boolean":
                return 1 if l else 0
            if rdisc.kind in ("char", "wchar"):
                return ord(l) if isinstance(l, str) else int(l)
            return int(l)

        body = [
            "%s::Type::from(%s::UnionType {" % (XT, XT),
            "    name: %s.into()," % _rust_str(_qualified(node)),
            "    extensibility: %s," % self.xtypes_extensibility(kind),
            "    nested: %s," % _bool(fe.is_nested(node)),
            "    autoid_hash: %s," % _bool(fe.autoid(node) == "hash"),
            "    discriminator: %s," % self.xtypes_expr(disc, cur, node),
            "    discriminator_key: false,",
            "    discriminator_try_construct: ::std::default::Default::default(),",
            "    members: vec![",
        ]
        for i, ((ls, m, t), mid) in enumerate(zip(cases, ids)):
            labels = ", ".join(str(label_value(l)) for l in ls)
            body.append("        %s::UnionMember {" % XT)
            body.append("            default: %s," % _bool(i == default_index))
            body.append("            ..%s::UnionMember::new(%s, %d, %s, vec![%s])" % (
                XT, _rust_str(m), mid, self.xtypes_expr(t, cur, node), labels))
            body.append("        },")
        body.append("    ],")
        body.append("})")
        return body

    def xtypes_enum(self, node):
        XT = self.XT
        bits = fe.bit_bound(node, 32, 1, 32)
        body = [
            "%s::Type::from(%s::EnumType {" % (XT, XT),
            "    name: %s.into()," % _rust_str(_qualified(node)),
            "    bit_bound: %d," % bits,
            "    extensibility: %s," % self.xtypes_extensibility(fe.extensibility(node, "final")),
            "    literals: vec![",
        ]
        for v, (vname, value) in zip(node.values, self.enum_values(node)):
            body.append("        %s::EnumLiteral { name: %s.into(), value: %d, default: %s }," % (
                XT, _rust_str(vname), value, _bool(fe.annotation(v, "default_literal") is not None)))
        body.append("    ],")
        body.append("})")
        return body

    def xtypes_bitmask(self, node):
        XT = self.XT
        body = [
            "%s::Type::from(%s::BitmaskType {" % (XT, XT),
            "    name: %s.into()," % _rust_str(_qualified(node)),
            "    bit_bound: %d," % node.bit_bound,
            "    extensibility: %s," % self.xtypes_extensibility(fe.extensibility(node, "final")),
            "    flags: vec![",
        ]
        for v in node.values:
            body.append("        %s::Bitflag { name: %s.into(), position: %d }," % (XT, _rust_str(v.name), v.position))
        body.append("    ],")
        body.append("})")
        return body

    def xtypes_bitset(self, node):
        XT = self.XT
        body = [
            "%s::Type::from(%s::BitsetType {" % (XT, XT),
            "    name: %s.into()," % _rust_str(_qualified(node)),
            "    fields: vec![",
        ]
        for f in fe.bitset_fields(node):
            body.append(
                "        %s::Bitfield { name: %s.into(), position: %d, bitcount: %d, holder: %s::Primitive::%s },"
                % (XT, _rust_str(f.name), f.position, f.bits, XT, XTYPES_PRIMITIVE[f.kind]))
        body.append("    ],")
        body.append("})")
        return body


def key_deps(n):
    """The definitions whose ``max_key_end`` the ``max_key_end`` of ``n``
    calls: those of the key members of a struct (all members without
    keys), of the discriminator and members of a union, of the type of a
    typedef."""
    if fe.is_struct(n):
        ms = list(n.members)
        keys = [m for m in ms if fe.is_key(m)]
        return recursion.named_types(fe.type_of(m.type, m) for m in (keys or ms))
    return recursion.deps(n)


def xtypes_scc_fn(name):
    """The function that describes the recursive types of which ``name``
    comes first (-Wbxtypes)."""
    return "__xtypes_scc_" + name


# The Rust type of a bitfield, by the kind of its IDL type.
RUST_BITFIELD = {
    "boolean": "bool",
    "octet": "u8",
    "int8": "i8",
    "short": "i16",
    "ushort": "u16",
    "long": "i32",
    "ulong": "u32",
    "longlong": "i64",
    "ulonglong": "u64",
}


XTYPES_PRIMITIVE = {
    "boolean": "Boolean",
    "octet": "Byte",
    "int8": "Int8",
    "uint8": "Uint8",
    "short": "Int16",
    "ushort": "Uint16",
    "long": "Int32",
    "ulong": "Uint32",
    "longlong": "Int64",
    "ulonglong": "Uint64",
    "float": "Float32",
    "double": "Float64",
    "longdouble": "Float128",
    "char": "Char8",
    "wchar": "Char16",
}


def xtypes_typedef_fn(name):
    """The function that describes the typedef ``name`` (-Wbxtypes)."""
    return "__xtypes_" + name


def _qualified(node):
    return "::".join(fe.scope_path(node))


def _bool(b):
    return "true" if b else "false"


def _rust_str(s):
    return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')


def _snake_op(trait):
    return {"BitOr": "bitor", "BitAnd": "bitand", "BitXor": "bitxor"}[trait]
