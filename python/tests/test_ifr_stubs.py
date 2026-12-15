"""Tests of the stubs of the Interface Repository IDL (rustorb-idl's
InterfaceRepository.idl, module CORBA): the definitions the runtimes
define themselves are left out by the C++11, C# and Ruby backends, and the
C# backend puts module CORBA into the runtime's namespace Corba. rustorb's
binding tests compile and run the stubs.
"""

import os
import re
import shutil
import sys
import tempfile
import unittest

from _paths import CODEGEN  # noqa: E402

if CODEGEN not in sys.path:
    sys.path.insert(0, CODEGEN)

from rustorb_idl import cli  # noqa: E402

IFR_IDL = os.path.join(cli.IDL_DIR, "InterfaceRepository.idl")


class IfrStubsTest(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp(prefix="rustorb-idl-ifr-stubs-")
        self.addCleanup(shutil.rmtree, self.out, True)

    def generate(self, backend, name):
        self.assertEqual(cli.main(["-b" + backend, "-C", self.out, IFR_IDL]), 0)
        with open(os.path.join(self.out, name), encoding="utf-8") as f:
            return f.read()

    def test_cxx11(self):
        hh = self.generate("c++11", "InterfaceRepository.hh")
        cc = open(os.path.join(self.out, "InterfaceRepository.cc"), encoding="utf-8").read()
        for name in ("StructMember", "UnionMember", "ValueMember", "PRIVATE_MEMBER",
                     "PUBLIC_MEMBER", "ParameterMode"):
            self.assertIn("// CORBA::%s is defined by the runtime" % name, hh)
        self.assertNotIn("class StructMember {", hh)
        self.assertNotIn("enum class ParameterMode", hh)
        self.assertNotIn("PRIVATE_MEMBER =", hh)
        # The codecs and TypeCodes stay.
        self.assertIn("struct codec<::CORBA::StructMember>", hh)
        self.assertIn("codec<::CORBA::ParameterMode>", hh)
        self.assertIn("CORBA::_tc_ValueMember =", cc)
        self.assertIn("class StructDef", hh)

    def test_csharp(self):
        cs = self.generate("csharp", "InterfaceRepository.cs")
        self.assertNotRegex(cs, r"namespace CORBA\b")
        self.assertIn("namespace Corba", cs)
        for name in ("StructMember", "UnionMember", "ValueMember", "ParameterMode"):
            self.assertIn("// Corba.%s is defined by the runtime." % name, cs)
            self.assertIn("public static class %sHelper" % name, cs)
        self.assertNotRegex(cs, r"public class (StructMember|UnionMember|ValueMember)\b")
        self.assertNotIn("public enum ParameterMode", cs)
        self.assertNotRegex(cs, r"const short (PRIVATE|PUBLIC)_MEMBER")
        self.assertIn("public interface IInterfaceDef", cs)

    def test_ruby(self):
        rb = self.generate("ruby", "InterfaceRepositoryC.rb")
        self.assertIn("# CORBA::PRIVATE_MEMBER is defined by the runtime.", rb)
        self.assertNotRegex(rb, r"(?m)^  (PRIVATE|PUBLIC)_MEMBER =")
        # ParameterMode keeps its module, without CORBA::PARAM_*.
        self.assertIn("module ParameterMode", rb)
        self.assertNotRegex(rb, r"(?m)^  PARAM_IN =")
        self.assertTrue(re.search(r"(?m)^  OP_NORMAL = 0", rb))


if __name__ == "__main__":
    unittest.main()
