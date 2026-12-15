"""Tests of ``rustorb-ifr2idl``: IFR data files and Interface Repositories
written back as IDL.

- Round trip: IDL -> ``-bifr`` -> write-back -> ``-bifr`` gives the same
  definitions (the same data file for the golden IDL; for
  ``tests/idl/Ifr2Idl.idl``, whose definitions have to be put in another
  order, the same definitions).
- Several sources: merging, conflicts, ``--id`` / ``--module``.
- With ``RUSTORB_SRC`` (a rustorb checkout with ``python/build-native.sh``
  and ``cargo build -p rustorb-ifr --bin rustorb-ifr`` done), the same
  against a running rustorb-ifr.

Run from the repository root with idl_parser importable::

    PYTHONPATH=path/to/idl_parser python3 -m unittest discover -s python/tests
"""

import contextlib
import copy
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from _paths import GOLDEN, INTEROP_IDL, TEST_IDL, rustorb  # noqa: F401

from rustorb_idl import cli
from rustorb_idl import ifr2idl

IFR_GOLDEN = os.path.join(GOLDEN, "ifr")


def bifr(idl, outdir, include=()):
    argv = ["-bifr", "-C", outdir, "-I", os.path.dirname(idl)]
    for d in include:
        argv += ["-I", d]
    if cli.main(argv + [idl]) != 0:
        raise AssertionError("rustorb-idl -bifr failed for %s" % idl)
    return os.path.join(outdir, os.path.splitext(os.path.basename(idl))[0] + ".ifr.json")


def run(*argv):
    """``rustorb-ifr2idl argv``: (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = ifr2idl.main(list(argv))
    return status, out.getvalue(), err.getvalue()


def without_files(defs):
    out = []
    for d in defs:
        d = dict(d)
        d.pop("file", None)
        if "contents" in d:
            d["contents"] = without_files(d["contents"])
        out.append(d)
    return out


def definitions(path):
    with open(path, encoding="utf-8") as f:
        return without_files(json.load(f)["definitions"])


def model(*paths):
    return ifr2idl.Model([ifr2idl.load_file(p) for p in paths])


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rustorb-ifr2idl-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)

    def same_definitions(self, original, *written):
        """The data files ``written`` together have the definitions of
        ``original``, no more, no fewer, none different."""
        a = model(original)
        b = model(*written)
        self.assertEqual(b.conflicts, [])
        merged = model(original, *written)
        self.assertEqual([c.text() for c in merged.conflicts], [])
        self.assertEqual(sorted(a.by_id), sorted(b.by_id))

    def write(self, name, doc):
        path = self.path(name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        return path


class RoundTripTest(Temp):
    GOLDEN_FILES = ["IfrMapping", "CosNaming", "InteropTest", "ValueTest"]

    def single(self, data):
        idl = self.path("single", os.path.basename(data).replace(".ifr.json", ".idl"))
        status, _, err = run(data, "--single", idl)
        self.assertEqual(status, 0, err)
        return bifr(idl, self.path("single", "out"))

    def test_golden_data_files_come_back_the_same(self):
        for name in self.GOLDEN_FILES:
            with self.subTest(name=name):
                data = os.path.join(IFR_GOLDEN, name + ".ifr.json")
                back = self.single(data)
                self.assertEqual(definitions(back), definitions(data))

    def test_rearranged_definitions(self):
        data = bifr(os.path.join(TEST_IDL, "Ifr2Idl.idl"), self.path("in"))
        back = self.single(data)
        self.same_definitions(data, back)

    def test_one_file_per_module(self):
        for idl in (os.path.join(TEST_IDL, "IfrMapping.idl"), os.path.join(TEST_IDL, "Ifr2Idl.idl")):
            with self.subTest(idl=os.path.basename(idl)):
                shutil.rmtree(self.path("out"), ignore_errors=True)
                data = bifr(idl, self.path("in"))
                status, _, err = run(data, "-o", self.path("out"))
                self.assertEqual(status, 0, err)
                # Each file compiles on its own (it includes what it needs).
                written = []
                for name in sorted(os.listdir(self.path("out"))):
                    if name.endswith(".idl"):
                        written.append(bifr(self.path("out", name), self.path("out", "data")))
                self.same_definitions(data, *written)

    def test_files_of_modules(self):
        data = bifr(os.path.join(TEST_IDL, "Ifr2Idl.idl"), self.path("in"))
        run(data, "-o", self.path("out"))
        # Local and Other need each other's definitions: one file. Tree is
        # on its own; the interfaces outside modules are in _GlobalIDL.idl.
        self.assertEqual(
            sorted(os.listdir(self.path("out"))),
            ["Ids.idl", "Local.idl", "Peer.idl", "Tree.idl", "_GlobalIDL.idl"],
        )
        with open(self.path("out", "Local.idl")) as f:
            local = f.read()
        self.assertIn("module Other {", local)
        # Peer is needed only as an interface: declared, and included at
        # the end.
        self.assertIn("interface Remote;", local)
        self.assertTrue(local.rstrip().endswith('#include "Peer.idl"\n\n#endif // _IFR2IDL_Local_idl_'.rstrip()))
        with open(self.path("out", "Peer.idl")) as f:
            peer = f.read()
        self.assertIn('#include "Local.idl"', peer)

    def test_stdout(self):
        status, out, _ = run(os.path.join(IFR_GOLDEN, "CosNaming.ifr.json"))
        self.assertEqual(status, 0)
        self.assertIn('#pragma prefix "omg.org"\nmodule CosNaming {', out)

    def test_backend(self):
        status, _, err = run(os.path.join(IFR_GOLDEN, "InteropTest.ifr.json"), "-b", "python", "-C", self.path("py"))
        self.assertEqual(status, 0, err)
        self.assertIn("InteropTest_idl.py", os.listdir(self.path("py")))


class WriterTest(Temp):
    def idl(self, data, *options):
        status, out, err = run(data, *options)
        self.assertEqual(status, 0, err)
        return out

    def test_mapping(self):
        out = self.idl(os.path.join(IFR_GOLDEN, "IfrMapping.ifr.json"))
        for text in [
            "  #pragma ID TimedLong \"IDL:rustorb.org/IfrCommon/TimedLong:1.0\"",
            "  #pragma version Derived 2.1",
            "  const fixed C_FIXED = 12.50d;",
            "  const Color C_ENUM = GREEN;",
            "  typedef long Matrix[2][3];",
            "  typedef sequence<IfrCommon::Time, 4> Times4;",
            "    struct Payload {\n      long value;\n    } payload;\n    sequence<Node> children;",
            "    case RED:\n    case GREEN:\n      long rg;",
            "    default:\n      Times4 other;",
            "  exception Empty {};",
            "    attribute long counter getraises (Failed) setraises (Inner);",
            "    readonly attribute Names known raises (Failed);",
            "    void with_context() context (\"APP\", \"USER*\");",
            "  valuetype Point3 : truncatable Point, Printable supports Base {",
            "    factory create(in long x, in long y) raises (Failed);",
            "  valuetype NameBox Name8;",
            "  local interface Helper : Shape {",
        ]:
            self.assertIn(text, out)

    def test_literals_and_ids(self):
        data = bifr(os.path.join(TEST_IDL, "Ifr2Idl.idl"), self.path("in"))
        out = self.idl(data, "--module", "Ids")
        self.assertIn('const string TEXT = "tab\\there, quote \\", backslash \\\\ and \\xe9";', out)
        self.assertIn("const char QUOTE = '\\'';", out)
        self.assertIn('const wstring WIDE = L"\\xe9\\u3042";', out)
        self.assertIn("const double BIG = 1.0e+300;", out)
        self.assertIn('#pragma ID Custom "LOCAL:custom-struct"', out)
        self.assertIn("#pragma version Versioned 3.2", out)

    def test_relative_names_and_inheritance(self):
        # Inside Derived, Base's Names is visible as Names.
        doc = {
            "rustorb_ifr": 1,
            "definitions": [
                {"kind": "module", "name": "M", "id": "IDL:M:1.0", "version": "1.0", "contents": [
                    {"kind": "interface", "name": "Base", "id": "IDL:M/Base:1.0", "version": "1.0", "bases": [],
                     "contents": [{"kind": "alias", "name": "Names", "id": "IDL:M/Base/Names:1.0", "version": "1.0",
                                   "type": {"kind": "sequence", "bound": 0, "element": {"kind": "string"}}}]},
                    {"kind": "alias", "name": "Names", "id": "IDL:M/Names:1.0", "version": "1.0",
                     "type": {"kind": "long"}},
                    {"kind": "interface", "name": "Derived", "id": "IDL:M/Derived:1.0", "version": "1.0",
                     "bases": ["IDL:M/Base:1.0"], "contents": [
                         {"kind": "operation", "name": "a", "id": "IDL:M/Derived/a:1.0", "version": "1.0",
                          "result": {"ref": "IDL:M/Base/Names:1.0"}, "mode": "normal", "params": [],
                          "exceptions": [], "contexts": []},
                         {"kind": "operation", "name": "b", "id": "IDL:M/Derived/b:1.0", "version": "1.0",
                          "result": {"ref": "IDL:M/Names:1.0"}, "mode": "normal", "params": [],
                          "exceptions": [], "contexts": []}]},
                ]},
            ],
        }
        out = self.idl(self.write("inherit.ifr.json", doc))
        self.assertIn("    Names a();", out)
        # M::Names is hidden by the inherited Names inside Derived.
        self.assertIn("    M::Names b();", out)

    def test_unknown_format(self):
        path = self.write("v9.ifr.json", {"rustorb_ifr": 9, "definitions": []})
        status, _, err = run(path)
        self.assertEqual(status, 1)
        self.assertIn("format 9", err)

    def test_nan_has_no_literal(self):
        doc = {"rustorb_ifr": 1, "definitions": [
            {"kind": "constant", "name": "N", "id": "IDL:N:1.0", "version": "1.0",
             "type": {"kind": "double"}, "value": "NaN"}]}
        status, _, err = run(self.write("nan.ifr.json", doc))
        self.assertEqual(status, 1)
        self.assertIn("NaN has no IDL literal", err)

    def test_missing_reference(self):
        doc = {"rustorb_ifr": 1, "definitions": [
            {"kind": "alias", "name": "A", "id": "IDL:A:1.0", "version": "1.0", "type": {"ref": "IDL:Gone:1.0"}}]}
        status, _, err = run(self.write("gone.ifr.json", doc))
        self.assertEqual(status, 1)
        self.assertIn("no definition of IDL:Gone:1.0", err)

    def test_options_that_do_not_go_together(self):
        with contextlib.redirect_stderr(io.StringIO()):
            status, _, _ = run(os.path.join(IFR_GOLDEN, "CosNaming.ifr.json"), "-o", self.tmp, "--single", "x.idl")
        self.assertEqual(status, 2)


class MergeTest(Temp):
    def changed(self, name, change):
        with open(os.path.join(IFR_GOLDEN, "IfrMapping.ifr.json"), encoding="utf-8") as f:
            doc = json.load(f)
        module = [d for d in doc["definitions"] if d["name"] == "IfrMapping"][0]
        change({d["name"]: d for d in module["contents"]})
        return self.write(name, doc)

    def test_same_definitions_merge(self):
        a = os.path.join(IFR_GOLDEN, "IfrMapping.ifr.json")
        b = self.changed("b.ifr.json", lambda d: d["Failed"].pop("file"))
        status, out, err = run(a, b, os.path.join(IFR_GOLDEN, "CosNaming.ifr.json"))
        self.assertEqual(status, 0, err)
        self.assertEqual(out.count("exception Failed {"), 1)
        self.assertIn("module CosNaming {", out)

    def test_order_of_contents_is_not_a_conflict(self):
        b = self.changed("b.ifr.json", lambda d: d["Base"]["contents"].reverse())
        status, _, err = run(os.path.join(IFR_GOLDEN, "IfrMapping.ifr.json"), b)
        self.assertEqual(status, 0, err)

    def test_different_definition(self):
        def change(d):
            d["Failed"]["members"][1]["type"] = {"kind": "short"}
            d["Base"]["contents"][3]["params"][0]["mode"] = "inout"

        b = self.changed("hostB.ifr.json", change)
        status, out, err = run(os.path.join(IFR_GOLDEN, "IfrMapping.ifr.json"), b)
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("conflict: IDL:rustorb.org/IfrMapping/Failed:1.0 (IfrMapping::Failed)", err)
        self.assertIn('members[code].type.kind: "long" in', err)
        self.assertIn('"short" in %s' % b, err)
        self.assertIn("conflict: IDL:rustorb.org/IfrMapping/Base:1.0", err)
        self.assertIn('op.params[a].mode: "in" in', err)
        self.assertIn("2 conflict(s); no IDL written", err)

    def test_same_name_different_id(self):
        b = self.changed("b.ifr.json", lambda d: d["Color"].update(id="IDL:rustorb.org/IfrMapping/Color:1.1"))
        status, _, err = run(os.path.join(IFR_GOLDEN, "IfrMapping.ifr.json"), b, "-o", self.path("out"))
        self.assertEqual(status, 1)
        self.assertIn(
            "IfrMapping::Color is IDL:rustorb.org/IfrMapping/Color:1.0 in %s but "
            "IDL:rustorb.org/IfrMapping/Color:1.1 in %s" % (os.path.join(IFR_GOLDEN, "IfrMapping.ifr.json"), b),
            err,
        )
        self.assertFalse(os.path.exists(self.path("out")))

    def test_definition_of_one_source_only(self):
        with open(os.path.join(IFR_GOLDEN, "IfrMapping.ifr.json"), encoding="utf-8") as f:
            doc = json.load(f)
        module = [d for d in doc["definitions"] if d["name"] == "IfrMapping"][0]
        module["contents"].append({"kind": "alias", "name": "Extra", "id": "IDL:rustorb.org/IfrMapping/Extra:1.0",
                                   "version": "1.0", "type": {"ref": "IDL:rustorb.org/IfrMapping/Color:1.0"}})
        b = self.write("b.ifr.json", doc)
        status, out, err = run(os.path.join(IFR_GOLDEN, "IfrMapping.ifr.json"), b)
        self.assertEqual(status, 0, err)
        self.assertIn("  typedef Color Extra;", out)


class FilterTest(Temp):
    DATA = os.path.join(IFR_GOLDEN, "IfrMapping.ifr.json")

    def test_id_with_what_it_needs(self):
        status, out, err = run(self.DATA, "--id", "IDL:rustorb.org/IfrMapping/Derived:2.1")
        self.assertEqual(status, 0, err)
        for name in ("interface Derived", "interface Base", "abstract interface Shape", "exception Failed",
                     "typedef long Matrix"):
            self.assertIn(name, out)
        for name in ("union ByColor", "valuetype Point", "CosNaming", "GLOBAL_LIMIT", "IfrCommon"):
            self.assertNotIn(name, out)

    def test_id_of_a_nested_definition(self):
        status, out, err = run(self.DATA, "--id", "IDL:rustorb.org/IfrMapping/Base/Names:1.0")
        self.assertEqual(status, 0, err)
        self.assertIn("interface Base {", out)

    def test_module(self):
        status, out, err = run(self.DATA, "--module", "IfrCommon")
        self.assertEqual(status, 0, err)
        self.assertIn("struct TimedLong", out)
        self.assertNotIn("module IfrMapping", out)

    def test_unknown(self):
        status, _, err = run(self.DATA, "--id", "IDL:Nope:1.0")
        self.assertEqual(status, 1)
        self.assertIn("no definition of IDL:Nope:1.0", err)
        status, _, err = run(self.DATA, "--module", "Nope")
        self.assertEqual(status, 1)
        self.assertIn("no module Nope", err)


# ---------------------------------------------------------------------------
# Against a running rustorb-ifr

RUNTIME = rustorb("python")
IFR_BIN = rustorb("target", "debug", "rustorb-ifr" + (".exe" if os.name == "nt" else ""))


def repository_missing():
    if RUNTIME is None:
        return "needs RUSTORB_SRC"
    if not os.path.exists(IFR_BIN):
        return "needs rustorb-ifr (cargo build -p rustorb-ifr --bin rustorb-ifr in RUSTORB_SRC)"
    if not os.path.exists(os.path.join(RUNTIME, "rustorb", "ir_idl.py")):
        return "the rustorb checkout has no IFR stubs"
    native = [n for n in os.listdir(os.path.join(RUNTIME, "rustorb")) if n.startswith("_native.") and not n.endswith(".pyi")]
    if not native:
        return "needs the native module of rustorb (python/build-native.sh in RUSTORB_SRC)"
    return None


@unittest.skipIf(repository_missing(), repository_missing())
class RepositoryTest(Temp):
    @classmethod
    def setUpClass(cls):
        if RUNTIME not in sys.path:
            sys.path.insert(0, RUNTIME)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        cls.daemon = subprocess.Popen(
            [IFR_BIN, "-start", str(cls.port), "-load-dir", IFR_GOLDEN,
             "-ORBendPoint", "giop:tcp:127.0.0.1:%d" % cls.port, "-ignoreport"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, universal_newlines=True,
        )
        for _ in range(200):
            if cls.daemon.poll() is not None:
                raise AssertionError("rustorb-ifr exited: %s" % cls.daemon.stderr.read())
            try:
                socket.create_connection(("127.0.0.1", cls.port), 0.1).close()
                break
            except OSError:
                time.sleep(0.05)
        cls.url = "corbaloc::127.0.0.1:%d/InterfaceRepository" % cls.port

    @classmethod
    def tearDownClass(cls):
        cls.daemon.terminate()
        cls.daemon.wait()
        cls.daemon.stderr.close()

    def golden_files(self):
        return sorted(os.path.join(IFR_GOLDEN, n) for n in os.listdir(IFR_GOLDEN))

    def test_reads_what_the_files_have(self):
        remote = ifr2idl.Model(ifr2idl.load_sources([self.url]))
        local = model(*self.golden_files())
        self.assertEqual(remote.conflicts, [])
        self.assertEqual(sorted(remote.by_id), sorted(local.by_id))
        for rid, (norm, _, _) in local.by_id.items():
            self.assertEqual(remote.by_id[rid][0], norm, rid)

    def test_same_idl_as_from_the_files(self):
        status, from_files, err = run(*self.golden_files())
        self.assertEqual(status, 0, err)
        status, from_repository, err = run(self.url)
        self.assertEqual(status, 0, err)
        body = lambda text: text.split("of the original IDL are not in an Interface Repository.\n", 1)[1]  # noqa: E731
        self.assertEqual(body(from_repository), body(from_files))

    def test_repository_and_file_conflict(self):
        with open(os.path.join(IFR_GOLDEN, "CosNaming.ifr.json"), encoding="utf-8") as f:
            doc = json.load(f)
        changed = copy.deepcopy(doc)
        module = changed["definitions"][0]
        istring = [d for d in module["contents"] if d["name"] == "Istring"][0]
        istring["type"] = {"kind": "wstring"}
        path = self.write("CosNaming.ifr.json", changed)
        status, _, err = run(self.url, path)
        self.assertEqual(status, 1)
        self.assertIn("conflict: IDL:omg.org/CosNaming/Istring:1.0", err)
        self.assertIn("between %s and %s" % (self.url, path), err)

    def test_not_a_repository(self):
        status, _, err = run("corbaloc::127.0.0.1:%d/NoSuchKey" % self.port)
        self.assertEqual(status, 1)
        self.assertIn("NoSuchKey", err)


if __name__ == "__main__":
    unittest.main()
