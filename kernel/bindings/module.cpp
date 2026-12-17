#include <pybind11/pybind11.h>

#include "kb/version.hpp"

PYBIND11_MODULE(_kbcore, m) {
  m.doc() = "kbcore: C++ computation kernel";
  m.def("version", &kb::version, "Kernel version string");
}
