# rustorb-idl

The IDL compiler of [rustorb](https://github.com/rustorb/rustorb), a CORBA
ORB with its core written in Rust. It reads IDL with
[idl_parser](https://github.com/sugarsweetrobotics/idl_parser) and writes
stubs and skeletons for:

- `-bpython`: the standard IDL to Python mapping, in the layout of
  omniidl -bpython (for the `rustorb` package); with `-Wbdds` or
  `-Wbdds_only`, `Foo_dds.py`, the DDS types for rustorb-dds's Python
  package `rustorb_dds`
- `-brust`: Rust (for `rustorb-core`; or `rustorb-codegen` in `build.rs`)
- `-bc++11`: the IDL to C++11 mapping (for the rustorb C++ binding)
- `-bjava`: the IDL to Java mapping (for the rustorb Java binding)
- `-bifr`: not code but `Foo.ifr.json`, the definitions of `Foo.idl` and the
  files it includes, for rustorb's Interface Repository (rustorb-ifr)

`rustorb-ifr2idl` writes IDL from Interface Repositories
(`corbaloc::host:12809/InterfaceRepository`, `IOR:...`) or IFR data files,
merges several of them and reports definitions of the same repository ID
that differ. Reading a repository needs the `rustorb` package
(`pip install rustorb-idl[ifr]`).

```sh
rustorb-ifr2idl corbaloc::hostA:12809/InterfaceRepository \
                corbaloc::hostB:12809/InterfaceRepository -o idl/
```

`-Wbami` adds the `AMI_<I>Handler` interfaces of callback AMI (python,
c++11, java), and in Python the `sendc_` operations of the stubs.

```sh
pip install rustorb-idl
rustorb-idl -bpython -C gen Echo.idl
rustorb-idl -bc++11 -C gen Echo.idl "$(rustorb-idl --idl-dir)/CosNaming.idl"
```

The options follow omniidl (`-I`, `-D`, `-C`, `-Wb...`; see
`rustorb-idl --help`). `rustorb-idl --idl-dir` prints the directory of the
standard IDL files that come with it (CosNaming.idl), which is also searched
for `#include`.

Licensed under GPL-3.0-or-later. Code produced by the generator is not
covered by this license.
