"""Tests of ``rustorb-idl -bjava``: the command line, the generated code and
the constructs the Java backend refuses. The generated code is compiled with
the runtime (java/src/main/java) when javac is found; java/ (mvn verify)
runs it.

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

from _paths import CODEGEN, CPP_IDL, INTEROP_IDL, TEST_IDL, rustorb  # noqa: E402,F401
RUNTIME = rustorb("java", "src", "main", "java")

if CODEGEN not in sys.path:
    sys.path.insert(0, CODEGEN)

from rustorb_idl import cli  # noqa: E402

OUT = tempfile.mkdtemp(prefix="rustorb-idl-java-test-")
# Compiling the generated code needs the Java runtime of rustorb (RUSTORB_SRC).
JAVAC = shutil.which("javac") if RUNTIME else None


def _javac_release():
    """The newest --release javac takes (the runtime needs 22, for FFM)."""
    try:
        out = subprocess.run([JAVAC, "-version"], capture_output=True, text=True).stdout
        return int(out.split()[1].split(".")[0])
    except (OSError, IndexError, ValueError):
        return 0


if JAVAC and _javac_release() < 22:
    JAVAC = None

IDLS = [
    os.path.join(INTEROP_IDL, "InteropTest.idl"),
    os.path.join(INTEROP_IDL, "AnyTest.idl"),
    os.path.join(INTEROP_IDL, "AnyTestHidden.idl"),
    os.path.join(INTEROP_IDL, "ValueTest.idl"),
    os.path.join(INTEROP_IDL, "PoaProbe.idl"),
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


class JavaBackendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.outdir = os.path.join(OUT, "gen")
        assert cli.main(["-bjava", "-I", INTEROP_IDL, "-C", cls.outdir] + IDLS) == 0
        path = os.path.join(CPP_IDL, "CxxMapping.idl")
        assert cli.main(["-bjava", "-Wbpackage=mapping", "-C", cls.outdir, path]) == 0

    def java(self, *parts):
        return read(os.path.join(self.outdir, *parts) + ".java")

    def test_outputs(self):
        echo = os.path.join(self.outdir, "InteropTest")
        for name in ("Echo", "EchoOperations", "EchoHelper", "EchoHolder", "_EchoStub",
                     "EchoPOA", "EchoPOATie", "Point", "PointHelper", "PointHolder",
                     "Color", "Value", "LongSeqHelper", "LongSeqHolder", "MAGIC"):
            self.assertTrue(os.path.exists(os.path.join(echo, name + ".java")), name)
        self.assertIn("Do not edit", self.java("InteropTest", "Echo"))
        self.assertIn("package InteropTest;", self.java("InteropTest", "Echo"))

    def test_mapping(self):
        # -Wbpackage puts the definitions outside modules in the package.
        self.assertIn("package mapping;", self.java("mapping", "GlobalPoint"))
        self.assertIn("package mapping.CxxMapping;", self.java("mapping", "CxxMapping", "Types"))
        # Types inside an interface or a struct are in <Name>Package.
        self.assertIn(
            "package mapping.CxxMapping.BasePackage;",
            self.java("mapping", "CxxMapping", "BasePackage", "BaseError"),
        )
        self.assertIn("package mapping.CxxMapping.OuterPackage;",
                      self.java("mapping", "CxxMapping", "OuterPackage", "Mode"))
        # Java keywords and the methods of java.lang.Object get a _.
        self.assertIn("public int _class;", self.java("mapping", "CxxMapping", "Keywords"))
        self.assertIn("void _notify(String msg);",
                      self.java("mapping", "CxxMapping", "DerivedOperations"))
        # The operation name on the wire keeps the IDL spelling.
        self.assertIn('"notify"', self.java("mapping", "CxxMapping", "_DerivedStub"))
        # Constants of a module are interfaces with a value; of an
        # interface, fields of the signature interface.
        self.assertIn('String value = "abcd";', self.java("mapping", "CxxMapping", "C_STRING"))
        self.assertIn("int BASE_CONST = 7;", self.java("mapping", "CxxMapping", "Base"))
        # in, inout and out arguments.
        self.assertIn(
            "int derived_op(int a, org.omg.CORBA.IntHolder b, org.omg.CORBA.IntHolder c)",
            self.java("mapping", "CxxMapping", "DerivedOperations"),
        )
        # Skeletons follow the standard mapping.
        poa = self.java("mapping", "CxxMapping", "TypesPOA")
        self.assertIn("extends org.omg.PortableServer.Servant", poa)
        self.assertIn("implements mapping.CxxMapping.TypesOperations, "
                      "org.omg.CORBA.portable.InvokeHandler", poa)

    def test_typecodes(self):
        helper = self.java("AnyTest", "NodeHelper")
        # Recursion through NodeSeq refers back to Node.
        self.assertIn('create_recursive_tc(_id)', helper)
        choice = self.java("AnyTest", "ChoiceHelper")
        # Union labels in order, the default member labelled by octet 0.
        self.assertLess(choice.index("insert_long(2)"), choice.index("insert_long(3)"))
        self.assertIn("insert_octet((byte) 0)", choice)
        # An alias Helper inserts with the alias TypeCode.
        self.assertIn("create_alias_tc", self.java("AnyTest", "CountHelper"))

    def test_fixed(self):
        money = self.java("mapping", "CxxMapping", "MoneyHelper")
        self.assertIn("create_fixed_tc((short) 5, (short) 2)", money)
        self.assertIn("$out.write_fixed(value, (short) 5, (short) 2);", money)
        self.assertIn("$result = $in.read_fixed((short) 5, (short) 2);", money)
        # Constants have the scale of their type.
        self.assertIn('new java.math.BigDecimal("12.50")', self.java("mapping", "CxxMapping", "C_FIXED"))
        self.assertIn('new java.math.BigDecimal("-1.50")', self.java("mapping", "CxxMapping", "C_MONEY"))
        self.assertIn("org.omg.CORBA.FixedHolder whole",
                      self.java("mapping", "CxxMapping", "TypesOperations"))
        path = write_idl("FixedRange.idl", "module U { typedef fixed<3, 1> F; const F C = 0.25d; };")
        self.assertEqual(cli.main(["-bjava", "-C", OUT, path]), 1)

    def test_options(self):
        path = os.path.join(INTEROP_IDL, "InteropTest.idl")
        self.assertEqual(cli.main(["-bjava", "-Wbh=.h", "-C", OUT, path]), 2)
        self.assertEqual(cli.main(["-bjava", "-Wbglobal=x", "-C", OUT, path]), 2)

    def test_idlj_names(self):
        # -Wbidlj_names: identifiers ending with Helper, Holder or Package
        # (longer than the suffix) get a leading _, as the JDK's idlj names
        # them (checked against idlj 1.8 by running it); the wire names and
        # repository ids keep the IDL names. Without it they are kept.
        text = textwrap.dedent("""
            module SDOPackage { struct S { long a; }; };
            module N {
              enum EPackage { x, y };
              typedef long FHolder;
              const long GHelper = 1;
              struct Helper { long a; };
              struct XOperations { long a; };
              interface I { void hPackage(); attribute long iHolder; };
              struct K { long lPackage; };
            };
        """)
        path = write_idl("IdljNames.idl", text)
        on = tempfile.mkdtemp(prefix="rustorb-idl-java-idlj-")
        off = tempfile.mkdtemp(prefix="rustorb-idl-java-noidlj-")
        self.assertEqual(cli.main(["-bjava", "-Wbidlj_names", "-C", on, path]), 0)
        self.assertEqual(cli.main(["-bjava", "-C", off, path]), 0)

        def read(root, *parts):
            with open(os.path.join(root, *parts), encoding="utf-8") as f:
                return f.read()

        for name in ["_SDOPackage/S.java", "N/_EPackage.java", "N/_FHolderHelper.java",
                     "N/_GHelper.java", "N/Helper.java", "N/XOperations.java"]:
            self.assertTrue(os.path.exists(os.path.join(on, name)), name)
        self.assertIn("package _SDOPackage;", read(on, "_SDOPackage", "S.java"))
        self.assertIn('"IDL:SDOPackage/S:1.0"', read(on, "_SDOPackage", "SHelper.java"))
        self.assertIn("void _hPackage();", read(on, "N", "IOperations.java"))
        self.assertIn("int _iHolder();", read(on, "N", "IOperations.java"))
        self.assertIn('"hPackage"', read(on, "N", "_IStub.java"))
        self.assertIn('"_get_iHolder"', read(on, "N", "_IStub.java"))
        self.assertIn("public int _lPackage;", read(on, "N", "K.java"))
        for name in ["SDOPackage/S.java", "N/EPackage.java", "N/FHolderHelper.java", "N/GHelper.java"]:
            self.assertTrue(os.path.exists(os.path.join(off, name)), name)
        self.assertIn("void hPackage();", read(off, "N", "IOperations.java"))
        # The flag does not stay on for later runs.
        again = tempfile.mkdtemp(prefix="rustorb-idl-java-again-")
        self.assertEqual(cli.main(["-bjava", "-C", again, path]), 0)
        self.assertTrue(os.path.exists(os.path.join(again, "SDOPackage", "S.java")))

    def test_unsupported(self):
        cases = {
            "supports_local": "module U { local interface I {}; valuetype V supports I { public long x; }; };",
        }
        for name, text in cases.items():
            with self.subTest(name):
                path = write_idl("Unsupported_%s.idl" % name, text)
                self.assertEqual(cli.main(["-bjava", "-C", OUT, path]), 1)

    def test_abstract_interfaces(self):
        path = write_idl(
            "Abstracts.idl",
            """
            module Abs {
              abstract interface A { string a(); };
              abstract interface B : A { long b(); };
              interface I : B { void i(); };
              interface J : I, A { void j(); };
              valuetype V supports B { public long x; };
              valuetype W supports A, J { public long y; };
              interface Use { A swap(in B b, inout A x, out B y); };
            };
        """,
        )
        outdir = os.path.join(OUT, "abstracts")
        self.assertEqual(cli.main(["-bjava", "-C", outdir, path]), 0)
        d = os.path.join(outdir, "Abs")
        # An abstract interface has its operations itself, and a stub.
        self.assertIn(
            "public interface B extends Abs.A, org.omg.CORBA.portable.IDLEntity {",
            read(os.path.join(d, "B.java")),
        )
        self.assertIn("String a();", read(os.path.join(d, "A.java")))
        self.assertFalse(os.path.exists(os.path.join(d, "AOperations.java")))
        self.assertFalse(os.path.exists(os.path.join(d, "APOA.java")))
        self.assertIn(
            "public class _BStub extends org.omg.CORBA.portable.ObjectImpl implements Abs.B {",
            read(os.path.join(d, "_BStub.java")),
        )
        helper = read(os.path.join(d, "BHelper.java"))
        self.assertIn("create_abstract_interface_tc(_id, \"B\")", helper)
        self.assertIn(".write_abstract_interface(value);", helper)
        self.assertIn(".read_abstract_interface());", helper)
        self.assertIn("public static Abs.B narrow(java.lang.Object obj) {", helper)
        # A concrete interface's operations extend its abstract bases.
        self.assertIn(
            "public interface IOperations extends Abs.B {", read(os.path.join(d, "IOperations.java"))
        )
        self.assertIn(
            "public interface I extends IOperations, org.omg.CORBA.Object,",
            read(os.path.join(d, "I.java")),
        )
        self.assertIn("public String a() {", read(os.path.join(d, "_IStub.java")))
        self.assertIn('"a"', read(os.path.join(d, "IPOA.java")))
        # A valuetype implements the abstract interfaces it supports.
        self.assertIn("implements org.omg.CORBA.portable.StreamableValue, Abs.B {",
                      read(os.path.join(d, "V.java")))
        self.assertIn("org.omg.CORBA.portable.StreamableValue, Abs.A, Abs.JOperations {",
                      read(os.path.join(d, "W.java")))
        if JAVAC:
            sources = []
            for root in (RUNTIME, outdir):
                for dirpath, _, names in os.walk(root):
                    sources += [os.path.join(dirpath, n) for n in names if n.endswith(".java")]
            listing = os.path.join(OUT, "abstracts.txt")
            with open(listing, "w") as f:
                f.write("\n".join(sources))
            subprocess.run(
                [JAVAC, "--release", "22", "-encoding", "UTF-8", "-Xlint:all,-serial", "-Werror",
                 "-d", os.path.join(OUT, "abstracts-classes"), "@" + listing],
                check=True,
            )

    def test_value_behaviour(self):
        path = write_idl(
            "Behave.idl",
            """
            module Behave {
              interface Meter { long reading(); };
              custom valuetype Tagged { public long tag; };
              valuetype Gauge supports Meter {
                public long level;
                long scaled(in long by);
                factory init(in long level);
              };
            };
        """,
        )
        outdir = os.path.join(OUT, "behave")
        self.assertEqual(cli.main(["-bjava", "-C", outdir, path]), 0)
        d = os.path.join(outdir, "Behave")
        self.assertIn(
            "public abstract class Tagged implements org.omg.CORBA.portable.CustomValue {",
            read(os.path.join(d, "Tagged.java")),
        )
        gauge = read(os.path.join(d, "Gauge.java"))
        self.assertIn(
            "public abstract class Gauge implements org.omg.CORBA.portable.StreamableValue,"
            " Behave.MeterOperations {",
            gauge,
        )
        self.assertIn("public abstract int scaled(int by);", gauge)
        self.assertIn("Behave.Gauge init(int level);", read(os.path.join(d, "GaugeValueFactory.java")))
        # Only the valuetypes without behaviour have default factories.
        self.assertFalse(os.path.exists(os.path.join(d, "GaugeDefaultFactory.java")))
        self.assertFalse(os.path.exists(os.path.join(d, "TaggedDefaultFactory.java")))

    def test_valuetypes(self):
        path = write_idl(
            "Values.idl",
            """
            module Values {
              valuetype Later;
              abstract valuetype Named {};
              valuetype Base { public long a; private string from; };
              valuetype Derived : truncatable Base, Named {
                struct In { long q; };
                public In inner;
                public Later later;
              };
              valuetype Later { public Later next; };
              valuetype Box sequence<long>;
              valuetype Count long;
              interface Store { Derived swap(in Base b, inout Box x, out Later l, in Count c); };
            };
        """,
        )
        outdir = os.path.join(OUT, "values")
        self.assertEqual(cli.main(["-bjava", "-C", outdir, path]), 0)
        values = os.path.join(outdir, "Values")
        derived = read(os.path.join(values, "Derived.java"))
        self.assertIn("public class Derived extends Values.Base implements", derived)
        self.assertIn(
            '_rorb_truncatable_ids = {"IDL:Values/Derived:1.0", "IDL:Values/Base:1.0"};', derived
        )
        self.assertIn("public Values.DerivedPackage.In inner;", derived)
        self.assertIn("super._read($in);", derived)
        # Private members are protected fields.
        self.assertIn("protected String from;", read(os.path.join(values, "Base.java")))
        self.assertTrue(os.path.exists(os.path.join(values, "DerivedDefaultFactory.java")))
        self.assertTrue(os.path.exists(os.path.join(values, "DerivedPackage", "In.java")))
        # A box of a basic type has a class of its own; others map to the type.
        self.assertIn("public int value;", read(os.path.join(values, "Count.java")))
        self.assertFalse(os.path.exists(os.path.join(values, "Box.java")))
        box = read(os.path.join(values, "BoxHelper.java"))
        self.assertIn("implements org.omg.CORBA.portable.BoxedValueHelper", box)
        self.assertIn("public static int[] read(", box)
        later = read(os.path.join(values, "LaterHelper.java"))
        self.assertIn("create_recursive_tc(_id)", later)
        self.assertIn("create_value_tc(_id, \"Later\"", later)

    @unittest.skipUnless(JAVAC, "no javac for Java 22 or later, or no rustorb checkout in RUSTORB_SRC")
    def test_compiles(self):
        sources = []
        for d in (RUNTIME, self.outdir):
            for dirpath, _, names in os.walk(d):
                sources += [os.path.join(dirpath, n) for n in names if n.endswith(".java")]
        listing = os.path.join(OUT, "sources.txt")
        with open(listing, "w") as f:
            f.write("\n".join(sources))
        subprocess.run(
            [JAVAC, "--release", "22", "-encoding", "UTF-8", "-Xlint:all,-serial", "-Werror",
             "-d", os.path.join(OUT, "classes"), "@" + listing],
            check=True,
        )


if __name__ == "__main__":
    unittest.main()
