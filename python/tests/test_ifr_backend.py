"""Tests of the IFR backend (-bifr): the data file for rustorb-ifr
(rustorb's docs/interface-repository.md). The whole output for the test
IDL is also checked by the golden test (tests/golden/ifr).

Run from the repository root with idl_parser importable::

    PYTHONPATH=path/to/idl_parser python3 -m unittest discover -s python/tests
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

from _paths import CODEGEN, TEST_IDL

if CODEGEN not in sys.path:
    sys.path.insert(0, CODEGEN)

from rustorb_idl import cli, frontend, ifr_backend  # noqa: E402

MAPPING_IDL = os.path.join(TEST_IDL, "IfrMapping.idl")


def document(path, include=()):
    spec = frontend.load(path, list(include) + [os.path.dirname(path), cli.IDL_DIR])
    return ifr_backend.IfrBackend(spec).document()


def index(doc):
    """Every definition of a document by repository ID, and the ID of the
    container each is in (None at the top)."""
    by_id, parent = {}, {}

    def walk(items, owner):
        for item in items:
            by_id[item["id"]] = item
            parent[item["id"]] = owner
            walk(item.get("contents", []), item["id"])

    walk(doc["definitions"], None)
    return by_id, parent


class MappingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = document(MAPPING_IDL)
        cls.defs, cls.parent = index(cls.doc)

    def d(self, name, prefix="IDL:rustorb.org/IfrMapping/", version="1.0"):
        return self.defs["%s%s:%s" % (prefix, name, version)]

    def test_header(self):
        self.assertEqual(self.doc["rustorb_ifr"], 1)
        self.assertEqual(self.doc["generator"], "rustorb-idl")
        self.assertEqual(self.doc["source"], "IfrMapping.idl")

    def test_included_definitions_and_reopened_module(self):
        names = [d["name"] for d in self.doc["definitions"]]
        self.assertEqual(names.count("IfrCommon"), 1)
        common = self.defs["IDL:IfrCommon:1.0"]
        self.assertNotIn("file", common)
        self.assertEqual([c["name"] for c in common["contents"]], ["Time", "TimedLong"])
        self.assertEqual(common["contents"][0]["file"], "IfrIncluded.idl")
        self.assertEqual(common["contents"][1]["file"], "IfrMapping.idl")
        # The prefix of the main file applies to the reopened module only.
        self.assertIn("IDL:rustorb.org/IfrCommon/TimedLong:1.0", self.defs)

    def test_global_definitions(self):
        c = self.defs["IDL:GLOBAL_LIMIT:1.0"]
        self.assertEqual(c["file"], "IfrMapping.idl")
        self.assertIsNone(self.parent["IDL:GLOBAL_LIMIT:1.0"])

    def test_constants(self):
        want = {
            "C_SHORT": ({"kind": "short"}, -3),
            "C_ULONG": ({"kind": "ulong"}, 4000000000),
            "C_LONGLONG": ({"kind": "longlong"}, "-9000000000"),
            "C_ULONGLONG": ({"kind": "ulonglong"}, "18000000000000000000"),
            "C_DOUBLE": ({"kind": "double"}, 0.25),
            "C_TRUE": ({"kind": "boolean"}, True),
            "C_CHAR": ({"kind": "char"}, "x"),
            "C_WCHAR": ({"kind": "wchar"}, "y"),
            "C_STRING": ({"kind": "string"}, 'quote " and backslash \\'),
            "C_OCTET": ({"kind": "octet"}, 255),
            "C_FIXED": ({"kind": "fixed", "digits": 4, "scale": 2}, "12.50"),
            "C_ENUM": ({"ref": "IDL:rustorb.org/IfrMapping/Color:1.0"}, "GREEN"),
            "C_ALIASED": ({"ref": "IDL:rustorb.org/IfrMapping/Length:1.0"}, 7),
        }
        for name, (t, v) in want.items():
            with self.subTest(name=name):
                c = self.d(name)
                self.assertEqual(c["kind"], "constant")
                self.assertEqual(c["type"], t)
                self.assertEqual(c["value"], v)

    def test_anonymous_types(self):
        self.assertEqual(self.d("Name8")["type"], {"kind": "string", "bound": 8})
        self.assertEqual(
            self.d("Times4")["type"],
            {"kind": "sequence", "bound": 4, "element": {"ref": "IDL:IfrCommon/Time:1.0"}},
        )
        self.assertEqual(
            self.d("Matrix")["type"],
            {"kind": "array", "length": 2,
             "element": {"kind": "array", "length": 3, "element": {"kind": "long"}}},
        )
        self.assertEqual(self.d("ObjAlias")["type"], {"kind": "objref"})
        self.assertEqual(self.d("TcAlias")["type"], {"kind": "TypeCode"})
        self.assertEqual(self.d("WithValues")["members"][1]["type"], {"kind": "value_base"})

    def test_struct_with_nested_type_and_recursion(self):
        node = self.d("Node")
        self.assertEqual(node["kind"], "struct")
        self.assertEqual([c["name"] for c in node["contents"]], ["Payload"])
        self.assertNotIn("file", node["contents"][0])
        self.assertEqual(node["members"][1]["type"]["element"], {"ref": node["id"]})
        # The forward declaration has no object of its own.
        names = [c["name"] for c in self.defs["IDL:rustorb.org/IfrMapping:1.0"]["contents"]]
        self.assertEqual(names.count("Node"), 1)
        self.assertEqual(names.count("Base"), 1)

    def test_unions(self):
        u = self.d("ByColor")
        self.assertEqual(u["discriminator"], {"ref": "IDL:rustorb.org/IfrMapping/Color:1.0"})
        self.assertEqual(u["members"][0]["labels"], ["RED", "GREEN"])
        u = self.d("ByLong")
        self.assertEqual([m["labels"] for m in u["members"]], [[1], [-2], []])
        self.assertTrue(u["members"][2]["default"])
        self.assertNotIn("default", u["members"][0])
        self.assertEqual(self.d("ByBool")["members"][0]["labels"], [True])

    def test_interface(self):
        base = self.d("Base")
        self.assertEqual(base["kind"], "interface")
        self.assertEqual(
            [(c["kind"], c["name"]) for c in base["contents"]],
            [("alias", "Names"), ("constant", "LIMIT"), ("exception", "Inner"),
             ("operation", "op"), ("operation", "notify"), ("operation", "with_context"),
             ("attribute", "counter"), ("attribute", "known"), ("attribute", "plain")],
        )
        op = self.d("Base/op")
        self.assertEqual(op["result"], {"kind": "long"})
        self.assertEqual(op["mode"], "normal")
        self.assertEqual([(p["name"], p["mode"]) for p in op["params"]],
                         [("a", "in"), ("b", "out"), ("c", "inout")])
        self.assertEqual(op["exceptions"], ["IDL:rustorb.org/IfrMapping/Failed:1.0",
                                            "IDL:rustorb.org/IfrMapping/Base/Inner:1.0"])
        self.assertEqual(self.d("Base/notify")["mode"], "oneway")
        self.assertEqual(self.d("Base/with_context")["contexts"], ["APP", "USER*"])
        counter = self.d("Base/counter")
        self.assertEqual(counter["mode"], "normal")
        self.assertEqual(counter["get_exceptions"], ["IDL:rustorb.org/IfrMapping/Failed:1.0"])
        self.assertEqual(counter["put_exceptions"], ["IDL:rustorb.org/IfrMapping/Base/Inner:1.0"])
        known = self.d("Base/known")
        self.assertEqual(known["mode"], "readonly")
        self.assertEqual(known["get_exceptions"], ["IDL:rustorb.org/IfrMapping/Failed:1.0"])
        self.assertEqual(known["put_exceptions"], [])

    def test_interface_kinds_bases_and_version(self):
        self.assertEqual(self.d("Shape")["kind"], "abstract_interface")
        helper = self.d("Helper")
        self.assertEqual(helper["kind"], "local_interface")
        self.assertEqual(helper["bases"], ["IDL:rustorb.org/IfrMapping/Shape:1.0"])
        derived = self.d("Derived", version="2.1")
        self.assertEqual(derived["version"], "2.1")
        self.assertEqual(derived["bases"], ["IDL:rustorb.org/IfrMapping/Base:1.0",
                                            "IDL:rustorb.org/IfrMapping/Shape:1.0"])

    def test_valuetypes(self):
        point = self.d("Point")
        self.assertEqual(point["kind"], "value")
        self.assertEqual((point["abstract"], point["custom"], point["truncatable"]),
                         (False, False, False))
        self.assertEqual(
            [(c["kind"], c["name"]) for c in point["contents"]],
            [("value_member", "x"), ("value_member", "y"), ("operation", "sum")],
        )
        self.assertEqual(point["contents"][0]["id"], "IDL:rustorb.org/IfrMapping/Point/x:1.0")
        self.assertEqual([c.get("access") for c in point["contents"][:2]], ["public", "private"])
        self.assertEqual(
            point["initializers"],
            [{"name": "create",
              "params": [{"name": "x", "type": {"kind": "long"}},
                         {"name": "y", "type": {"kind": "long"}}],
              "exceptions": ["IDL:rustorb.org/IfrMapping/Failed:1.0"]}],
        )
        self.assertTrue(self.d("Printable")["abstract"])
        p3 = self.d("Point3")
        self.assertTrue(p3["truncatable"])
        self.assertEqual(p3["base"], point["id"])
        self.assertEqual(p3["abstract_bases"], ["IDL:rustorb.org/IfrMapping/Printable:1.0"])
        self.assertEqual(p3["supports"], ["IDL:rustorb.org/IfrMapping/Base:1.0"])
        self.assertTrue(self.d("Packed")["custom"])
        self.assertEqual(self.d("LongBox"), {
            "kind": "value_box", "name": "LongBox", "id": "IDL:rustorb.org/IfrMapping/LongBox:1.0",
            "version": "1.0", "file": "IfrMapping.idl", "type": {"kind": "long"}})

    def test_native(self):
        self.assertEqual(self.d("Handle")["kind"], "native")

    def test_every_reference_resolves(self):
        refs = []

        def types(obj):
            if isinstance(obj, dict):
                if "ref" in obj:
                    refs.append(obj["ref"])
                for v in obj.values():
                    types(v)
            elif isinstance(obj, list):
                for v in obj:
                    types(v)

        types(self.doc)
        for item in self.defs.values():
            for key in ("bases", "abstract_bases", "supports", "exceptions",
                        "get_exceptions", "put_exceptions"):
                refs.extend(item.get(key, []))
            if item.get("base"):
                refs.append(item["base"])
        self.assertTrue(refs)
        for r in refs:
            self.assertIn(r, self.defs)


class ErrorTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rustorb-idl-ifr-")
        self.addCleanup(shutil.rmtree, self.dir)

    def run_cli(self, text, *options):
        idl = os.path.join(self.dir, "T.idl")
        with open(idl, "w") as f:
            f.write(text)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            status = cli.main(["-bifr"] + list(options) + ["-C", self.dir, idl])
        return status, err.getvalue()

    def test_forward_declaration_without_definition(self):
        status, err = self.run_cli("module M { interface I; struct S { I i; }; };\n")
        self.assertEqual(status, 1)
        self.assertIn("declared but not defined", err)

    def test_bitmask(self):
        status, err = self.run_cli("module M { bitmask B { A, C }; };\n")
        self.assertEqual(status, 1)
        self.assertIn("Interface Repository", err)

    def test_ami_option(self):
        status, err = self.run_cli("module M { interface I { void f(); }; };\n", "-Wbami")
        self.assertEqual(status, 2)
        self.assertIn("-Wbami is not for ifr", err)

    def test_writes_json(self):
        status, _ = self.run_cli("module M { interface I { void f(); }; };\n")
        self.assertEqual(status, 0)
        with open(os.path.join(self.dir, "T.ifr.json"), encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual(doc["definitions"][0]["contents"][0]["id"], "IDL:M/I:1.0")


class HelperTest(unittest.TestCase):
    def test_version_of(self):
        self.assertEqual(ifr_backend.version_of("IDL:a/b:1.2"), "1.2")
        self.assertEqual(ifr_backend.version_of("LOCAL:xyz"), "1.0")

    def test_member_id(self):
        self.assertEqual(ifr_backend.member_id("IDL:p.org/M/V:2.0", "x"), "IDL:p.org/M/V/x:1.0")

    def test_fixed_digits(self):
        self.assertEqual(ifr_backend.fixed_digits("12.5"), (3, 1))
        self.assertEqual(ifr_backend.fixed_digits("0.05"), (2, 2))
        self.assertEqual(ifr_backend.fixed_digits("100"), (3, 0))


if __name__ == "__main__":
    unittest.main()
