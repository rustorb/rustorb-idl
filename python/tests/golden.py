"""The golden test cases: what tools/update-golden.py writes to tests/golden/
and what test_golden.py compares with it.

Each case runs rustorb-idl on one IDL file of tests/idl/ into
tests/golden/<directory>/. The cases of one directory must not write the
same files.
"""

import os
import shutil
import tempfile

from _paths import GOLDEN, TEST_IDL

#: (directory, options, IDL file relative to tests/idl/)
CASES = [
    ("rust", ["-brust"], "RustMapping.idl"),
    ("rust", ["-brust", "-Wbdds_only"], "DdsMapping.idl"),
    ("rust", ["-brust", "-Wbdds"], "DdsCorba.idl"),
    ("rust", ["-brust", "-Wbdds_only", "-Wbxtypes"], "DdsXTypes.idl"),
    ("rust", ["-brust", "-Wbdds_only", "-Wbxtypes"], "DdsService.idl"),
    ("rust", ["-brust", "-Wbdds_only", "-Wbxtypes"], "DdsRecursive.idl"),
    ("rust", ["-brust"], "CosNaming.idl"),
    ("python", ["-bpython"], "Mapping.idl"),
    ("python", ["-bpython"], "CosNaming.idl"),
    ("python", ["-bpython", "-Wbdds_only"], "DdsXTypes.idl"),
    ("python", ["-bpython", "-Wbdds_only"], "DdsMapping.idl"),
    ("python", ["-bpython", "-Wbdds_only"], "DdsRecursive.idl"),
    ("c++11", ["-bc++11"], "cpp/CxxMapping.idl"),
    ("c++11", ["-bc++11"], "CosNaming.idl"),
    ("c++11", ["-bc++11", "-Wbdds_only"], "DdsMapping.idl"),
    ("c++11", ["-bc++11", "-Wbdds_only"], "DdsRecursive.idl"),
    ("c++11", ["-bc++11", "-Wbdds"], "DdsCorba.idl"),
    ("java", ["-bjava"], "cpp/CxxMapping.idl"),
    ("java", ["-bjava"], "CosNaming.idl"),
    ("java", ["-bjava", "-Wbdds_only"], "DdsMapping.idl"),
    ("java", ["-bjava", "-Wbdds_only"], "DdsRecursive.idl"),
    ("java", ["-bjava", "-Wbdds"], "DdsCorba.idl"),
    ("python", ["-bpython", "-Wbami"], "Ami.idl"),
    ("c++11", ["-bc++11", "-Wbami"], "Ami.idl"),
    ("java", ["-bjava", "-Wbami"], "Ami.idl"),
    ("csharp", ["-bcsharp"], "cpp/CxxMapping.idl"),
    ("csharp", ["-bcsharp"], "CosNaming.idl"),
    ("csharp", ["-bcsharp", "-Wbdotnet_naming", "-Wboperations"], "interop/InteropTest.idl"),
    ("csharp", ["-bcsharp", "-Wbdds_only"], "DdsMapping.idl"),
    ("csharp", ["-bcsharp", "-Wbdds"], "DdsCorba.idl"),
    ("c", ["-bc"], "cpp/CxxMapping.idl"),
    ("c", ["-bc"], "CosNaming.idl"),
    ("c", ["-bc"], "interop/InteropTest.idl"),
    ("cxx", ["-bcxx"], "ClassicMapping.idl"),
    ("cxx", ["-bcxx"], "CosNaming.idl"),
    ("cxx", ["-bcxx"], "interop/InteropTest.idl"),
    ("ruby", ["-bruby"], "cpp/CxxMapping.idl"),
    ("ruby", ["-bruby"], "CosNaming.idl"),
    ("ruby", ["-bruby"], "interop/InteropTest.idl"),
    ("ruby", ["-bruby", "-Wbdds_only"], "DdsMapping.idl"),
    ("ruby", ["-bruby", "-Wbdds"], "DdsCorba.idl"),
    ("ifr", ["-bifr"], "IfrMapping.idl"),
    ("ifr", ["-bifr"], "CosNaming.idl"),
    ("ifr", ["-bifr"], "interop/InteropTest.idl"),
    ("ifr", ["-bifr"], "interop/ValueTest.idl"),
    # rustorb-ifr2idl -o on the -bifr output, into ifr2idl/<IDL name>/.
    ("ifr2idl", ["-o"], "IfrMapping.idl"),
    ("ifr2idl", ["-o"], "Ifr2Idl.idl"),
]


def generate(directory, outdir):
    """Runs the cases of one directory into outdir."""
    from rustorb_idl import cli, ifr2idl

    for d, options, idl in CASES:
        if d != directory:
            continue
        path = os.path.join(TEST_IDL, idl)
        if d == "ifr2idl":
            stem = os.path.splitext(os.path.basename(idl))[0]
            tmp = temp_dir()
            try:
                if cli.main(["-bifr", "-I", os.path.dirname(path), "-C", tmp, path]) != 0:
                    raise RuntimeError("rustorb-idl -bifr %s failed" % path)
                data = os.path.join(tmp, stem + ".ifr.json")
                if ifr2idl.main([data] + list(options) + [os.path.join(outdir, stem)]) != 0:
                    raise RuntimeError("rustorb-ifr2idl %s failed" % data)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            continue
        argv = list(options) + ["-I", os.path.dirname(path), "-C", outdir, path]
        if cli.main(argv) != 0:
            raise RuntimeError("rustorb-idl %s failed" % " ".join(argv))


def directories():
    return sorted({d for d, _, _ in CASES})


def files(root):
    """The files under root, as paths relative to it."""
    out = []
    for dirpath, _, names in os.walk(root):
        for n in names:
            if n.endswith(".pyc") or "__pycache__" in dirpath:
                continue
            out.append(os.path.relpath(os.path.join(dirpath, n), root))
    return sorted(out)


def expected_dir(directory):
    return os.path.join(GOLDEN, directory)


def temp_dir():
    return tempfile.mkdtemp(prefix="rustorb-idl-golden-")
