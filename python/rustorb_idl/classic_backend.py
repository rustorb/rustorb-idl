"""The classic C++ backend (``-bcxx``): stubs and skeletons for the OMG
IDL to C++ mapping 1.3 (``_var`` / ``_ptr`` types, ``CORBA::String_var``,
``PortableServer::ServantBase``), on rustorb's classic runtime
(``<rustorb/classic/CORBA.h>``, rustorb's docs/openrtm-cpp.md).

For ``Foo.idl`` it writes ``FooRC.h`` (the types, the object reference
classes, the skeleton classes ``POA_M::I``) and ``FooRC.cc`` (TypeCodes,
marshalling, stubs and dispatch).

Mapped: modules, constants, enums, typedefs, structs, unions, exceptions,
sequences, arrays (as members and typedefs), any, TypeCode, Object and
interfaces (operations, attributes, multiple inheritance, local
interfaces). Not yet: valuetypes, abstract interfaces, fixed, arrays as
operation arguments, AMI.
"""

import os
import re

from . import cxx_backend as cx
from . import frontend as fe
from .cxx_backend import Writer, cxx_name, file_base

#: Must match rustorb::classic::generated_code_version in
#: <rustorb/classic/detail/cdr.h>.
GENERATED_CODE_VERSION = 1

HEADER = cx.HEADER

BASIC = {
    "boolean": "::CORBA::Boolean",
    "octet": "::CORBA::Octet",
    "char": "::CORBA::Char",
    "wchar": "::CORBA::WChar",
    "short": "::CORBA::Short",
    "ushort": "::CORBA::UShort",
    "long": "::CORBA::Long",
    "ulong": "::CORBA::ULong",
    "longlong": "::CORBA::LongLong",
    "ulonglong": "::CORBA::ULongLong",
    "float": "::CORBA::Float",
    "double": "::CORBA::Double",
    "longdouble": "::CORBA::LongDouble",
}

BASIC_TC = {
    "boolean": "_tc_boolean",
    "octet": "_tc_octet",
    "char": "_tc_char",
    "wchar": "_tc_wchar",
    "short": "_tc_short",
    "ushort": "_tc_ushort",
    "long": "_tc_long",
    "ulong": "_tc_ulong",
    "longlong": "_tc_longlong",
    "ulonglong": "_tc_ulonglong",
    "float": "_tc_float",
    "double": "_tc_double",
    "longdouble": "_tc_longdouble",
    "any": "_tc_any",
    "TypeCode": "_tc_TypeCode",
    "Object": "_tc_Object",
}

CDR = "::rustorb::classic::cdr::"
RC = "::rustorb::classic::"


class Options(object):
    def __init__(self, header_suffix="RC.h", source_suffix="RC.cc"):
        self.header_suffix = header_suffix
        self.source_suffix = source_suffix


class ClassicBackend(object):
    LANGUAGE = "classic C++"

    def __init__(self, spec, options=None):
        self.spec = spec
        self.opt = options or Options()
        self.idl_name = os.path.basename(spec.path)
        self.base = file_base(spec.path)
        # Helpers that do not depend on the C++ types (literals, union
        # labels) are those of the IDL to C++11 backend.
        self.cx = cx.CxxBackend(spec)
        self.codecs = []  # (kind, node): struct, exception, union, sequence
        self.anys = []  # (kind, node) with Any operators
        self.typecodes = []  # definitions with a _tc_<name>
        self.interfaces = []  # full, non-local interfaces
        self.ns = ()

    # -- names -----------------------------------------------------------

    def scoped(self, node):
        return "::" + "::".join(cxx_name(n) for n in fe.scope_path(node))

    def poa_scoped(self, node):
        mods = fe.enclosing_modules(node)
        if mods:
            return "::POA_%s::%s" % (
                mods[0],
                "::".join([cxx_name(m) for m in mods[1:]] + [cxx_name(node.name)]),
            )
        return "::POA_" + node.name

    def tc_name(self, node):
        path = [cxx_name(n) for n in fe.scope_path(node)]
        return "::" + "::".join(path[:-1] + ["_tc_" + node.name])

    def make_name(self, node):
        return "_rorb_make_tc_" + "_".join(fe.scope_path(node))

    # -- types -----------------------------------------------------------

    def check_type(self, t, where):
        k = t.kind
        if k in ("fixed", "int8", "Principal", "bitmask", "bitset"):
            raise fe.GeneratorError("%s is not supported by the classic C++ backend yet" % k, where)
        if k == "named":
            n = t.node
            if fe.is_native(n):
                raise fe.GeneratorError("native %s cannot be used in C++" % n.name, where)
            if fe.is_valuetype(n):
                raise fe.GeneratorError("valuetypes are not supported by the classic C++ backend yet", where)
            if fe.is_interface(n) and n.is_abstract:
                raise fe.GeneratorError(
                    "abstract interfaces are not supported by the classic C++ backend yet", where
                )

    def category(self, t, where=None):
        """How a type is passed: basic, enum, string, wstring, objref,
        typecode, fixed (fixed-length struct / union), var (variable
        length struct / union / sequence / any) or array."""
        r = t.resolved()
        self.check_type(r, where)
        k = r.kind
        if k in BASIC:
            return "basic"
        if k in ("string", "wstring"):
            return k
        if k == "Object":
            return "objref"
        if k == "TypeCode":
            return "typecode"
        if k == "any":
            return "var"
        if k == "sequence":
            return "var"
        if k == "array":
            return "array"
        n = r.node
        if fe.is_enum(n):
            return "enum"
        if fe.is_interface(n):
            return "objref"
        return "var" if self.is_variable(r) else "fixed"

    def is_variable(self, t, seen=None):
        r = t.resolved()
        k = r.kind
        if k in BASIC:
            return False
        if k in ("string", "wstring", "any", "TypeCode", "Object", "sequence"):
            return True
        if k == "array":
            return self.is_variable(r.content, seen)
        n = self.cx.full(r.node)
        if fe.is_enum(n):
            return False
        if fe.is_interface(n):
            return True
        seen = seen or []
        if any(n is s for s in seen):
            return True
        seen = seen + [n]
        if fe.is_struct(n) or fe.is_exception(n):
            return any(self.is_variable(mt, seen) for _, mt in self.cx.members(n))
        if fe.is_union(n):
            return any(self.is_variable(mt, seen) for _, _, mt in self.cx.union_cases(n)[1])
        return True

    def tname(self, t, where=None):
        """The C++ type of a value of ``t`` (for categories basic, enum,
        fixed, var, array)."""
        self.check_type(t, where)
        k = t.kind
        if k in BASIC:
            return BASIC[k]
        if k == "any":
            return "::CORBA::Any"
        if k == "sequence":
            inner = self.mtype(t.content, where)
            if t.bound:
                return "::CORBA::BoundedSequence<%s, %d>" % (inner, t.bound)
            return "::CORBA::Sequence<%s>" % inner
        if k == "named":
            r = t.resolved()
            if r.kind in BASIC:
                return BASIC[r.kind] if t.node is None else self.scoped(t.node)
            return self.scoped(t.node)
        raise fe.GeneratorError("no classic C++ type for %r" % t, where)

    def objname(self, t):
        r = t.resolved()
        if r.kind == "Object":
            return "::CORBA::Object"
        return self.scoped(r.node)

    def mtype(self, t, where=None):
        """The C++ type of a struct member or sequence element."""
        c = self.category(t, where)
        if c == "string":
            return "::CORBA::String_var"
        if c == "wstring":
            return "::CORBA::WString_var"
        if c == "objref":
            return self.objname(t) + "_var"
        if c == "typecode":
            return "::CORBA::TypeCode_var"
        if c == "array" and t.kind == "array":
            raise fe.GeneratorError("an anonymous array is only supported as a member", where)
        return self.tname(t, where)

    def member_decl(self, t, name, where):
        """``type name`` or ``type name[N][M]`` for an anonymous array."""
        dims = ""
        while t.kind == "array":
            dims += "[%d]" % t.length
            t = t.content
        return "%s %s%s" % (self.mtype(t, where), name, dims)

    # parameters (C++ mapping 1.3, table 1-3)

    def param(self, t, direction, where):
        c = self.category(t, where)
        if c in ("basic", "enum"):
            n = self.tname(t, where)
            return {"in": n, "inout": n + "&", "out": n + "&"}[direction]
        if c == "string":
            return {"in": "const char*", "inout": "char*&", "out": "::CORBA::String_out"}[direction]
        if c == "wstring":
            return {
                "in": "const ::CORBA::WChar*",
                "inout": "::CORBA::WChar*&",
                "out": "::CORBA::WString_out",
            }[direction]
        if c == "objref":
            n = self.objname(t)
            return {"in": n + "_ptr", "inout": n + "_ptr&", "out": n + "_out"}[direction]
        if c == "typecode":
            return {
                "in": "::CORBA::TypeCode_ptr",
                "inout": "::CORBA::TypeCode_ptr&",
                "out": "::CORBA::TypeCode_out",
            }[direction]
        if c == "array":
            n = self.array_name(t, where)
            return {"in": "const " + n, "inout": n, "out": n}[direction]
        if t.kind == "sequence":
            raise fe.GeneratorError("an anonymous sequence cannot be an argument", where)
        n = self.tname(t, where)
        if c == "fixed":
            return {"in": "const %s&" % n, "inout": n + "&", "out": n + "&"}[direction]
        out = "::CORBA::Any_out" if t.resolved().kind == "any" else n + "_out"
        return {"in": "const %s&" % n, "inout": n + "&", "out": out}[direction]

    def ret(self, t, where):
        if t.kind == "void":
            return "void"
        c = self.category(t, where)
        if c in ("basic", "enum", "fixed"):
            return self.tname(t, where)
        if c == "string":
            return "char*"
        if c == "wstring":
            return "::CORBA::WChar*"
        if c == "objref":
            return self.objname(t) + "_ptr"
        if c == "typecode":
            return "::CORBA::TypeCode_ptr"
        if c == "array":
            return self.array_name(t, where) + "_slice*"
        return self.tname(t, where) + "*"

    def array_name(self, t, where):
        """The typedef of an array argument (of fixed length elements)."""
        if t.kind != "named":
            raise fe.GeneratorError("an anonymous array cannot be an argument", where)
        if self.is_variable(t):
            raise fe.GeneratorError(
                "arrays of variable length as arguments are not supported by the classic C++ backend yet", where
            )
        return self.scoped(t.node)

    def write_expr(self, t, value, where):
        """A statement writing ``value`` (a parameter or holder as passed)
        to ``_o``."""
        c = self.category(t, where)
        if c == "string":
            return CDR + "write_string(_o, %s);" % value
        if c == "wstring":
            return CDR + "write_wstring(_o, %s);" % value
        if c == "objref":
            return CDR + "write_object(_o, %s);" % value
        if c == "typecode":
            return CDR + "write_typecode(_o, %s);" % value
        if c == "array":
            return CDR + "write(_o, %sas_array<%s>(%s));" % (RC, self.array_name(t, where), value)
        return CDR + "write(_o, %s);" % value

    def holder(self, t, where):
        """The type that holds a value of ``t`` while it is read."""
        c = self.category(t, where)
        if c in ("string", "wstring", "objref", "typecode"):
            return self.mtype(t, where)
        return self.tname(t, where)

    # -- TypeCodes -------------------------------------------------------

    def tc_expr(self, t, where):
        k = t.kind
        if k in BASIC_TC:
            return "::CORBA::" + BASIC_TC[k]
        if k in ("string", "wstring"):
            if not t.bound:
                return "::CORBA::_tc_" + k
            return RC + "tc_var(%stc_string(%s, %d)).in()" % (RC, "true" if k == "wstring" else "false", t.bound)
        if k == "sequence":
            return RC + "tc_var(%stc_sequence(%s, %d)).in()" % (RC, self.tc_expr(t.content, where), t.bound)
        if k == "array":
            return RC + "tc_var(%stc_array(%s, %d)).in()" % (RC, self.tc_expr(t.content, where), t.length)
        if k == "named":
            self.check_type(t, where)
            return self.tc_name(self.cx.full(t.node))
        self.check_type(t, where)
        raise fe.GeneratorError("no TypeCode for %r" % t, where)

    def tc_build(self, node):
        rid = '"%s"' % fe.repository_id(node)
        name = '"%s"' % node.name
        if fe.is_typedef(node):
            return RC + "tc_alias(%s, %s, %s)" % (rid, name, self.tc_expr(fe.type_of(node.type, node), node))
        if fe.is_enum(node):
            return RC + "tc_enum(%s, %s, {%s})" % (rid, name, ", ".join('"%s"' % v.name for v in node.values))
        if fe.is_interface(node):
            return RC + "tc_interface(%s, %s)" % (rid, name)
        if fe.is_struct(node) or fe.is_exception(node):
            members = ", ".join('{"%s", %s}' % (m, self.tc_expr(t, node)) for m, t in self.cx.members(node))
            return RC + "tc_struct(%s, %s, %s, {%s})" % (
                "true" if fe.is_exception(node) else "false",
                rid,
                name,
                members,
            )
        if fe.is_union(node):
            disc, cases, default_index = self.cx.union_cases(node)
            rdisc = disc.resolved()
            entries = []
            default_entry = -1
            for i, (labels, m, t) in enumerate(cases):
                expr = self.tc_expr(t, node)
                for label in labels:
                    entries.append("{%s, \"%s\", %s}" % (self.cx.label_bits(label, rdisc), m, expr))
                if i == default_index:
                    default_entry = len(entries)
                    entries.append('{0, "%s", %s}' % (m, expr))
            return RC + "tc_union(%s, %s, %s, %d, {%s})" % (
                rid,
                name,
                self.tc_expr(disc, node),
                default_entry,
                ", ".join(entries),
            )
        raise fe.GeneratorError("no TypeCode for %s" % node.name, node)

    def typecode_declaration(self, w, node, in_class):
        if in_class:
            w("static const ::CORBA::TypeCodeConst _tc_%s;" % node.name)
        else:
            w("extern const ::CORBA::TypeCodeConst _tc_%s;" % node.name)
        w()
        self.typecodes.append(node)

    # -- the header ------------------------------------------------------

    def open_ns(self, w, mods):
        mods = tuple(cxx_name(m) for m in mods)
        common = 0
        while common < min(len(mods), len(self.ns)) and mods[common] == self.ns[common]:
            common += 1
        for m in reversed(self.ns[common:]):
            w.dedent()
            w("}  // namespace %s" % m)
            w()
        for m in mods[common:]:
            w("namespace %s {" % m)
            w.indent()
            w()
        self.ns = mods

    def generate_header(self):
        w = Writer()
        guard = "RUSTORB_CLASSIC_IDL_%s_RC_H" % re.sub(r"[^0-9A-Za-z]", "_", self.base).upper()
        w(HEADER % self.idl_name)
        w("#ifndef %s" % guard)
        w("#define %s" % guard)
        w()
        w("#include <rustorb/classic/CORBA.h>")
        w()
        included = [f for f in self.spec.included_files() if f != fe.MESSAGING_IDL]
        for f in included:
            w('#include "%s%s"' % (file_base(f), self.opt.header_suffix))
        if included:
            w()
        w("static_assert(::rustorb::classic::generated_code_version == %d," % GENERATED_CODE_VERSION)
        w('              "%s was generated for another version of rustorb");' % self.idl_name)
        w()
        for it in fe.definitions(self.spec):
            n = it.node
            if fe.is_module(n) or fe.is_operation(n) or fe.is_attribute(n):
                continue
            self.open_ns(w, fe.enclosing_modules(n))
            self.definition(w, n, in_class=False)
        self.open_ns(w, ())
        self.codec_declarations(w)
        self.any_operators(w)
        self.skeletons(w)
        w("#endif")
        return w.text()

    def definition(self, w, node, in_class):
        if fe.is_const(node):
            self.const(w, node, in_class)
        elif fe.is_enum(node):
            self.enum(w, node)
            self.typecode_declaration(w, node, in_class)
        elif fe.is_typedef(node):
            self.typedef(w, node)
            self.typecode_declaration(w, node, in_class)
        elif fe.is_exception(node):
            self.exception(w, node)
            self.typecode_declaration(w, node, in_class)
        elif fe.is_struct(node):
            if fe.is_forward(node):
                w("struct %s;" % cxx_name(node.name))
                w()
            else:
                self.struct(w, node)
                self.typecode_declaration(w, node, in_class)
        elif fe.is_union(node):
            if fe.is_forward(node):
                w("class %s;" % cxx_name(node.name))
                w()
            else:
                self.union(w, node)
                self.typecode_declaration(w, node, in_class)
        elif fe.is_interface(node):
            if node.is_abstract:
                raise fe.GeneratorError("abstract interfaces are not supported by the classic C++ backend yet", node)
            self.interface_typedefs(w, node)
            if not fe.is_forward(node):
                self.interface(w, node)
                self.typecode_declaration(w, node, in_class)
        elif fe.is_native(node):
            w("// native %s is not mapped" % node.name)
            w()
        elif fe.is_valuetype(node):
            raise fe.GeneratorError("valuetypes are not supported by the classic C++ backend yet", node)
        else:
            raise fe.GeneratorError("%s definitions are not supported by the classic C++ backend" % fe.kind_name(node), node)

    def nested(self, w, scope):
        for d in fe.members_of(scope):
            if fe.is_operation(d) or fe.is_attribute(d):
                continue
            if (
                fe.is_struct(d)
                or fe.is_union(d)
                or fe.is_exception(d)
                or fe.is_enum(d)
                or fe.is_typedef(d)
                or fe.is_const(d)
                or fe.is_native(d)
            ):
                self.definition(w, d, in_class=True)

    def const(self, w, node, in_class):
        t = fe.type_of(node.type, node)
        r = t.resolved()
        value = self.cx.literal(node.value, t)
        name = cxx_name(node.name)
        if r.kind == "string":
            decl = "const char* const %s = %s;" % (name, value)
        elif r.kind == "wstring":
            decl = "const ::CORBA::WChar* const %s = %s;" % (name, value)
        else:
            decl = "const %s %s = %s;" % (self.tname(t, node), name, value)
        if in_class:
            # "static constexpr T X = v;" / "static constexpr const char* const X = ...;"
            w("static constexpr " + (decl if r.kind in ("string", "wstring") else decl[len("const ") :]))
        else:
            w(decl)
        w()

    def enum(self, w, node):
        name = cxx_name(node.name)
        w("enum %s {" % name)
        values = [cxx_name(v.name) for v in node.values]
        for i, v in enumerate(values):
            w("  %s%s" % (v, "," if i + 1 < len(values) else ""))
        w("};")
        w("typedef %s& %s_out;" % (name, name))
        w()
        self.anys.append(("enum", node))

    def typedef(self, w, node):
        name = cxx_name(node.name)
        t = fe.type_of(node.type, node)
        self.check_type(t, node)
        k = t.kind
        if k in BASIC:
            w("typedef %s %s;" % (BASIC[k], name))
            w("typedef %s_out %s_out;" % (BASIC[k], name))
        elif k in ("string", "wstring"):
            s = "String" if k == "string" else "WString"
            w("typedef %s %s;" % ("char*" if k == "string" else "::CORBA::WChar*", name))
            w("typedef ::CORBA::%s_var %s_var;" % (s, name))
            w("typedef ::CORBA::%s_out %s_out;" % (s, name))
        elif k in ("any", "Object", "TypeCode"):
            base = "::CORBA::" + k
            w("typedef %s %s;" % (base, name))
            if k != "any":
                w("typedef %s_ptr %s_ptr;" % (base, name))
            w("typedef %s_var %s_var;" % (base, name))
            w("typedef %s_out %s_out;" % (base, name))
        elif k == "sequence":
            inner = self.mtype(t.content, node)
            if t.bound:
                base = "::CORBA::BoundedSequence<%s, %d>" % (inner, t.bound)
                short = "BoundedSequence"
            else:
                base = "::CORBA::Sequence<%s>" % inner
                short = "Sequence"
            w("class %s : public %s {" % (name, base))
            w(" public:")
            w("  using %s::%s;" % (base, short))
            w("  %s() = default;" % name)
            w("};")
            w("typedef ::CORBA::SeqVar<%s> %s_var;" % (name, name))
            w("typedef ::CORBA::SeqOut<%s> %s_out;" % (name, name))
            self.codecs.append(("sequence", node))
            self.anys.append(("var", node))
        elif k == "array":
            dims = []
            inner = t
            while inner.kind == "array":
                dims.append(inner.length)
                inner = inner.content
            elem = self.mtype(inner, node)
            w("typedef %s %s%s;" % (elem, name, "".join("[%d]" % d for d in dims)))
            w("typedef %s %s_slice%s;" % (elem, name, "".join("[%d]" % d for d in dims[1:])))
            w("inline %s_slice* %s_alloc() { return new %s_slice[%d]; }" % (name, name, name, dims[0]))
            w("inline void %s_free(%s_slice* s) { delete[] s; }" % (name, name))
            w("inline void %s_copy(%s_slice* to, const %s_slice* from) {" % (name, name, name))
            w("  for (::CORBA::ULong i = 0; i < %d; ++i) ::rustorb::classic::copy_element(to[i], from[i]);" % dims[0])
            w("}")
            w("inline %s_slice* %s_dup(const %s_slice* from) {" % (name, name, name))
            w("  %s_slice* to = %s_alloc();" % (name, name))
            w("  %s_copy(to, from);" % name)
            w("  return to;")
            w("}")
        elif k == "named":
            target = t.node
            ref = self.scoped(target)
            w("typedef %s %s;" % (ref, name))
            c = self.category(t, node)
            if c == "objref":
                w("typedef %s_ptr %s_ptr;" % (ref, name))
                w("typedef %s_var %s_var;" % (ref, name))
                w("typedef %s_out %s_out;" % (ref, name))
            elif c == "basic" or c == "enum":
                w("typedef %s_out %s_out;" % (ref, name))
            elif c in ("string", "wstring", "fixed", "var"):
                w("typedef %s_var %s_var;" % (ref, name))
                w("typedef %s_out %s_out;" % (ref, name))
            elif c == "array":
                w("typedef %s_slice %s_slice;" % (ref, name))
        else:
            raise fe.GeneratorError("typedef of %r is not supported" % t, node)
        w()

    def var_typedefs(self, w, name, variable):
        if variable:
            w("typedef ::CORBA::VarVar<%s> %s_var;" % (name, name))
            w("typedef ::CORBA::VarOut<%s> %s_out;" % (name, name))
        else:
            w("typedef ::CORBA::FixVar<%s> %s_var;" % (name, name))
            w("typedef %s& %s_out;" % (name, name))

    def struct(self, w, node):
        name = cxx_name(node.name)
        w("struct %s {" % name)
        w.indent()
        self.nested(w, node)
        for m in node.members:
            t = fe.type_of(m.type, m)
            w("%s;" % self.member_decl(t, cxx_name(m.name), m))
        w.dedent()
        w("};")
        self.var_typedefs(w, name, self.is_variable(fe.Type("named", node=node)))
        w()
        self.codecs.append(("struct", node))
        self.anys.append(("var", node))

    def exception(self, w, node):
        name = cxx_name(node.name)
        members = [(m, fe.type_of(m.type, m)) for m in node.members]
        w("class %s : public ::CORBA::UserException {" % name)
        w(" public:")
        w.indent()
        self.nested(w, node)
        w('static constexpr const char* _PD_repoId = "%s";' % fe.repository_id(node))
        w()
        for m, t in members:
            w("%s;" % self.member_decl(t, cxx_name(m.name), m))
        if members:
            w()
        w("%s() {}" % name)
        if members and all(t.kind != "array" and self.category(t, m) != "array" for m, t in members):
            params = ", ".join("%s _%s" % (self.param(t, "in", m), m.name) for m, t in members)
            w("%s(%s) {" % (name, params))
            for m, t in members:
                c = self.category(t, m)
                if c == "objref":
                    w("  %s = %s::_duplicate(_%s);" % (cxx_name(m.name), self.objname(t), m.name))
                elif c == "typecode":
                    w("  %s = ::CORBA::TypeCode::_duplicate(_%s);" % (cxx_name(m.name), m.name))
                else:
                    w("  %s = _%s;" % (cxx_name(m.name), m.name))
            w("}")
        w("void _raise() const override { throw *this; }")
        w('const char* _name() const override { return "%s"; }' % node.name)
        w("const char* _rep_id() const override { return _PD_repoId; }")
        w("static %s* _downcast(::CORBA::Exception* e) { return dynamic_cast<%s*>(e); }" % (name, name))
        w(
            "static const %s* _downcast(const ::CORBA::Exception* e) { return dynamic_cast<const %s*>(e); }"
            % (name, name)
        )
        w.dedent()
        w("};")
        w()
        self.codecs.append(("exception", node))
        self.anys.append(("var", node))

    # unions

    def union(self, w, node):
        name = cxx_name(node.name)
        disc, cases, default_index = self.cx.union_cases(node)
        rdisc = disc.resolved()
        dt = self.tname(disc, node)
        labels = [l for ls, _, _ in cases for l in ls]
        implicit = self.cx.default_discriminator(rdisc, labels)
        none = cx._NONE

        def lit(v):
            return self.cx.literal(v, disc)

        if default_index >= 0:
            if implicit is none:
                raise fe.GeneratorError("the labels of union %s leave no default" % name, node)
            init_d = lit(implicit)
        elif implicit is not none:
            init_d = lit(implicit)
        else:
            init_d = lit(cases[0][0][0])
        bad = "throw ::CORBA::BAD_PARAM(0, ::CORBA::COMPLETED_NO);"
        w("class %s {" % name)
        w(" public:")
        w.indent()
        self.nested(w, node)
        w("%s() : _rorb_d(%s) {}" % (name, init_d))
        w()
        w("%s _d() const { return _rorb_d; }" % dt)
        w("void _d(%s d) {" % dt)
        w("  if (_rorb_member(d) != _rorb_member(_rorb_d)) %s" % bad)
        w("  _rorb_d = d;")
        w("}")
        if default_index < 0 and implicit is not none:
            w("void _default() { _rorb_reset(%s); }" % lit(implicit))
        w()
        for i, (ls, m, t) in enumerate(cases):
            first = lit(ls[0]) if ls else lit(implicit)
            n = cxx_name(m)
            s = "_rorb_m_" + m
            c = self.category(t, node)
            set_ = "_rorb_reset(%s); " % first
            if c in ("basic", "enum"):
                tn = self.tname(t, node)
                w("void %s(%s v) { %s%s = v; }" % (n, tn, set_, s))
                w("%s %s() const { _rorb_check(%d); return %s; }" % (tn, n, i, s))
            elif c in ("string", "wstring"):
                ch = "char" if c == "string" else "::CORBA::WChar"
                var = "::CORBA::String_var" if c == "string" else "::CORBA::WString_var"
                w("void %s(%s* v) { %s%s = v; }" % (n, ch, set_, s))
                w("void %s(const %s* v) { %s%s = v; }" % (n, ch, set_, s))
                w("void %s(const %s& v) { %s%s = v; }" % (n, var, set_, s))
                w("const %s* %s() const { _rorb_check(%d); return %s.in(); }" % (ch, n, i, s))
            elif c in ("objref", "typecode"):
                on = self.objname(t) if c == "objref" else "::CORBA::TypeCode"
                w("void %s(%s_ptr v) { %s%s = %s::_duplicate(v); }" % (n, on, set_, s, on))
                w("%s_ptr %s() const { _rorb_check(%d); return %s.in(); }" % (on, n, i, s))
            elif c == "array":
                raise fe.GeneratorError("arrays in unions are not supported by the classic C++ backend yet", node)
            else:
                tn = self.tname(t, node)
                w("void %s(const %s& v) { %s%s = v; }" % (n, tn, set_, s))
                w("const %s& %s() const { _rorb_check(%d); return %s; }" % (tn, n, i, s))
                w("%s& %s() { _rorb_check(%d); return %s; }" % (tn, n, i, s))
            w()
        w("// rustorb: the member a discriminator value selects (-1 for none).")
        w("static int _rorb_member(%s d) {" % dt)
        w.indent()
        if rdisc.kind == "boolean":
            for i, (ls, _, _) in enumerate(cases):
                for l in ls:
                    w("if (d == %s) return %d;" % (lit(l), i))
            w("(void)d;")
            w("return %d;" % default_index)
        else:
            w("switch (d) {")
            for i, (ls, _, _) in enumerate(cases):
                for l in ls:
                    w("  case %s:" % lit(l))
                if ls:
                    w("    return %d;" % i)
            w("  default:")
            w("    return %d;" % default_index)
            w("}")
        w.dedent()
        w("}")
        w("void _rorb_reset(%s d) {" % dt)
        for _, m, t in cases:
            w("  _rorb_m_%s = %s();" % (m, self.mtype(t, node)))
        w("  _rorb_d = d;")
        w("}")
        w("void _rorb_check(int i) const {")
        w("  if (_rorb_member(_rorb_d) != i) %s" % bad)
        w("}")
        w()
        w("%s _rorb_d;" % dt)
        for _, m, t in cases:
            w("%s _rorb_m_%s{};" % (self.mtype(t, node), m))
        w.dedent()
        w("};")
        self.var_typedefs(w, name, self.is_variable(fe.Type("named", node=node)))
        w()
        self.codecs.append(("union", node))
        self.anys.append(("var", node))

    # interfaces

    def bases(self, node):
        out = fe._interface_bases(node)
        for b in out:
            if b.is_abstract:
                raise fe.GeneratorError("abstract interfaces are not supported by the classic C++ backend yet", node)
        return out

    def ancestors(self, node):
        found = []

        def walk(n):
            for b in self.bases(n):
                if not any(b is f for f in found):
                    found.append(b)
                    walk(b)

        walk(node)
        return found

    def own_members(self, node):
        members = list(node.methods) + list(node.attributes)
        members.sort(key=lambda n: n.line_number or 0)
        return members

    def operations(self, node):
        """``(wire name, C++ name, ret Type or None, [(dir, name, Type)],
        oneway, [exception nodes], where)`` of the operations and attribute
        accessors ``node`` declares itself."""
        out = []
        for m in self.own_members(node):
            if fe.is_operation(m):
                fe.reject_context(m, self.LANGUAGE)
                ret = fe.type_of(m.returns, m)
                params = [(a.direction, a.name, fe.type_of(a.type, a)) for a in m.arguments]
                excs = cx._resolve_exceptions(m, fe.raised_exceptions(m))
                out.append((m.name, cxx_name(m.name), ret, params, bool(m.oneway), excs, m))
            elif fe.is_attribute(m):
                t = fe.type_of(m.type, m)
                get_excs = cx._resolve_exceptions(m, getattr(m, "get_exceptions", None) or [])
                set_excs = cx._resolve_exceptions(m, getattr(m, "set_exceptions", None) or [])
                out.append(("_get_" + m.name, cxx_name(m.name), t, [], False, get_excs, m))
                if not m.readonly:
                    out.append(("_set_" + m.name, cxx_name(m.name), fe.Type("void"), [("in", m.name, t)], False, set_excs, m))
        return out

    def signature(self, op, qualifier=""):
        _, name, ret, params, _, _, where = op
        ps = ", ".join("%s %s" % (self.param(t, d, where), cxx_name(n)) for d, n, t in params)
        return "%s %s%s(%s)" % (self.ret(ret, where), qualifier, name, ps)

    def interface_typedefs(self, w, node):
        name = cxx_name(node.name)
        w("class %s;" % name)
        w("typedef %s* %s_ptr;" % (name, name))
        w("typedef %s_ptr %sRef;" % (name, name))
        w("typedef ::CORBA::ObjVar<%s> %s_var;" % (name, name))
        w("typedef ::CORBA::ObjOut<%s> %s_out;" % (name, name))
        w()

    def interface(self, w, node):
        name = cxx_name(node.name)
        local = bool(node.is_local)
        bases = self.bases(node)
        if bases:
            inherit = ", ".join("public virtual %s" % self.scoped(b) for b in bases)
        else:
            inherit = "public virtual ::CORBA::Object"
        w("class %s : %s {" % (name, inherit))
        w(" public:")
        w.indent()
        w("typedef %s_ptr _ptr_type;" % name)
        w("typedef %s_var _var_type;" % name)
        w('static constexpr const char* _PD_repoId = "%s";' % fe.repository_id(node))
        w()
        w("static %s_ptr _duplicate(%s_ptr p) {" % (name, name))
        w("  if (p) p->_rorb_ref();")
        w("  return p;")
        w("}")
        if local:
            w("static %s_ptr _narrow(::CORBA::Object_ptr o) {" % name)
            w("  return _duplicate(dynamic_cast<%s_ptr>(o));" % name)
            w("}")
            w("static %s_ptr _unchecked_narrow(::CORBA::Object_ptr o) { return _narrow(o); }" % name)
        else:
            w("static %s_ptr _narrow(::CORBA::Object_ptr o) { return %snarrow<%s>(o); }" % (name, RC, name))
            w(
                "static %s_ptr _unchecked_narrow(::CORBA::Object_ptr o) { return %snarrow<%s>(o, false); }"
                % (name, RC, name)
            )
        w("static %s_ptr _nil() { return nullptr; }" % name)
        if not local:
            w("// rustorb: a reference to the object of the core handle h (taken).")
            w("static %s_ptr _rorb_from_handle(rorb_object* h);" % name)
            w("explicit %s(rorb_object* h);" % name)
        w()
        self.nested(w, node)
        for op in self.operations(node):
            w("virtual %s%s;" % (self.signature(op), " = 0" if local else ""))
        w.dedent()
        w()
        w(" protected:")
        w("  %s() {}" % name)
        w("};")
        w()
        if local:
            return
        self.interfaces.append(node)
        self.anys.append(("objref", node))

    # -- codecs, Any operators, skeletons ---------------------------------

    def codec_declarations(self, w):
        if not self.codecs:
            return
        w("namespace rustorb {")
        w("namespace classic {")
        w("namespace cdr {")
        w()
        for kind, node in self.codecs:
            t = self.scoped(node)
            if kind == "sequence":
                base = self.tname(fe.type_of(node.type, node), node)
                w("template <> struct codec<%s> : codec<%s> {};" % (t, base))
                continue
            w("template <> struct codec<%s> {" % t)
            w("  static void write(rorb_out* out, const %s& v);" % t)
            w("  static void read(rorb_in* in, %s& v);" % t)
            w("};")
        w()
        w("}  // namespace cdr")
        w("}  // namespace classic")
        w("}  // namespace rustorb")
        w()

    def any_operators(self, w):
        if not self.anys:
            return
        for kind, node in self.anys:
            self.open_ns(w, fe.enclosing_modules(node))
            t = self.scoped(node)
            tc = self.tc_name(node)
            if kind == "enum":
                w("inline void operator<<=(::CORBA::Any& _a, %s _v) { _a._rorb_insert(%s, _v); }" % (t, tc))
                w(
                    "inline ::CORBA::Boolean operator>>=(const ::CORBA::Any& _a, %s& _v) { return _a._rorb_extract(%s, _v); }"
                    % (t, tc)
                )
            elif kind == "objref":
                w("inline void operator<<=(::CORBA::Any& _a, %s_ptr _v) {" % t)
                w("  _a._rorb_insert(%s, _v, [](rorb_out* _o, %s_ptr _x) { %swrite_object(_o, _x); });" % (tc, t, CDR))
                w("}")
                w("inline void operator<<=(::CORBA::Any& _a, %s_ptr* _v) {" % t)
                w("  _a <<= *_v;")
                w("  ::CORBA::release(*_v);")
                w("  *_v = nullptr;")
                w("}")
                w("inline ::CORBA::Boolean operator>>=(const ::CORBA::Any& _a, %s_ptr& _v) {" % t)
                w("  const %s_var* _p = nullptr;" % t)
                w("  if (!_a._rorb_extract_ptr(%s, _p)) return false;" % tc)
                w("  _v = _p->in();")
                w("  return true;")
                w("}")
            else:
                w("inline void operator<<=(::CORBA::Any& _a, const %s& _v) { _a._rorb_insert(%s, _v); }" % (t, tc))
                w("inline void operator<<=(::CORBA::Any& _a, %s* _v) {" % t)
                w("  _a._rorb_insert(%s, *_v);" % tc)
                w("  delete _v;")
                w("}")
                w(
                    "inline ::CORBA::Boolean operator>>=(const ::CORBA::Any& _a, const %s*& _v) { return _a._rorb_extract_ptr(%s, _v); }"
                    % (t, tc)
                )
                w("inline ::CORBA::Boolean operator>>=(const ::CORBA::Any& _a, %s*& _v) {" % t)
                w("  const %s* _p = nullptr;" % t)
                w("  if (!_a._rorb_extract_ptr(%s, _p)) return false;" % tc)
                w("  _v = const_cast<%s*>(_p);" % t)
                w("  return true;")
                w("}")
            w()
        self.open_ns(w, ())

    def skeletons(self, w):
        for node in self.interfaces:
            mods = fe.enclosing_modules(node)
            name = cxx_name(node.name)
            if mods:
                self.open_ns(w, ("POA_" + mods[0],) + tuple(mods[1:]))
                cls = name
            else:
                self.open_ns(w, ())
                cls = "POA_" + node.name
            bases = self.bases(node)
            if bases:
                inherit = ", ".join("public virtual %s" % self.poa_scoped(b) for b in bases)
            else:
                inherit = "public virtual ::PortableServer::ServantBase"
            w("class %s : %s {" % (cls, inherit))
            w(" public:")
            w.indent()
            w("virtual ~%s() = default;" % cls)
            w("%s_ptr _this();" % self.scoped(node))
            w()
            for op in self.operations(node):
                w("virtual %s = 0;" % self.signature(op))
            w()
            w("const char* _rorb_repository_id() const override { return %s::_PD_repoId; }" % self.scoped(node))
            w("rorb_status _rorb_dispatch(const char* op, size_t len, rorb_in* in, rorb_server_reply* reply) override;")
            w("::CORBA::Boolean _rorb_is_a(const char* id) const override;")
            w.dedent()
            w()
            w(" protected:")
            w("  %s() {}" % cls)
            w("};")
            w()
        self.open_ns(w, ())

    # -- the source ------------------------------------------------------

    def generate_source(self):
        w = Writer()
        w(HEADER % self.idl_name)
        w('#include "%s%s"' % (self.base, self.opt.header_suffix))
        w()
        w("#include <memory>")
        w("#include <string_view>")
        w()
        if self.typecodes:
            w("namespace {")
            w()
            for node in self.typecodes:
                w("rorb_typecode* %s() {" % self.make_name(node))
                w("  return %s;" % self.tc_build(node))
                w("}")
                w()
            w("}  // namespace")
            w()
            for node in self.typecodes:
                w("const ::CORBA::TypeCodeConst %s(%s);" % (self.tc_name(node)[2:], self.make_name(node)))
            w()
        if self.codecs:
            w("namespace rustorb {")
            w("namespace classic {")
            w("namespace cdr {")
            w()
            for kind, node in self.codecs:
                if kind in ("struct", "exception"):
                    self.struct_codec(w, node)
                elif kind == "union":
                    self.union_codec(w, node)
            w("}  // namespace cdr")
            w("}  // namespace classic")
            w("}  // namespace rustorb")
            w()
        for node in self.interfaces:
            self.stub_source(w, node)
            self.skeleton_source(w, node)
        return w.text()

    def struct_codec(self, w, node):
        t = self.scoped(node)
        names = [cxx_name(m.name) for m in node.members]
        w("void codec<%s>::write(rorb_out* out, const %s& v) {" % (t, t))
        if not names:
            w("  (void)out;")
            w("  (void)v;")
        for n in names:
            w("  %swrite(out, v.%s);" % (CDR, n))
        w("}")
        w("void codec<%s>::read(rorb_in* in, %s& v) {" % (t, t))
        if not names:
            w("  (void)in;")
            w("  (void)v;")
        for n in names:
            w("  %sread(in, v.%s);" % (CDR, n))
        w("}")
        w()

    def union_codec(self, w, node):
        t = self.scoped(node)
        disc, cases, _ = self.cx.union_cases(node)
        dt = self.tname(disc, node)
        w("void codec<%s>::write(rorb_out* out, const %s& v) {" % (t, t))
        w("  %swrite(out, v._rorb_d);" % CDR)
        w("  switch (%s::_rorb_member(v._rorb_d)) {" % t)
        for i, (_, m, _) in enumerate(cases):
            w("    case %d:" % i)
            w("      %swrite(out, v._rorb_m_%s);" % (CDR, m))
            w("      break;")
        w("    default:")
        w("      break;")
        w("  }")
        w("}")
        w("void codec<%s>::read(rorb_in* in, %s& v) {" % (t, t))
        w("  %s d{};" % dt)
        w("  %sread(in, d);" % CDR)
        w("  v._rorb_reset(d);")
        w("  switch (%s::_rorb_member(d)) {" % t)
        for i, (_, m, _) in enumerate(cases):
            w("    case %d:" % i)
            w("      %sread(in, v._rorb_m_%s);" % (CDR, m))
            w("      break;")
        w("    default:")
        w("      break;")
        w("  }")
        w("}")
        w()

    def stub_source(self, w, node):
        t = self.scoped(node)
        name = cxx_name(node.name)
        inits = ["::CORBA::Object(h)"] + ["%s(h)" % self.scoped(b) for b in self.bases(node)]
        w("%s::%s(rorb_object* h) : %s {}" % (t[2:], name, ", ".join(inits)))
        w()
        w("%s_ptr %s::_rorb_from_handle(rorb_object* h) { return h ? new %s(h) : nullptr; }" % (t, t[2:], t))
        w()
        for op in self.operations(node):
            self.stub_operation(w, node, op)

    def stub_operation(self, w, node, op):
        wire, _, ret, params, oneway, excs, where = op
        w(self.signature(op, self.scoped(node)[2:] + "::"))
        w("{")
        w.indent()
        rc = None if ret.kind == "void" else self.category(ret, where)
        if rc in ("basic", "enum", "fixed"):
            w("%s _r{};" % self.tname(ret, where))
        elif rc in ("string", "wstring", "objref", "typecode"):
            w("%s _r;" % self.mtype(ret, where))
        elif rc == "array":
            an = self.array_name(ret, where)
            w("std::unique_ptr<%s_slice[]> _r(%s_alloc());" % (an, an))
        elif rc is not None:
            w("std::unique_ptr<%s> _r(new %s);" % (self.tname(ret, where), self.tname(ret, where)))
        after = []
        for d, n, t in params:
            if d != "out":
                continue
            c = self.category(t, where)
            v = cxx_name(n)
            if c in ("string", "wstring", "objref", "typecode"):
                w("%s _h_%s;" % (self.mtype(t, where), n))
                after.append("%s = _h_%s._retn();" % (v, n))
            elif c == "var":
                w("std::unique_ptr<%s> _h_%s(new %s);" % (self.tname(t, where), n, self.tname(t, where)))
                after.append("%s = _h_%s.release();" % (v, n))
        for d, n, t in params:
            if d != "inout":
                continue
            c = self.category(t, where)
            v = cxx_name(n)
            if c in ("string", "wstring", "objref", "typecode"):
                w("%s _h_%s;" % (self.mtype(t, where), n))
                if c == "string":
                    after.append("::CORBA::string_free(%s);" % v)
                elif c == "wstring":
                    after.append("::CORBA::wstring_free(%s);" % v)
                else:
                    after.append("::CORBA::release(%s);" % v)
                after.append("%s = _h_%s._retn();" % (v, n))
        excs_t = ", ".join(self.scoped(e) for e in excs)
        w("%sinvoke<%s>(" % (RC, excs_t))
        w.indent()
        w('this, "%s", %s,' % (wire, "true" if oneway else "false"))
        ins = [(n, t) for d, n, t in params if d in ("in", "inout")]
        if ins:
            w("[&](rorb_out* _o) {")
            for n, t in ins:
                w("  " + self.write_expr(t, cxx_name(n), where))
            w("},")
        else:
            w("%sno_args{}," % RC)
        reads = []
        if rc in ("var",):
            reads.append("%sread(_i, *_r);" % CDR)
        elif rc == "array":
            reads.append("%sread(_i, %sas_array<%s>(_r.get()));" % (CDR, RC, self.array_name(ret, where)))
        elif rc is not None:
            reads.append("%sread(_i, _r);" % CDR)
        for d, n, t in params:
            if d == "in":
                continue
            c = self.category(t, where)
            v = cxx_name(n)
            if c in ("string", "wstring", "objref", "typecode"):
                reads.append("%sread(_i, _h_%s);" % (CDR, n))
            elif c == "var" and d == "out":
                reads.append("%sread(_i, *_h_%s);" % (CDR, n))
            elif c == "array":
                reads.append("%sread(_i, %sas_array<%s>(%s));" % (CDR, RC, self.array_name(t, where), v))
            else:
                reads.append("%sread(_i, %s);" % (CDR, v))
        if reads:
            w("[&](rorb_in* _i) {")
            for r in reads:
                w("  " + r)
            w("});")
        else:
            w("%sno_results{});" % RC)
        w.dedent()
        for a in after:
            w(a)
        if rc in ("basic", "enum", "fixed"):
            w("return _r;")
        elif rc in ("string", "wstring", "objref", "typecode"):
            w("return _r._retn();")
        elif rc is not None:
            w("return _r.release();")
        w.dedent()
        w("}")
        w()

    def all_operations(self, node):
        """The operations of ``node`` and its ancestors (each once)."""
        ops = list(self.operations(node))
        for a in self.ancestors(node):
            ops.extend(self.operations(a))
        seen = set()
        out = []
        for op in ops:
            if op[0] in seen:
                continue
            seen.add(op[0])
            out.append(op)
        return out

    def skeleton_source(self, w, node):
        poa = self.poa_scoped(node)
        t = self.scoped(node)
        w("%s_ptr %s::_this() { return %s::_rorb_from_handle(_rorb_this()); }" % (t, poa[2:], t))
        w()
        ids = [fe.repository_id(node)] + [fe.repository_id(a) for a in self.ancestors(node)]
        ids.append("IDL:omg.org/CORBA/Object:1.0")
        w("::CORBA::Boolean %s::_rorb_is_a(const char* id) const {" % poa[2:])
        w("  std::string_view s(id ? id : \"\");")
        w("  return %s;" % " || ".join('s == "%s"' % i for i in ids))
        w("}")
        w()
        w("rorb_status %s::_rorb_dispatch(const char* op, size_t len, rorb_in* in, rorb_server_reply* reply) {" % poa[2:])
        w.indent()
        w("std::string_view _name(op, len);")
        for o in self.all_operations(node):
            self.dispatch_operation(w, o)
        w("(void)in;")
        w("return %sbad_operation(reply);" % RC)
        w.dedent()
        w("}")
        w()

    def dispatch_operation(self, w, op):
        wire, name, ret, params, oneway, excs, where = op
        w('if (_name == "%s") {' % wire)
        w.indent()
        w("return %supcall(reply, [&]() -> rorb_status {" % RC)
        w.indent()
        args = []
        writes = []
        for d, n, t in params:
            c = self.category(t, where)
            h = "_a_" + n
            if d == "out" and c == "var":
                w("::CORBA::VarVar<%s> %s;" % (self.tname(t, where), h))
                args.append("%s.out()" % h)
                writes.append(self.write_expr(t, "%sderef(%s.ptr())" % (RC, h), where))
                continue
            if c in ("string", "wstring", "objref", "typecode"):
                w("%s %s;" % (self.mtype(t, where), h))
                args.append({"in": "%s.in()", "inout": "%s.inout()", "out": "%s.out()"}[d] % h)
                if d != "in":
                    writes.append(self.write_expr(t, h + ".in()", where))
            elif c == "array":
                w("%s %s{};" % (self.array_name(t, where), h))
                args.append(h)
                if d != "in":
                    writes.append(self.write_expr(t, h, where))
            else:
                w("%s %s{};" % (self.tname(t, where), h))
                args.append(h)
                if d != "in":
                    writes.append(self.write_expr(t, h, where))
            if d != "out":
                w("%sread(in, %s);" % (CDR, h))
        w("%scheck_args(in);" % RC)
        rc = None if ret.kind == "void" else self.category(ret, where)
        call = "this->%s(%s)" % (name, ", ".join(args))
        if rc in ("basic", "enum", "fixed"):
            w("%s _r{};" % self.tname(ret, where))
            call = "_r = " + call
            writes.insert(0, self.write_expr(ret, "_r", where))
        elif rc in ("string", "wstring", "objref", "typecode"):
            w("%s _r;" % self.mtype(ret, where))
            call = "_r = " + call
            writes.insert(0, self.write_expr(ret, "_r.in()", where))
        elif rc == "array":
            w("std::unique_ptr<%s_slice[]> _r;" % self.array_name(ret, where))
            call = "_r.reset(%s)" % call
            writes.insert(0, self.write_expr(ret, "_r.get()", where))
        elif rc is not None:
            w("std::unique_ptr<%s> _r;" % self.tname(ret, where))
            call = "_r.reset(%s)" % call
            writes.insert(0, self.write_expr(ret, "%sderef(_r.get())" % RC, where))
        if excs:
            w("try {")
            w("  %s;" % call)
            for e in excs:
                w("} catch (const %s& _e) {" % self.scoped(e))
                w("  %sreply_user_exception(reply, _e);" % RC)
                w("  return RORB_OK;")
            w("}")
        else:
            w("%s;" % call)
        if not oneway and writes:
            w("rorb_out* _o = rorb_server_reply_output(reply);")
            w("%swrite_results([&] {" % RC)
            for x in writes:
                w("  " + x)
            w("});")
        w("return RORB_OK;")
        w.dedent()
        w("});")
        w.dedent()
        w("}")


def write_outputs(backend, outdir):
    header = backend.generate_header()
    source = backend.generate_source()
    os.makedirs(outdir, exist_ok=True)
    written = []
    for suffix, text in ((backend.opt.header_suffix, header), (backend.opt.source_suffix, source)):
        path = os.path.join(outdir, backend.base + suffix)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write(text)
        os.replace(tmp, path)
        written.append(path)
    return written
