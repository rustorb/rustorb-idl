"""Command line: ``rustorb-idl -bBACKEND [options] FILE.idl...``.

The options follow omniidl where they mean the same thing:

  -bpython          Python stubs and skeletons (standard Python mapping)
  -bc++11           C++ stubs and skeletons (IDL to C++11 mapping); also
                    -bcxx11
  -bcxx             C++ stubs and skeletons (classic OMG IDL to C++ mapping
                    1.3: _var / _ptr types, FooRC.h and FooRC.cc), on
                    rustorb's classic C++ runtime (<rustorb/classic/CORBA.h>)
  -bjava            Java stubs and skeletons (IDL to Java mapping)
  -brust            Rust stubs and skeletons (docs/rust-mapping.md)
  -bcsharp          C# stubs and skeletons (IDL4 to C# mapping), for
                    rustorb's .NET binding (Rustorb.Corba)
  -bc               C stubs and skeletons (OMG C mapping), for rustorb's C
                    binding (librustorb_c)
  -bruby            Ruby stubs and skeletons (OMG Ruby mapping, FooC.rb and
                    FooS.rb), for rustorb's Ruby binding (the rustorb gem)
  -bifr             an IFR data file, Foo.ifr.json: the definitions of the
                    file and the files it includes, for rustorb's Interface
                    Repository (rustorb-ifr; rustorb's
                    docs/interface-repository.md)
  -I DIR            look for #include files in DIR
  -D NAME[=VALUE]   define a preprocessor macro
  -C DIR            write the output under DIR (default: the current directory)
  -Wbglobal=NAME    the module for definitions outside modules (_GlobalIDL)
  -Wbpackage=PKG    put the Python modules in the package PKG (python), or
                    every Java package under PKG (java)
  -Wbno_stubs       do not write the .pyi type stubs (python)
  -Wbidlj_names     name identifiers that end with Helper, Holder or Package
                    as the JDK's idlj does, with a leading _ (module
                    SDOPackage is the package _SDOPackage), for code written
                    against idlj's classes (java)
  -Wbami            also write the implied IDL of callback AMI: an
                    AMI_<I>Handler interface for each interface (python,
                    c++11, java, csharp, c, ruby; rustorb's docs/ami.md)
  -Wbh=SUFFIX       the header suffix (c++11, default .hh)
  -Wbs=SUFFIX       the source suffix (c++11, default .cc)
  -Wbextern=MODULE=PATH
                    refer to the definitions of the IDL module MODULE under
                    the Rust path PATH instead of writing them (rust)
  -Wbcore=PATH      the path of rustorb-core (rust, default ::rustorb_core)
  -Wbno_rustfmt     do not pass the output through rustfmt (rust)
  -Wbshared_octets  map sequence<octet> (unbounded) to rustorb-core's
                    shared Octets instead of Vec<u8>: a large one is
                    received and sent without being copied (rust; needs
                    rustorb-core 0.8; not with -Wbdds or -Wbdds_only)
  -Wbdotnet_naming  the .NET naming scheme of IDL4 to C# 7.1.1.2 (PascalCase
                    types and members, I prefix on interfaces) instead of the
                    IDL naming scheme (csharp)
  -Wboperations     also write an operation table for each interface,
                    <Name>Helper.operations() (names, parameter modes,
                    TypeCodes, user exceptions, and how to read, write and
                    call them; rustorb's Rustorb.Operation), for code that
                    carries requests without stubs and skeletons (csharp)
  -Wbdds            also write the DDS type support of structs, unions, enums
                    and bitmasks (rust: uses rustorb-typesupport; python:
                    Foo_dds.py, for the rustorb_dds package; c++11:
                    Foo_dds.hh, for rustorb-dds's C++ binding; java: a
                    class <Name>Codec per type, for rustorb-dds's Java
                    binding; csharp: Foo_dds.cs, a class <Name>Codec per
                    type, for rustorb-dds's .NET binding Rustorb.Dds; ruby:
                    Foo_dds.rb, _dds_type on each type, for rustorb-dds's
                    gem)
  -Wbdds_only       write the DDS type support only, without the CORBA code
                    (rust, python, c++11, java, csharp, ruby); @optional, @external, @value, int8
                    and bitmask can then be used
  -Wbtypesupport=PATH
                    the path of rustorb-typesupport (rust, default
                    ::rustorb_typesupport)
  -Wbxtypes[=PATH]  with -Wbdds or -Wbdds_only, also describe the types for
                    DDS-XTypes (TypeObject), with rustorb-xtypes at PATH
                    (rust, default ::rustorb_xtypes)
  -Wbrustorb_dds=PATH
                    the path of rustorb-dds, for the DDS services
                    (@DDSService interfaces, DDS-RPC) of -Wbdds_only
                    (rust, default ::rustorb_dds)
  -Wbextensibility=KIND
                    the extensibility of types without @final, @appendable
                    or @mutable: final, appendable (the default) or mutable
                    (rust, python, c++11, java, csharp, ruby; DDS)

The standard IDL files that come with rustorb-idl (CosNaming.idl, Messaging.idl, dds_rpc.idl,
InterfaceRepository.idl) are in the
directory `rustorb-idl --idl-dir` prints, which is also searched for
#include files after the -I directories.
"""

import argparse
import os
import sys

from . import __version__
from . import c_backend
from . import classic_backend
from . import csharp_backend
from . import cxx_backend
from . import cxx_dds
from . import java_dds
from . import csharp_dds
from . import frontend
from . import ifr_backend
from . import java_backend
from . import python_backend
from . import python_dds
from . import ruby_backend
from . import ruby_dds
from . import rust_backend


IDL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "idl")


def parse_args(argv):
    ap = argparse.ArgumentParser(
        prog="rustorb-idl",
        description="Generate code for rustorb from IDL files.",
        epilog=__doc__.split("\n\n", 1)[1],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=True,
    )
    ap.add_argument(
        "-b", dest="backend", required=True, metavar="BACKEND", help="the backend: python, c++11, cxx, java, rust, csharp, c, ruby or ifr"
    )
    ap.add_argument("-I", dest="include", action="append", default=[], metavar="DIR")
    ap.add_argument("-D", dest="define", action="append", default=[], metavar="NAME[=VALUE]")
    ap.add_argument("-C", dest="outdir", default=".", metavar="DIR")
    ap.add_argument("-W", dest="backend_options", action="append", default=[], metavar="bOPTION")
    ap.add_argument("--encoding", default=None, help="character encoding of the IDL files")
    ap.add_argument("--version", action="version", version="rustorb-idl " + __version__)
    ap.add_argument(
        "--idl-dir",
        action="store_true",
        help="print the directory of the standard IDL files (CosNaming.idl, Messaging.idl, dds_rpc.idl, InterfaceRepository.idl) and exit",
    )
    ap.add_argument("files", nargs="+", metavar="FILE.idl")
    return ap.parse_args(argv)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--idl-dir" in argv:
        print(IDL_DIR)
        return 0
    args = parse_args(argv)
    if args.backend == "python":
        backend, options = python_backend, python_backend.Options()
    elif args.backend in ("c++11", "cxx11"):
        backend, options = cxx_backend, cxx_backend.Options()
    elif args.backend == "cxx":
        backend, options = classic_backend, classic_backend.Options()
    elif args.backend == "java":
        backend, options = java_backend, java_backend.Options()
    elif args.backend == "rust":
        backend, options = rust_backend, rust_backend.Options()
    elif args.backend in ("csharp", "cs"):
        backend, options = csharp_backend, csharp_backend.Options()
    elif args.backend == "c":
        backend, options = c_backend, c_backend.Options()
    elif args.backend in ("ruby", "rb"):
        backend, options = ruby_backend, ruby_backend.Options()
    elif args.backend == "ifr":
        backend, options = ifr_backend, ifr_backend.Options()
    else:
        sys.stderr.write(
            "rustorb-idl: unknown backend %r (python, c++11, cxx, java, rust, csharp, c, ruby and ifr are available)\n" % args.backend
        )
        return 2
    ami = False
    for opt in args.backend_options:
        if opt == "bami":
            if backend is rust_backend:
                sys.stderr.write("rustorb-idl: -Wbami is not for rust: use the op_async methods of the stubs\n")
                return 2
            if backend is ifr_backend:
                sys.stderr.write("rustorb-idl: -Wbami is not for ifr\n")
                return 2
            ami = True
        elif backend is python_backend and opt.startswith("bglobal="):
            options.global_module = opt[len("bglobal=") :]
        elif backend is python_backend and opt.startswith("bpackage="):
            options.package = opt[len("bpackage=") :].strip(".")
        elif backend is java_backend and opt.startswith("bpackage="):
            options.package = opt[len("bpackage=") :].strip(".")
        elif backend is java_backend and opt == "bidlj_names":
            options.idlj_names = True
        elif backend is python_backend and opt == "bno_stubs":
            options.stubs = False
        elif backend is classic_backend and opt.startswith("bh="):
            options.header_suffix = opt[len("bh=") :]
        elif backend is classic_backend and opt.startswith("bs="):
            options.source_suffix = opt[len("bs=") :]
        elif backend is cxx_backend and opt.startswith("bh="):
            options.header_suffix = opt[len("bh=") :]
        elif backend is cxx_backend and opt.startswith("bs="):
            options.source_suffix = opt[len("bs=") :]
        elif backend is rust_backend and opt.startswith("bextern="):
            module, sep, path = opt[len("bextern=") :].partition("=")
            if not sep or not module or not path:
                sys.stderr.write("rustorb-idl: -Wbextern needs MODULE=PATH\n")
                return 2
            if not path.startswith(("::", "crate::", "super::", "self::")):
                path = "::" + path
            options.externs[module] = path
        elif backend is rust_backend and opt.startswith("brustorb_dds="):
            options.rustorb_dds = opt[len("brustorb_dds=") :]
        elif backend is rust_backend and opt.startswith("bcore="):
            options.core = opt[len("bcore=") :]
        elif backend is csharp_backend and opt == "bdotnet_naming":
            options.dotnet_naming = True
        elif backend is csharp_backend and opt == "boperations":
            options.operations = True
        elif backend is rust_backend and opt == "bno_rustfmt":
            options.rustfmt = False
        elif backend is rust_backend and opt == "bshared_octets":
            options.shared_octets = True
        elif backend in (rust_backend, python_backend, cxx_backend, java_backend, csharp_backend, ruby_backend) and opt == "bdds":
            options.dds = True
        elif backend in (rust_backend, python_backend, cxx_backend, java_backend, csharp_backend, ruby_backend) and opt == "bdds_only":
            options.dds_only = True
        elif backend is rust_backend and opt == "bxtypes":
            options.xtypes = "::rustorb_xtypes"
        elif backend is rust_backend and opt.startswith("bxtypes="):
            options.xtypes = opt[len("bxtypes=") :]
        elif backend is rust_backend and opt.startswith("btypesupport="):
            options.typesupport = opt[len("btypesupport=") :]
        elif backend in (rust_backend, python_backend, cxx_backend, java_backend, csharp_backend, ruby_backend) and opt.startswith(
            "bextensibility="
        ):
            kind = opt[len("bextensibility=") :].lower()
            if kind not in frontend.EXTENSIBILITY_KINDS:
                sys.stderr.write("rustorb-idl: -Wbextensibility needs final, appendable or mutable\n")
                return 2
            options.extensibility = kind
        else:
            sys.stderr.write("rustorb-idl: unknown option -W%s\n" % opt)
            return 2
    if backend is rust_backend and options.shared_octets and (options.dds or options.dds_only):
        sys.stderr.write("rustorb-idl: -Wbshared_octets is not for -Wbdds or -Wbdds_only\n")
        return 2
    if backend is rust_backend and options.xtypes and not (options.dds or options.dds_only):
        sys.stderr.write("rustorb-idl: -Wbxtypes needs -Wbdds or -Wbdds_only\n")
        return 2
    defines = {}
    for d in args.define:
        name, _, value = d.partition("=")
        defines[name] = value or "1"
    status = 0
    for path in args.files:
        try:
            giop = not (
                backend in (rust_backend, python_backend, cxx_backend, java_backend, csharp_backend, ruby_backend) and options.dds_only
            )
            rpc = backend is rust_backend and options.dds_only
            spec = frontend.load(
                path, args.include + [IDL_DIR], defines, args.encoding, giop=giop, ami=ami, rpc=rpc
            )
            if backend is python_backend and (options.dds or options.dds_only):
                os.makedirs(args.outdir, exist_ok=True)
                python_dds.write_outputs(spec, args.outdir, options.package, options.extensibility)
                if options.dds_only:
                    continue
            if backend is cxx_backend and (options.dds or options.dds_only):
                cxx_dds.write_outputs(spec, args.outdir, options)
                if options.dds_only:
                    continue
            if backend is java_backend:
                java_backend.set_idlj_names(options.idlj_names)
            if backend is java_backend and (options.dds or options.dds_only):
                java_dds.write_outputs(spec, args.outdir, options)
                if options.dds_only:
                    continue
            if backend is csharp_backend and (options.dds or options.dds_only):
                csharp_dds.write_outputs(spec, args.outdir, options)
                if options.dds_only:
                    continue
            if backend is ruby_backend and (options.dds or options.dds_only):
                ruby_dds.write_outputs(spec, args.outdir, options)
                if options.dds_only:
                    continue
            if backend is python_backend:
                generator = python_backend.PythonBackend(spec, options)
            elif backend is java_backend:
                generator = java_backend.JavaBackend(spec, options)
            elif backend is rust_backend:
                generator = rust_backend.RustBackend(spec, options)
            elif backend is csharp_backend:
                generator = csharp_backend.CSharpBackend(spec, options)
            elif backend is c_backend:
                generator = c_backend.CBackend(spec, options)
            elif backend is ruby_backend:
                generator = ruby_backend.RubyBackend(spec, options)
            elif backend is classic_backend:
                generator = classic_backend.ClassicBackend(spec, options)
            elif backend is ifr_backend:
                generator = ifr_backend.IfrBackend(spec, options)
            else:
                generator = cxx_backend.CxxBackend(spec, options)
            os.makedirs(args.outdir, exist_ok=True)
            backend.write_outputs(generator, args.outdir)
        except frontend.GeneratorError as e:
            sys.stderr.write("rustorb-idl: %s\n" % e)
            status = 1
    return status


def main_exit():
    sys.exit(main())
