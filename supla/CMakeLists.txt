# supla-gateway: the SUPLA process of the gateway (plan Step 21, ADR 0002).
#
# Builds supla-device from the pinned submodule without changing it. The
# libraries supla-device declares with FetchContent come from pinned
# submodules (FETCHCONTENT_SOURCE_DIR_*) and FETCHCONTENT_FULLY_DISCONNECTED
# is ON, so configuring never downloads anything (SD7).
cmake_minimum_required(VERSION 3.20)
project(supla_gateway LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

option(GATEWAY_BUILD_TESTS "Build the GoogleTest unit tests (u1_tests, u5_tests, u6_tests)" ON)
option(GATEWAY_BUILD_PROBE "Build suplan-probe, a separate SupLAN test device" OFF)
option(GATEWAY_COVERAGE "Instrument the gateway sources for gcovr" OFF)

get_filename_component(THIRD_PARTY "${CMAKE_CURRENT_LIST_DIR}/../third_party" ABSOLUTE)
set(SUPLA_DEVICE_PATH "${THIRD_PARTY}/supla-device")

set(FETCHCONTENT_FULLY_DISCONNECTED ON CACHE BOOL "No downloads during configure" FORCE)
set(FETCHCONTENT_SOURCE_DIR_JSON "${THIRD_PARTY}/nlohmann-json" CACHE PATH "" FORCE)
set(FETCHCONTENT_SOURCE_DIR_CXXOPTS "${THIRD_PARTY}/cxxopts" CACHE PATH "" FORCE)
set(FETCHCONTENT_SOURCE_DIR_MQTTC "${THIRD_PARTY}/mqtt-c" CACHE PATH "" FORCE)
# The HTTP source of sd4linux is not used; without it libcurl is not needed.
set(SUPLA_LINUX_ENABLE_HTTP_SOURCE OFF CACHE BOOL "" FORCE)

include(${SUPLA_DEVICE_PATH}/cmake/SuplaDeviceSources.cmake)
include(${SUPLA_DEVICE_PATH}/cmake/SuplaCommonSources.cmake)
include(${SUPLA_DEVICE_PATH}/cmake/SuplaTools.cmake)
include(${SUPLA_DEVICE_PATH}/extras/porting/linux/SuplaLinux.cmake)

# supla_vlog() is defined in src/log.cc (redaction, gateway line format)
# instead of the port's linux_log.c.
list(REMOVE_ITEM SUPLA_DEVICE_LINUX_SRCS "${SUPLA_LINUX_PORT_DIR}/linux_log.c")

add_library(supladevicelib STATIC)
add_library(suplalinuxlib STATIC)
supla_device(supladevicelib)
supla_common(supladevicelib)
supla_linux(suplalinuxlib)
target_compile_definitions(supladevicelib PRIVATE SUPLA_LINUX)
target_include_directories(supladevicelib SYSTEM PUBLIC
  "${SUPLA_DEVICE_PATH}/src"
  "${SUPLA_DEVICE_PATH}/extras/porting/linux")
target_include_directories(suplalinuxlib SYSTEM PUBLIC
  "${SUPLA_DEVICE_PATH}/src"
  "${SUPLA_DEVICE_PATH}/extras/porting/linux")
target_link_libraries(supladevicelib PRIVATE OpenSSL::Crypto)
target_link_libraries(suplalinuxlib PUBLIC supladevicelib)
# The two static libraries need each other (the core calls the Linux port and
# back); CMake repeats a cycle of static libraries on the link line.
target_link_libraries(supladevicelib INTERFACE suplalinuxlib)
set_property(TARGET supladevicelib PROPERTY LINK_INTERFACE_MULTIPLICITY 3)

# Gateway code (MIT; the linked program is GPL-3.0-or-later, see README), everything except main.cc, so the tests can link it.
add_library(gateway_core STATIC
  src/app.cc
  src/bridge_client.cc
  src/channel_adapters.cc
  src/channel_registry.cc
  src/command_deduper.cc
  src/gateway_config.cc
  src/gateway_dimmer.cc
  src/hvac_channel.cc
  src/identity_store.cc
  src/log.cc
  src/mode_map.cc
  src/room_thermometer.cc
  src/startup_guard.cc
  src/state_files.cc
  src/supla_platform.cc
  src/suplan_stack.cc
  src/update_check.cc)
target_include_directories(gateway_core PUBLIC "${CMAKE_CURRENT_LIST_DIR}/src")
target_link_libraries(gateway_core PUBLIC supladevicelib suplalinuxlib nlohmann_json::nlohmann_json)
target_compile_options(gateway_core PRIVATE -Wall -Wextra -Werror)

add_executable(supla-gateway src/main.cc)
target_link_libraries(supla-gateway PRIVATE gateway_core)
target_compile_options(supla-gateway PRIVATE -Wall -Wextra -Werror)

# Not in the image: `make suplan-probe` (docs/next-steps/suplan-and-room-sensor.md).
if(GATEWAY_BUILD_PROBE)
  add_executable(suplan-probe EXCLUDE_FROM_ALL probe/suplan_probe.cc)
  target_link_libraries(suplan-probe PRIVATE gateway_core)
  target_compile_options(suplan-probe PRIVATE -Wall -Wextra -Werror)
endif()

if(GATEWAY_COVERAGE)
  target_compile_options(gateway_core PRIVATE --coverage -O0)
  target_link_options(gateway_core PUBLIC --coverage)
  # main.cc is measured too (and shows as not run: only the e2e test starts it).
  target_compile_options(supla-gateway PRIVATE --coverage -O0)
endif()

if(GATEWAY_BUILD_TESTS)
  enable_testing()
  set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
  set(BUILD_GMOCK OFF CACHE BOOL "" FORCE)
  add_subdirectory("${THIRD_PARTY}/googletest" googletest EXCLUDE_FROM_ALL)
  add_executable(u1_tests
    tests/app_test.cc
    tests/bridge_client_test.cc
    tests/hvac_channel_test.cc
    tests/identity_store_test.cc
    tests/log_test.cc)
  target_link_libraries(u1_tests PRIVATE gateway_core GTest::gtest_main)
  include(GoogleTest)
  gtest_discover_tests(u1_tests TEST_PREFIX "u1_" DISCOVERY_MODE PRE_TEST)

  # U5 (BR5.6, NFR4.9): the C++ side of the shared contract cases. The test reads
  # contracts/bridge-cases/ from the source tree, so the path is a compile definition.
  add_executable(u5_tests tests/contract_cases_test.cc)
  target_link_libraries(u5_tests PRIVATE gateway_core GTest::gtest_main)
  get_filename_component(CONTRACT_CASES_DIR "${CMAKE_CURRENT_LIST_DIR}/../contracts/bridge-cases"
    ABSOLUTE)
  target_compile_definitions(u5_tests PRIVATE
    GATEWAY_CONTRACT_CASES_DIR="${CONTRACT_CASES_DIR}")
  target_compile_options(u5_tests PRIVATE -Wall -Wextra -Werror)
  gtest_discover_tests(u5_tests TEST_PREFIX "u5_" DISCOVERY_MODE PRE_TEST)

  # U6 (NFR4.10-NFR4.13): unit tests on the project's own seams only (no
  # supla-device test doubles). `make test` and `make cov-cpp` run ^(u1|u5|u6)_.
  add_executable(u6_tests
    tests/u6_smoke_test.cc
    tests/state_files_test.cc
    tests/gateway_config_test.cc
    tests/startup_guard_test.cc
    tests/channel_registry_test.cc
    tests/mode_map_test.cc
    tests/gateway_hvac_test.cc
    tests/hvac_restart_test.cc
    tests/command_deduper_test.cc
    tests/channel_adapters_test.cc
    tests/gateway_dimmer_test.cc
    tests/app_u6_test.cc
    tests/shutdown_test.cc
    tests/room_sensor_test.cc
    tests/update_check_test.cc)
  target_link_libraries(u6_tests PRIVATE gateway_core GTest::gtest_main)
  target_compile_options(u6_tests PRIVATE -Wall -Wextra -Werror)
  gtest_discover_tests(u6_tests TEST_PREFIX "u6_" DISCOVERY_MODE PRE_TEST)

  # Slow U6 tests with the real clock, disk and supla-gateway binary (`make test-slow`,
  # not in `make check`).
  add_executable(u6_slow_tests tests/u6_slow_smoke_test.cc tests/u6_slow_test.cc)
  target_link_libraries(u6_slow_tests PRIVATE gateway_core GTest::gtest_main)
  target_compile_options(u6_slow_tests PRIVATE -Wall -Wextra -Werror)
  target_compile_definitions(u6_slow_tests PRIVATE GATEWAY_BINARY="$<TARGET_FILE:supla-gateway>")
  add_dependencies(u6_slow_tests supla-gateway)
  gtest_discover_tests(u6_slow_tests TEST_PREFIX "u6slow_" DISCOVERY_MODE PRE_TEST
    PROPERTIES TIMEOUT 300)
  # Without the binary ctest adds a placeholder "u6_slow_tests_NOT_BUILT", which the
  # ^u6_ filter would match; building u6_tests therefore builds the slow binary too
  # (it is only built, never run, by `make test` and `make cov-cpp`).
  add_dependencies(u6_tests u6_slow_tests)
endif()
