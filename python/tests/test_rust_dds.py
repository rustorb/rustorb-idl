"""Tests of the DDS type support of ``rustorb-idl -brust`` (``-Wbdds``,
``-Wbdds_only``): the annotations the frontend reads and the constructs the
generator refuses. The generated code itself is compiled and run by
``cargo test -p rustorb-codegen`` (tests/dds_mapping.rs).

Run from the repository root with idl_parser importable::

    PYTHONPATH=path/to/idl_parser python3 -m unittest discover -s python/tests
"""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import textwrap
import unittest

from _paths import CODEGEN, CPP_IDL, INTEROP_IDL, TEST_IDL, rustorb  # noqa: E402,F401

if CODEGEN not in sys.path:
    sys.path.insert(0, CODEGEN)

from rustorb_idl import cli  # noqa: E402
from rustorb_idl import frontend as fe  # noqa: E402

OUT = tempfile.mkdtemp(prefix="rustorb-idl-dds-test-")


def tearDownModule():
    shutil.rmtree(OUT, ignore_errors=True)


def write_idl(name, text):
    d = os.path.join(OUT, "idl")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, name)
    with open(path, "w") as f:
        f.write(textwrap.dedent(text))
    return path


def run(idl_text, *options, name="T.idl"):
    """Runs the generator; returns (status, stderr, generated text)."""
    path = write_idl(name, idl_text)
    outdir = os.path.join(OUT, "gen")
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        status = cli.main(["-brust", "-Wbno_rustfmt", "-C", outdir] + list(options) + [path])
    text = None
    out = os.path.join(outdir, cli.rust_backend.file_module(path) + ".rs")
    if status == 0:
        with open(out) as f:
            text = f.read()
        os.remove(out)
    return status, err.getvalue(), text


def struct_node(idl_text, name):
    path = write_idl("Node.idl", idl_text)
    spec = fe.load(path, giop=False)
    for it in fe.definitions(spec):
        if it.node.name == name:
            return it.node
    raise KeyError(name)


class MemberIdTest(unittest.TestCase):
    def test_hash_of_the_spec_example(self):
        # DDS-XTypes 7.3.1.2.1.1, example 2.
        self.assertEqual(fe.hashed_id("color"), 0x0FA5DD70)
        self.assertEqual(fe.hashed_id("shapesize"), 0x047790DA)

    def test_sequential_and_explicit_ids(self):
        node = struct_node(
            """
            struct S { long a; @id(10) long b; long c; @hashid long d; long e; };
            """,
            "S",
        )
        ids = fe.member_ids(node, node.members)
        h = fe.hashed_id("d")
        self.assertEqual(ids, [0, 10, 11, h, h + 1])

    def test_autoid_hash_from_the_module(self):
        node = struct_node(
            """
            @autoid(HASH) module M { struct S { long color; @hashid("shapesize") long size; @id(3) long x; }; };
            """,
            "S",
        )
        self.assertEqual(fe.member_ids(node, node.members), [0x0FA5DD70, 0x047790DA, 3])

    def test_autoid_without_a_value_is_hash(self):
        node = struct_node("@autoid struct S { long color; };", "S")
        self.assertEqual(fe.member_ids(node, node.members), [0x0FA5DD70])

    def test_duplicate_ids_are_refused(self):
        node = struct_node("struct S { @id(1) long a; @id(1) long b; };", "S")
        with self.assertRaises(fe.GeneratorError):
            fe.member_ids(node, node.members)

    def test_extensibility(self):
        self.assertEqual(fe.extensibility(struct_node("struct S { long a; };", "S")), "appendable")
        self.assertEqual(fe.extensibility(struct_node("@final struct S { long a; };", "S")), "final")
        self.assertEqual(
            fe.extensibility(struct_node("@extensibility(MUTABLE) struct S { long a; };", "S")),
            "mutable",
        )
        with self.assertRaises(fe.GeneratorError):
            fe.extensibility(struct_node("@final @mutable struct S { long a; };", "S"))

    def test_nested(self):
        idl = """
            @default_nested module M {
              struct A { long a; };
              @topic struct B { long a; };
              @nested(FALSE) struct C { long a; };
            };
            struct D { long a; };
            @nested struct E { long a; };
            """
        self.assertTrue(fe.is_nested(struct_node(idl, "A")))
        self.assertFalse(fe.is_nested(struct_node(idl, "B")))
        self.assertFalse(fe.is_nested(struct_node(idl, "C")))
        self.assertFalse(fe.is_nested(struct_node(idl, "D")))
        self.assertTrue(fe.is_nested(struct_node(idl, "E")))


class GeneratorTest(unittest.TestCase):
    def test_dds_only_has_no_corba_code(self):
        status, err, text = run("@topic struct S { @key long id; @optional string s; };", "-Wbdds_only")
        self.assertEqual(status, 0, err)
        self.assertNotIn("rustorb_core", text)
        self.assertIn("const _: () = ::rustorb_typesupport::GENERATED_CODE_VERSION_1;", text)
        self.assertIn("pub s: ::std::option::Option<::std::string::String>,", text)
        self.assertIn("impl ::rustorb_typesupport::TopicType for S {", text)
        self.assertIn("const KEYED: bool = true;", text)

    def test_a_type_named_like_a_std_type(self):
        # ROS 2's std_msgs/msg/String on DDS: `String_` maps to the Rust
        # name `String`, so the members name the standard types by their
        # full path.
        idl = """
            module std_msgs { module msg { module dds_ {
                struct String_ { string data; sequence<string> more; @optional string maybe; };
            }; }; };
            """
        status, err, text = run(idl, "-Wbdds_only")
        self.assertEqual(status, 0, err)
        self.assertIn("pub struct String {", text)
        self.assertIn("pub data: ::std::string::String,", text)
        self.assertIn("pub more: ::std::vec::Vec<::std::string::String>,", text)
        self.assertIn("pub maybe: ::std::option::Option<::std::string::String>,", text)
        self.assertIn('const TYPE_NAME: &\'static str = "std_msgs::msg::dds_::String_";', text)

    def test_dds_adds_to_the_corba_code(self):
        status, err, text = run("struct S { @key long id; };", "-Wbdds")
        self.assertEqual(status, 0, err)
        self.assertIn("impl ::rustorb_core::idl::IdlType for S {", text)
        self.assertIn("impl ::rustorb_typesupport::TypeSupport for S {", text)

    def test_corba_refuses_what_giop_cannot_send(self):
        for options in ([], ["-Wbdds"]):
            status, err, _ = run("struct S { @optional long a; };", *options)
            self.assertEqual(status, 1)
            self.assertIn("@optional is not supported", err)

    def test_nested_types_are_not_topics(self):
        status, err, text = run("@nested struct S { long a; };", "-Wbdds_only")
        self.assertEqual(status, 0, err)
        self.assertIn("impl ::rustorb_typesupport::TypeSupport for S {", text)
        self.assertNotIn("TopicType", text)

    def test_default_extensibility_option(self):
        status, err, text = run("struct S { long a; };", "-Wbdds_only", "-Wbextensibility=final")
        self.assertEqual(status, 0, err)
        self.assertIn("::rustorb_typesupport::Extensibility::Final", text)
        self.assertNotIn("Appendable", text)
        status, err, _ = run("struct S { long a; };", "-Wbdds_only", "-Wbextensibility=open")
        self.assertEqual(status, 2)

    def test_typesupport_path(self):
        status, err, text = run("struct S { long a; };", "-Wbdds_only", "-Wbtypesupport=crate::ts")
        self.assertEqual(status, 0, err)
        self.assertIn("impl crate::ts::TypeSupport for S {", text)

    def test_refused(self):
        cases = [
            ("struct S; struct S { long a; @optional S s; };", "by value"),
            ("struct S { @key @optional long a; };", "both @key and @optional"),
            ("@mutable union U switch (long) { case 1: long a; };", "mutable unions"),
            ("interface I { void f(); };", "no form in DDS"),
            ("exception E { long a; };", "no form in DDS"),
            ("struct S { any a; };", "any has no form in DDS"),
            ("@bit_bound(8) enum E { @value(300) A };", "does not fit"),
            ("struct S { @id(1) long a; @id(1) long b; };", "the same member ID"),
            ("struct S { @non_serialized long a; };", "not supported for DDS yet"),
        ]
        for idl, message in cases:
            status, err, _ = run(idl, "-Wbdds_only")
            self.assertEqual(status, 1, idl)
            self.assertIn(message, err, idl)

    def test_bitmask_needs_dds(self):
        status, err, _ = run("bitmask B { A, B2 };")
        self.assertEqual(status, 1)
        self.assertIn("only for DDS", err)
        status, err, text = run("@bit_bound(16) bitmask B { A, @position(9) FLAG_B };", "-Wbdds_only")
        self.assertEqual(status, 0, err)
        self.assertIn("pub struct B(pub u16);", text)
        self.assertIn("pub const FLAG_B: B = B(1 << 9);", text)



class XTypesTest(unittest.TestCase):
    """``-Wbxtypes``: the DDS-XTypes descriptions. rustorb-dds compiles the
    output for its fixtures and checks the TypeObjects built from it against
    those of Cyclone DDS (crates/rustorb-xtypes/tests/cyclonedds.rs)."""

    IDL = """
        module A {
            typedef sequence<long, 3> Longs;
            enum E { X, @default_literal Y };
        };
        module B {
            @appendable struct S {
                @key long id;
                A::Longs l;
                A::E e;
                @hashid("h") long hashed;
                long grid[2][3];
            };
            union U switch (A::E) { case A::X: long x; default: string s; };
        };
        """

    def test_descriptions(self):
        status, err, text = run(self.IDL, "-Wbdds_only", "-Wbxtypes")
        self.assertEqual(status, 0, err)
        for name in ("E", "S", "U"):
            self.assertIn("impl ::rustorb_xtypes::types::DescribeType for %s {" % name, text)
        self.assertIn("pub fn __xtypes_Longs() -> ::rustorb_xtypes::types::Type {", text)
        self.assertIn("super::a::__xtypes_Longs()", text)
        self.assertIn('name: "B::S".into(),', text)
        self.assertIn("dimensions: vec![2, 3]", text)
        self.assertIn('hash_id: Some("h".into())', text)
        self.assertIn('name: "Y".into(), value: 1, default: true', text)
        # Labels are the values of the enumerators.
        self.assertIn('::new("x", 0, ::rustorb_xtypes::types::Type::Primitive(', text)
        self.assertIn("vec![0])", text)

    def test_only_with_the_option(self):
        status, err, text = run(self.IDL, "-Wbdds_only")
        self.assertEqual(status, 0, err)
        self.assertNotIn("rustorb_xtypes", text)

    def test_path(self):
        status, err, text = run(self.IDL, "-Wbdds_only", "-Wbxtypes=crate::xt")
        self.assertEqual(status, 0, err)
        self.assertIn("impl crate::xt::types::DescribeType for S {", text)

    def test_needs_dds(self):
        status, err, _ = run(self.IDL, "-Wbxtypes")
        self.assertEqual(status, 2)
        self.assertIn("needs -Wbdds", err)

    def test_recursive_types(self):
        # DDS-XTypes 7.3.4.8: the types of a strongly connected component
        # are described together, by one function, with forward
        # declarations. rustorb-dds checks the TypeObjects against those it
        # builds by hand.
        idl = """
            module M {
              struct Node;
              typedef sequence<Node> NodeSeq;
              struct Node { long data; NodeSeq children; };
              struct A;
              struct B { sequence<A> as; };
              struct A { @key long id; sequence<B> bs; };
            };
            """
        status, err, text = run(idl, "-Wbdds_only", "-Wbxtypes")
        self.assertEqual(status, 0, err)
        self.assertIn("pub fn __xtypes_scc_Node() -> &'static [::rustorb_xtypes::types::Type; 2] {", text)
        self.assertIn('let f0 = ::rustorb_xtypes::types::Type::forward("M::Node");', text)
        self.assertIn('f0.define(t0.clone()).expect("a new declaration");', text)
        self.assertIn("__xtypes_scc_Node()[1].clone()", text)  # NodeSeq
        self.assertIn("pub fn __xtypes_scc_A() -> &'static [::rustorb_xtypes::types::Type; 2] {", text)
        # The key holder of Node (all members) contains Node: no bound.
        self.assertIn("fn max_key_end(_offset: usize) -> Option<usize> {\n            None", text)
        # That of A is its key only, and B reaches A only through it.
        self.assertEqual(text.count("fn max_key_end(_offset: usize)"), 1)
        status, err, text = run(
            "struct Node { long v; sequence<Node> next; };", "-Wbdds_only", "-Wbxtypes")
        self.assertEqual(status, 0, err)
        self.assertIn("__xtypes_scc_Node()[0].clone()", text)


class BitsetTest(unittest.TestCase):
    IDL = """
        module M {
          bitset Base { bitfield<2> lo; };
          bitset Flags : Base {
            bitfield<3> mode; bitfield<1> on; bitfield<4>; bitfield<5, short> delta;
          };
        };
        """

    def test_struct_and_bits(self):
        status, err, text = run(self.IDL, "-Wbdds_only", "-Wbxtypes")
        self.assertEqual(status, 0, err)
        self.assertIn("pub struct Flags {", text)
        self.assertIn("pub lo: u8,", text)
        self.assertIn("pub on: bool,", text)
        self.assertIn("pub delta: i16,", text)
        # 15 bits: a u16, the base's field first.
        self.assertIn("pub fn to_bits(self) -> u16 {", text)
        self.assertIn("(((self.delta as u64) & 0x1f) << 10)", text)
        self.assertIn("delta: ((((b >> 10) << 59) as i64) >> 59) as i16,", text)
        self.assertIn(
            '::rustorb_xtypes::types::Bitfield { name: "mode".into(), position: 2, bitcount: 3, '
            "holder: ::rustorb_xtypes::types::Primitive::Byte },", text)

    def test_refused(self):
        status, err, _ = run(self.IDL)
        self.assertEqual(status, 1)
        self.assertIn("only for DDS", err)
        status, err, _ = run("bitset B { bitfield<3, boolean> b; };", "-Wbdds_only")
        self.assertEqual(status, 1)
        self.assertIn("does not hold", err)

if __name__ == "__main__":
    unittest.main()
