"""Tests of ``rustorb-idl -bcxx`` (the classic C++ mapping): the command
line, the generated code and the constructs it refuses. With RUSTORB_SRC
naming a rustorb checkout that has the classic runtime (cpp/classic), the
generated code is compiled (syntax only).

Run from the repository root with idl_parser importable::

    PYTHONPATH=path/to/idl_parser python3 -m unittest discover -s python/tests
"""

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

from _paths import CODEGEN, INTEROP_IDL, TEST_IDL, rustorb  # noqa: E402

if CODEGEN not in sys.path:
    sys.path.insert(0, CODEGEN)

from rustorb_idl import cli  # noqa: E402

OUT = tempfile.mkdtemp(prefix="rustorb-idl-classic-test-")
CLASSIC = rustorb("cpp", "classic", "include")
CXX = None
if CLASSIC and os.path.isdir(CLASSIC):
    CXX = os.environ.get("CXX") or shutil.which("g++") or shutil.which("clang++")

IDLS = [
    os.path.join(TEST_IDL, "ClassicMapping.idl"),
    os.path.join(TEST_IDL, "CosNaming.idl"),
    os.path.join(INTEROP_IDL, "InteropTest.idl"),
]


def tearDownModule():
    shutil.rmtree(OUT, ignore_errors=True)


def write_idl(name, text):
    d = os.path.join(OUT, "idl")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, name)
    with open(path, "w") as f:
        f.write(textwrap.dedent(text))
    return path


def read(path):
    with open(path) as f:
        return f.read()


class ClassicBackendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.outdir = os.path.join(OUT, "gen")
        assert cli.main(["-bcxx", "-C", cls.outdir] + IDLS) == 0

    def test_outputs(self):
        for base in ("ClassicMapping", "CosNaming", "InteropTest"):
            header = read(os.path.join(self.outdir, base + "RC.h"))
            source = read(os.path.join(self.outdir, base + "RC.cc"))
            self.assertIn("Do not edit", header)
            self.assertIn("#include <rustorb/classic/CORBA.h>", header)
            self.assertIn('#include "%sRC.h"' % base, source)

    def test_suffixes(self):
        outdir = os.path.join(OUT, "suffixes")
        path = os.path.join(INTEROP_IDL, "InteropTest.idl")
        self.assertEqual(cli.main(["-bcxx", "-Wbh=.hh", "-Wbs=SK.cc", "-C", outdir, path]), 0)
        self.assertEqual(sorted(os.listdir(outdir)), ["InteropTest.hh", "InteropTestSK.cc"])

    def test_mapping(self):
        h = read(os.path.join(self.outdir, "ClassicMappingRC.h"))
        cc = read(os.path.join(self.outdir, "ClassicMappingRC.cc"))
        # Interfaces: _ptr / _var / _out, virtual base, the stub methods.
        self.assertIn("typedef Echo* Echo_ptr;", h)
        self.assertIn("typedef ::CORBA::ObjVar<Echo> Echo_var;", h)
        self.assertIn("class Echo : public virtual ::ClassicMapping::Base {", h)
        self.assertIn("class Base : public virtual ::CORBA::Object {", h)
        # Parameter passing of mapping 1.3.
        self.assertIn("virtual char* echo(const char* msg);", h)
        self.assertIn(
            "virtual ::ClassicMapping::Point move(const ::ClassicMapping::Point& p, "
            "::ClassicMapping::Point& q, ::ClassicMapping::Point& r);",
            h,
        )
        self.assertIn(
            "virtual ::ClassicMapping::Item* roundtrip(const ::ClassicMapping::Item& a, "
            "::ClassicMapping::Item& b, ::ClassicMapping::Item_out c);",
            h,
        )
        self.assertIn("virtual ::CORBA::Any* wrap(const ::CORBA::Any& a, char*& s, ::CORBA::String_out t);", h)
        self.assertIn(
            "virtual ::ClassicMapping::Base_ptr self_ref(::ClassicMapping::Base_ptr b, "
            "::ClassicMapping::Echo_out e);",
            h,
        )
        # Fixed and variable length types.
        self.assertIn("typedef ::CORBA::FixVar<Point> Point_var;", h)
        self.assertIn("typedef Point& Point_out;", h)
        self.assertIn("typedef ::CORBA::VarVar<Item> Item_var;", h)
        # Sequences are classes; members use String_var and _var.
        self.assertIn("class LongSeq : public ::CORBA::Sequence<::CORBA::Long> {", h)
        self.assertIn("class NameSeq : public ::CORBA::Sequence<::CORBA::String_var> {", h)
        self.assertIn("::CORBA::String_var name;", h)
        self.assertIn("::CORBA::Sequence<::ClassicMapping::Point> pts;", h)
        # Arrays, with _slice and _alloc.
        self.assertIn("typedef ::CORBA::Double Mat[2][3];", h)
        self.assertIn("typedef ::CORBA::Double Mat_slice[3];", h)
        # Unscoped enums, constants.
        self.assertIn("enum Color {", h)
        self.assertIn("const ::CORBA::Long ANSWER = 42;", h)
        self.assertIn('const char* const GREETING = "hello";', h)
        # Exceptions.
        self.assertIn("class Failed : public ::CORBA::UserException {", h)
        self.assertIn('static constexpr const char* _PD_repoId = "IDL:ClassicMapping/Failed:1.0";', h)
        # Anys and TypeCodes.
        self.assertIn("inline void operator<<=(::CORBA::Any& _a, const ::ClassicMapping::Item& _v)", h)
        self.assertIn("extern const ::CORBA::TypeCodeConst _tc_Item;", h)
        # Skeletons in POA_<module>.
        self.assertIn("namespace POA_ClassicMapping {", h)
        self.assertIn("class Echo : public virtual ::POA_ClassicMapping::Base {", h)
        self.assertIn("virtual char* echo(const char* msg) = 0;", h)
        # The wire names of attributes, user exceptions, oneway.
        self.assertIn('_name == "_get_counter"', cc)
        self.assertIn('_name == "_set_counter"', cc)
        self.assertIn("invoke<::ClassicMapping::Failed>(", cc)
        self.assertIn('this, "notify", true,', cc)

    def test_options(self):
        path = os.path.join(INTEROP_IDL, "InteropTest.idl")
        self.assertEqual(cli.main(["-bcxx", "-Wbglobal=x", "-C", OUT, path]), 2)

    def test_unsupported(self):
        cases = {
            "valuetype": "module U { valuetype V { public long x; }; };",
            "abstract": "module U { abstract interface A { void f(); }; };",
            "fixed": "module U { struct S { fixed<5, 2> f; }; };",
            "variable_array_argument": (
                "module U { typedef string A[2]; interface I { void f(in A a); }; };"
            ),
        }
        for name, text in cases.items():
            with self.subTest(name):
                path = write_idl("Unsupported_%s.idl" % name, text)
                self.assertEqual(cli.main(["-bcxx", "-C", OUT, path]), 1)

    @unittest.skipUnless(
        CXX, "no C++ compiler, or no rustorb checkout with cpp/classic in RUSTORB_SRC"
    )
    def test_compiles(self):
        for base in ("ClassicMapping", "CosNaming", "InteropTest"):
            with self.subTest(base):
                subprocess.run(
                    [
                        CXX,
                        "-std=c++17",
                        "-fsyntax-only",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        "-I" + CLASSIC,
                        "-I" + rustorb("crates", "rustorb-ffi", "include"),
                        "-I" + self.outdir,
                        os.path.join(self.outdir, base + "RC.cc"),
                    ],
                    check=True,
                )


if __name__ == "__main__":
    unittest.main()
