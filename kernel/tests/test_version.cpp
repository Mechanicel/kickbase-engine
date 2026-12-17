#include <catch2/catch_test_macros.hpp>

#include "kb/version.hpp"

TEST_CASE("version is not empty") { REQUIRE_FALSE(kb::version().empty()); }
