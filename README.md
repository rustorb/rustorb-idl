# rustorb-idl

IDLパースとコード生成器

The IDL compiler of [rustorb](https://github.com/rustorb/rustorb) (CORBA) and
[rustorb-dds](https://github.com/rustorb/rustorb-dds) (DDS). It reads IDL with
[idl_parser](https://github.com/sugarsweetrobotics/idl_parser) and writes
code for Rust (`-brust`, with the DDS type support of `-Wbdds` /
`-Wbdds_only`), Python (`-bpython`, with the DDS types for rustorb-dds's
`rustorb_dds` package of `-Wbdds` / `-Wbdds_only`), C++11 (`-bc++11`, with
the DDS types for rustorb-dds's C++ binding of `-Wbdds` / `-Wbdds_only`), classic C++
(`-bcxx`, the OMG IDL to C++ mapping 1.3 with `_var` / `_ptr` types, as
OpenRTM-aist uses it, for rustorb's `<rustorb/classic/CORBA.h>`; writes
`<name>RC.h` / `<name>RC.cc`) and
Java (`-bjava`, with the DDS types for rustorb-dds's Java binding of
`-Wbdds` / `-Wbdds_only`) and C# (`-bcsharp`, the IDL4 to C# mapping for
rustorb's .NET binding; `-Wbdotnet_naming` for the .NET naming scheme;
`-Wboperations` for an operation table per interface; with
the DDS types for rustorb-dds's .NET binding of `-Wbdds` / `-Wbdds_only`), C
(`-bc`, the OMG C Language Mapping for rustorb's C binding, librustorb_c) and Ruby (`-bruby`, the OMG Ruby Language Mapping for rustorb's Ruby binding, the `rustorb` gem, with the DDS types for rustorb-dds's Ruby binding of `-Wbdds` / `-Wbdds_only`). With `-brust -Wbdds_only -Wbxtypes`, the
`@DDSService` interfaces get clients and servers of DDS-RPC for rustorb-dds
([docs/dds-rpc.md](docs/dds-rpc.md)). `-bifr` writes no code but an IFR data
file, `Foo.ifr.json`, that rustorb's Interface Repository (rustorb-ifr) loads;
its format is in rustorb's
[docs/interface-repository.md](https://github.com/rustorb/rustorb/blob/main/docs/interface-repository.md).
The second command of the package, `rustorb-ifr2idl`, goes the other way:
it reads Interface Repositories (or IFR data files) and writes IDL,
merging several hosts and stopping on definitions that differ
([docs/ifr2idl.md](docs/ifr2idl.md)).

| Directory | Package | Published as |
| --- | --- | --- |
| `python/` | the generator, the `rustorb-idl` command ([python/README.md](python/README.md), [docs/python-codegen.md](docs/python-codegen.md)) | `rustorb-idl` on PyPI |
| `rust/` | `rustorb_codegen::Config`, to run `rustorb-idl -brust` from `build.rs` ([rust/README.md](rust/README.md)) | `rustorb-codegen` on crates.io |
| `tests/` | the test IDL and the golden output (`tests/golden/`) | |

This repository was split out of rustorb/rustorb (rustorb/rustorb#118); the
history of `crates/rustorb-codegen` came with it. The mapping documents
(Rust, C++, Java, valuetypes) stay in the rustorb repository, next to the
runtimes they describe.

## Tests

```sh
PYTHONPATH=path/to/idl_parser python3 -m unittest discover -s python/tests
```

- The golden test (`python/tests/test_golden.py`) compares the output for
  the IDL of `tests/idl/` with `tests/golden/`. After a change that changes
  the output on purpose, run
  `IDL_PARSER_DIR=path/to/idl_parser tools/update-golden.py` and commit the
  new files with the change. The Rust output goes through rustfmt.
- The tests that compile or run the generated code need the rustorb
  runtime: set `RUSTORB_SRC` to a checkout of rustorb/rustorb. Without it
  they are skipped. CI runs them against rustorb's main branch, and rustorb's
  own CI runs its runtime tests with the version of the generator it pins.
  The C++ DDS output is compiled when `RUSTORB_DDS_SRC` names a checkout of
  rustorb/rustorb-dds with the C++ binding (`cpp/include`).
  The Ruby DDS output is loaded and round-tripped when that checkout's
  gem extension is built (`cd ruby && rake compile`).
- `tests/idl/interop/` and `tests/idl/cpp/` are copies of rustorb's
  `interop/idl/` and `cpp/tests/idl/`.

## Versions

Generated code checks that the runtime understands it: Rust code refers to
`rustorb_core::idl::GENERATED_CODE_VERSION_1` (DDS code to
`rustorb_typesupport::GENERATED_CODE_VERSION_1`) and does not compile
against a runtime without it, Python code calls `rustorb._rt.check_version`
on import, and C++ code has a `static_assert` on
`rustorb::generated_code_version`. A change to the
generated code that an older runtime cannot use bumps that version, here and
in the runtime together. The generator is released on its own, with its own
version (`tools/set-version.py`, `docs/release.md`).

## License

GPL-3.0-or-later ([LICENSE](LICENSE)), because the generator builds on
idl_parser. Code produced by the generator is not covered by this license,
and a build dependency on `rustorb-codegen` does not make the crate that
uses it GPL. rustorb and rustorb-dds themselves are MIT OR Apache-2.0.
