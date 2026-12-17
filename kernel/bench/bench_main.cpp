#include <iostream>

#include "kb/version.hpp"

int main() {
  std::cout << "kbcore " << kb::version() << "\n";
  return 0;
}
