cmake_minimum_required(VERSION 3.26)
project(kbcore VERSION 0.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

option(KB_BUILD_TESTS "Build kernel tests (Catch2)" OFF)
option(KB_BUILD_BENCH "Build the kbcore-bench CLI" ON)
option(KB_SANITIZE "Enable AddressSanitizer and UBSan" OFF)

# Pure computation library: no network, no DB, no files.
add_library(kbcore STATIC src/version.cpp src/baselines.cpp src/lineup.cpp src/planner.cpp
            src/points.cpp)
target_include_directories(kbcore PUBLIC include)
target_compile_options(kbcore PRIVATE -Wall -Wextra -Wpedantic)
# No fused multiply-add: results must not depend on the CPU the kernel is built for.
target_compile_options(kbcore PRIVATE -ffp-contract=off)
if(KB_SANITIZE)
  target_compile_options(kbcore PUBLIC -fsanitize=address,undefined -fno-omit-frame-pointer)
  target_link_options(kbcore PUBLIC -fsanitize=address,undefined)
endif()

# Python module kb._kbcore (built by scikit-build-core, see pyproject.toml)
if(SKBUILD)
  find_package(pybind11 CONFIG REQUIRED)
  pybind11_add_module(_kbcore bindings/module.cpp)
  target_link_libraries(_kbcore PRIVATE kbcore)
  # top level module, so that it is found even when the Python sources are on the path
  install(TARGETS _kbcore LIBRARY DESTINATION .)
endif()

if(KB_BUILD_BENCH AND NOT SKBUILD)
  add_executable(kbcore-bench bench/bench_main.cpp)
  target_link_libraries(kbcore-bench PRIVATE kbcore)
endif()

if(KB_BUILD_TESTS)
  include(FetchContent)
  FetchContent_Declare(Catch2 GIT_REPOSITORY https://github.com/catchorg/Catch2.git GIT_TAG v3.7.1)
  FetchContent_MakeAvailable(Catch2)
  add_executable(kbcore-tests tests/test_version.cpp tests/test_engine.cpp)
  target_link_libraries(kbcore-tests PRIVATE kbcore Catch2::Catch2WithMain)
  enable_testing()
  add_test(NAME kbcore-tests COMMAND kbcore-tests)
endif()
