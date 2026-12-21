"""Recursive types and bitsets of the DDS backends (rustorb-idl#14), run
against rustorb-dds: the output for tests/idl/DdsRecursive.idl.

- Rust (``-brust -Wbdds_only -Wbxtypes``): compiled with rustorb-xtypes of
  the checkout of RUSTORB_DDS_SRC (needs cargo and crates.io); the types
  described are those built by hand with ``Type::forward`` and
  ``BitsetType``, samples go through DynamicData and back.
- Python (``-bpython -Wbdds_only``): needs the rustorb_dds package; the
  types are those declared by hand with its decorators.
- C++ (``-bc++11 -Wbdds_only``): needs RUSTORB_DDS_SRC with the C ABI
  library built (``cargo build -p rustorb-dds-ffi``) and a C++17 compiler.

Each language writes the same sample of ``M::Holder``; its XCDR2 payload
and the TypeObject hashes are the same in all of them.

Without them the tests are skipped.
"""

import contextlib
import importlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

from _paths import CODEGEN, TEST_IDL  # noqa: E402

if CODEGEN not in sys.path:
    sys.path.insert(0, CODEGEN)

from rustorb_idl import cli  # noqa: E402

try:
    import rustorb_dds
except ImportError:
    rustorb_dds = None

IDL = os.path.join(TEST_IDL, "DdsRecursive.idl")
OUT = tempfile.mkdtemp(prefix="rustorb-idl-dds-recursive-test-")
RUSTORB_DDS = os.environ.get("RUSTORB_DDS_SRC") or None
if RUSTORB_DDS:
    RUSTORB_DDS = os.path.abspath(RUSTORB_DDS)
CARGO = shutil.which("cargo")
CXX = os.environ.get("CXX") or shutil.which("g++") or shutil.which("clang++")

# The XCDR2 payload and the hashes of M::Holder, by the language that
# wrote them.
RESULTS = {}


def tearDownModule():
    shutil.rmtree(OUT, ignore_errors=True)


def generate(*options):
    outdir = tempfile.mkdtemp(dir=OUT)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        status = cli.main(list(options) + ["-C", outdir, IDL])
    if status != 0:
        raise AssertionError(err.getvalue())
    return outdir


def results(text):
    """``{"payload": hex, "hashes": "minimal complete"}`` of the lines
    ``payload <hex>`` and ``hashes <hex> <hex>`` of a program."""
    out = {}
    for line in text.splitlines():
        key, _, value = line.partition(" ")
        if key in ("payload", "hashes"):
            out[key] = value
    return out


def check_same(test, lang):
    """Compares the results of ``lang`` with those of the other languages
    run before."""
    mine = RESULTS[lang]
    for other, r in RESULTS.items():
        if other != lang:
            for key in set(mine) & set(r):
                test.assertEqual(mine[key], r[key], "%s of %s and %s" % (key, lang, other))


RUST_MAIN = r"""
#![allow(dead_code)]
mod generated {
    include!("dds_recursive.rs");
}
use generated::m;
use rustorb_cdr::{ByteOrder, Encoding};
use rustorb_typesupport::TopicType;
use rustorb_xtypes::dynamic::*;
use rustorb_xtypes::registry::TypeRegistry;
use rustorb_xtypes::type_object::TypeIdentifier;
use rustorb_xtypes::types::*;

fn long() -> Type {
    Type::Primitive(Primitive::Int32)
}

fn appendable(name: &str, members: Vec<StructMember>) -> Type {
    Type::from(StructType {
        name: name.into(),
        members,
        extensibility: Extensibility::Appendable,
        ..StructType::default()
    })
}

fn node() -> Type {
    let fwd = Type::forward("M::Node");
    let seq = Type::from(AliasType { name: "M::NodeSeq".into(), related: Type::sequence(fwd.clone()) });
    let node = appendable("M::Node", vec![StructMember::new("data", 0, long()), StructMember::new("children", 1, seq)]);
    fwd.define(node.clone()).unwrap();
    node
}

fn a_and_b() -> (Type, Type) {
    let fwd = Type::forward("M::A");
    let b = appendable("M::B", vec![StructMember::new("as", 0, Type::sequence(fwd.clone()))]);
    let a = appendable("M::A", vec![
        StructMember { key: true, ..StructMember::new("id", 0, long()) },
        StructMember::new("bs", 1, Type::sequence(b.clone())),
    ]);
    fwd.define(a.clone()).unwrap();
    (a, b)
}

fn flags() -> Type {
    let f = |name: &str, position, bitcount, holder| Bitfield { name: name.into(), position, bitcount, holder };
    Type::from(BitsetType {
        name: "M::Flags".into(),
        fields: vec![
            f("lo", 0, 2, Primitive::Byte),
            f("mode", 2, 3, Primitive::Byte),
            f("on", 5, 1, Primitive::Boolean),
            f("delta", 10, 5, Primitive::Int16),
            f("wide", 15, 12, Primitive::Int32),
        ],
    })
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn main() {
    let objects = |t: &Type| TypeObjects::new(t).unwrap();
    assert_eq!(objects(&<m::Node as DescribeType>::describe_type()), objects(&node()));
    let (a, b) = a_and_b();
    assert_eq!(objects(&<m::A as DescribeType>::describe_type()), objects(&a));
    assert_eq!(objects(&<m::B as DescribeType>::describe_type()), objects(&b));
    assert_eq!(<m::Flags as DescribeType>::describe_type(), flags());
    // Described first from another thread, by another type of the group.
    std::thread::spawn(move || objects(&<m::B as DescribeType>::describe_type())).join().unwrap();

    let f = m::Flags { lo: 3, mode: 5, on: true, delta: -3, wide: -1000 };
    let bits = 3u32 | 5 << 2 | 1 << 5 | ((-3i32 as u32) & 0x1f) << 10 | ((-1000i32 as u32) & 0xfff) << 15;
    assert_eq!(f.to_bits(), bits);
    assert_eq!(m::Flags::from_bits(bits), f);
    let leaf = |data| m::Node { data, children: vec![] };
    let h = m::Holder {
        k: 7,
        root: m::Node { data: 1, children: vec![leaf(2), m::Node { data: 3, children: vec![leaf(4)] }] },
        a: m::A { id: 1, bs: vec![m::B { r#as: vec![m::A { id: 2, bs: vec![] }] }] },
        u: m::U::Kids(vec![m::U::Leaf(5), m::U::Kids(vec![])]),
        f,
        b: m::Base { lo: 2 },
        fs: vec![f, m::Flags::default()],
    };
    // Through DynamicData, with the type described and the type made back
    // from its TypeObjects.
    let ty = <m::Holder as DescribeType>::describe_type();
    let objects = TypeObjects::new(&ty).unwrap();
    let mut registry = TypeRegistry::new();
    registry.add_type(&objects);
    let back = DynamicTypeBuilderFactory::create_type_w_type_identifier(objects.complete_id(), &registry).unwrap();
    for dt in [DynamicType::from(ty), back] {
        for (e, o) in [(Encoding::Xcdr1, ByteOrder::Little), (Encoding::Xcdr2, ByteOrder::Big), (Encoding::Xcdr2, ByteOrder::Little)] {
            let payload = h.to_payload(e, o).unwrap();
            let data = DynamicData::from_payload(&dt, &payload).unwrap();
            assert_eq!(data.to_payload(e, o).unwrap(), payload, "{e:?} {o:?}");
            assert_eq!(m::Holder::from_payload(&payload).unwrap(), h);
            assert_eq!(data.key_hash().unwrap(), h.key_hash().unwrap());
        }
    }
    let id = |i: &TypeIdentifier| match i {
        TypeIdentifier::Minimal(h) | TypeIdentifier::Complete(h) => hex(h),
        other => panic!("{other:?}"),
    };
    println!("payload {}", hex(&h.to_payload(Encoding::Xcdr2, ByteOrder::Little).unwrap()));
    println!("hashes {} {}", id(objects.minimal_id()), id(objects.complete_id()));
}
"""


def workspace_version(name):
    """The version of the crate ``name`` in rustorb-dds's workspace
    dependencies."""
    with open(os.path.join(RUSTORB_DDS, "Cargo.toml")) as f:
        m = re.search(r'^%s = "([^"]+)"' % re.escape(name), f.read(), re.M)
    return m.group(1)


@unittest.skipIf(not (RUSTORB_DDS and CARGO), "needs RUSTORB_DDS_SRC and cargo")
class RustTest(unittest.TestCase):
    def test_types_and_samples(self):
        gen = generate("-brust", "-Wbdds_only", "-Wbxtypes")
        crate = tempfile.mkdtemp(dir=OUT)
        os.makedirs(os.path.join(crate, "src"))
        shutil.copy(os.path.join(gen, "dds_recursive.rs"), os.path.join(crate, "src"))
        with open(os.path.join(crate, "src", "main.rs"), "w") as f:
            f.write(RUST_MAIN)
        with open(os.path.join(crate, "Cargo.toml"), "w") as f:
            f.write(textwrap.dedent("""\
                [package]
                name = "dds-recursive"
                version = "0.0.0"
                edition = "2024"
                publish = false

                [dependencies]
                rustorb-xtypes = { path = "%s" }
                rustorb-cdr = "%s"
                rustorb-typesupport = "%s"

                [workspace]
                """) % (
                os.path.join(RUSTORB_DDS, "crates", "rustorb-xtypes").replace("\\", "/"),
                workspace_version("rustorb-cdr"),
                workspace_version("rustorb-typesupport"),
            ))
        env = dict(os.environ, CARGO_TARGET_DIR=os.path.join(RUSTORB_DDS, "target", "rustorb-idl-test"))
        r = subprocess.run([CARGO, "run", "-q"], cwd=crate, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        RESULTS["rust"] = results(r.stdout)
        check_same(self, "rust")


@unittest.skipIf(rustorb_dds is None, "needs the rustorb_dds package")
class PythonTest(unittest.TestCase):
    def test_types_and_samples(self):
        gen = generate("-bpython", "-Wbdds_only")
        sys.path.insert(0, gen)
        try:
            g = importlib.import_module("DdsRecursive_dds").M
        finally:
            sys.path.remove(gen)
        dds = rustorb_dds

        # The same types by hand, under other names.
        @dds.struct("H::Node", extensibility="appendable")
        class Node:
            data: dds.int32
            children: dds.typedef("H::NodeSeq", dds.sequence("H::Node"))

        node = dds.type_of(Node).describe()
        self.assertEqual(repr(dds.type_of(g.Node).describe()), repr(node).replace("H::", "M::"))
        f = g.Flags(lo=3, mode=5, on=True, delta=-3, wide=-1000)
        desc = dds.type_of(g.Holder).describe()
        self.assertIn("bitset", repr(desc))
        h = g.Holder(
            k=7,
            root=g.Node(data=1, children=[g.Node(data=2, children=[]),
                                          g.Node(data=3, children=[g.Node(data=4, children=[])])]),
            a=g.A(id=1, bs=[g.B(_as=[g.A(id=2, bs=[])])]),
            u=g.U("kids", [g.U("leaf", 5), g.U("kids", [])]),
            f=f,
            b=g.Base(lo=2),
            fs=[f, g.Flags()],
        )
        minimal, complete = dds.type_of(g.Holder).type_hashes()
        RESULTS["python"] = {"hashes": "%s %s" % (minimal, complete)}
        self.assertEqual(h.fs[0].delta, -3)
        check_same(self, "python")


CXX_MAIN = r"""
#include "DdsRecursive_dds.hh"
#include <dds/dds.hpp>
#include <cstdio>
#include <stdexcept>

int main() {
  using C = rustorb::dds::codec<M::Holder>;
  M::Flags f{};
  f.lo = 3; f.mode = 5; f.on = true; f.delta = -3; f.wide = -1000;
  M::Base base{};
  base.lo = 2;
  M::U leaf;
  leaf.leaf(5);
  M::U empty;
  empty.kids({});
  M::U u;
  u.kids({leaf, empty});
  M::Holder h(7, M::Node(1, {M::Node(2, {}), M::Node(3, {M::Node(4, {})})}),
              M::A(1, {M::B({M::A(2, {})})}), u, f, base, {f, M::Flags{}});
  rdds_out* o = nullptr;
  rustorb::dds::detail::check(rdds_out_new(&o));
  C::write(o, h);
  uint8_t* d = nullptr;
  size_t n = 0;
  rustorb::dds::detail::check(rdds_type_serialize(C::type(), o, true, &d, &n));
  std::printf("payload ");
  for (size_t i = 0; i < n; i++) std::printf("%02x", d[i]);
  std::printf("\n");
  rdds_in* in = nullptr;
  rustorb::dds::detail::check(rdds_type_deserialize(C::type(), d, n, &in));
  M::Holder back;
  C::read(in, back);
  if (rdds_in_status(in) != 0 || !(back == h)) throw std::runtime_error("read back");
  rdds_bytes_free(d, n);
  rdds_out_release(o);
  uint8_t mn[14], cp[14];
  rustorb::dds::detail::check(rdds_type_hashes(C::type(), mn, cp));
  std::printf("hashes ");
  for (uint8_t x : mn) std::printf("%02x", x);
  std::printf(" ");
  for (uint8_t x : cp) std::printf("%02x", x);
  std::printf("\n");
  return 0;
}
"""


def ffi_library():
    """The directory of rustorb-dds's built C ABI library, if any."""
    if not RUSTORB_DDS:
        return None
    for profile in ("release", "debug"):
        d = os.path.join(RUSTORB_DDS, "target", profile)
        if any(os.path.exists(os.path.join(d, f))
               for f in ("librustorb_dds_ffi.so", "librustorb_dds_ffi.dylib")):
            return d
    return None


@unittest.skipIf(not (ffi_library() and CXX and os.name == "posix"),
                 "needs RUSTORB_DDS_SRC with rustorb-dds-ffi built and a C++ compiler")
class CxxTest(unittest.TestCase):
    def test_types_and_samples(self):
        gen = generate("-bc++11", "-Wbdds_only")
        src = os.path.join(gen, "main.cc")
        with open(src, "w") as f:
            f.write(CXX_MAIN)
        exe = os.path.join(gen, "main")
        lib = ffi_library()
        r = subprocess.run(
            [CXX, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", gen,
             "-I", os.path.join(RUSTORB_DDS, "cpp", "include"),
             "-I", os.path.join(RUSTORB_DDS, "crates", "rustorb-dds-ffi", "include"),
             src, "-L", lib, "-lrustorb_dds_ffi", "-Wl,-rpath," + lib, "-o", exe],
            capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([exe], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        RESULTS["c++"] = results(r.stdout)
        check_same(self, "c++")


if __name__ == "__main__":
    unittest.main()
