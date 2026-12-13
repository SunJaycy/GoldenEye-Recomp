# The Xbox 360 build (docs/xbox360.md):
#
#   cmake -S platform/xbox360 -B build/xbox360/payload -DCMAKE_TOOLCHAIN_FILE=extern/xsdk/cmake/xsdk.cmake
#
# scripts/build_xbox360.py runs this. It makes
#   default.xex          the launcher: patches your game, in data\ beside it, on the console and starts it
#   ge360_payload.elf    what the patcher adds to your game (built into default.xex)
#   hooks.json, ge360_plan.txt   the hooks, for the patcher (built into default.xex)
# None of it holds game code or data, so it is what CI builds and what a release carries.
cmake_minimum_required(VERSION 3.25)
project(ge360 C CXX ASM)

if(NOT XSDK)
  message(FATAL_ERROR "configure with -DCMAKE_TOOLCHAIN_FILE=<xsdk>/cmake/xsdk.cmake (scripts/build_xbox360.py does)")
endif()

get_filename_component(GE_ROOT "${CMAKE_CURRENT_LIST_DIR}/../.." ABSOLUTE)
set(GE360_VERSION "0.0.0.0" CACHE STRING "The payload's version, four numbers")
find_package(Python3 REQUIRED COMPONENTS Interpreter)

set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# ge_config.toml's hooks, through hooks360.toml's policies: trampolines, the dispatch into the C++ hooks, their
# declarations, the game addresses the trampolines branch to, and the patcher's plan.
set(GEN "${CMAKE_CURRENT_BINARY_DIR}/gen")
set(GENERATED
  "${GEN}/ge360_trampolines.S" "${GEN}/ge360_dispatch.cpp" "${GEN}/ge360_hooks_decl.h"
  "${GEN}/ge360_game_symbols.ld" "${GEN}/hooks.json" "${GEN}/ge360_plan.txt")
add_custom_command(OUTPUT ${GENERATED}
  COMMAND "${Python3_EXECUTABLE}" -m tools.xex360.hooks "${GE_ROOT}/ge_config.toml"
    "${CMAKE_CURRENT_LIST_DIR}/hooks360.toml" "${GEN}"
  WORKING_DIRECTORY "${GE_ROOT}"
  DEPENDS "${GE_ROOT}/ge_config.toml" "${CMAKE_CURRENT_LIST_DIR}/hooks360.toml" "${GE_ROOT}/tools/xex360/hooks.py"
  VERBATIM)

set(GE360_TITLE_ID 0x47450360 CACHE STRING "The launcher's title ID (the game keeps its own)")
set(GE360_PAYLOAD_ELF "${CMAKE_CURRENT_BINARY_DIR}/ge360_payload.elf")
set(GE360_PLAN "${GEN}/ge360_plan.txt")

# The launcher, default.xex: an ordinary xsdk title, with xsdk's layout, so in a folder of its own; added before the
# payload's link flags change below (a directory's flags at its end apply to all its targets).
add_subdirectory(launcher)

add_executable(ge360_payload
  runtime/main.cpp
  runtime/hook_context.cpp
  runtime/settings.cpp
  runtime/menu.cpp
  runtime/guest_call.S
  hooks/ce_hooks.cpp
  hooks/input_hooks.cpp
  "${GE_ROOT}/src/ge_ce_patches.cpp"
  "${GEN}/ge360_trampolines.S"
  "${GEN}/ge360_dispatch.cpp")
set_target_properties(ge360_payload PROPERTIES SUFFIX ".elf")
target_include_directories(ge360_payload PRIVATE "${CMAKE_CURRENT_LIST_DIR}/include" "${GEN}")
target_compile_definitions(ge360_payload PRIVATE GE360_VERSION="${GE360_VERSION}")
# No small-data sections: r13 is the console's PCR, and the patcher moves only plain address relocations.
target_compile_options(ge360_payload PRIVATE
  $<$<COMPILE_LANGUAGE:C,CXX>:-O2 -msdata=none -G0 -Wall -Wextra -Wno-unused-parameter>
  $<$<COMPILE_LANGUAGE:ASM>:-Wa,-many>)

# The payload's own layout (ge360.ld) in place of xsdk's title layout, and the relocations kept so the patcher can
# move it to wherever the game's image ends. No --gc-sections: only the patcher refers to the trampolines.
string(REPLACE "-T ${XSDK_ROOT}/src/xsdk.ld" "" CMAKE_EXE_LINKER_FLAGS "${CMAKE_EXE_LINKER_FLAGS}")
target_link_options(ge360_payload PRIVATE
  "-Wl,-T,${CMAKE_CURRENT_LIST_DIR}/ge360.ld" -Wl,--emit-relocs "${GEN}/ge360_game_symbols.ld")
set_property(TARGET ge360_payload APPEND PROPERTY LINK_DEPENDS
  "${CMAKE_CURRENT_LIST_DIR}/ge360.ld" "${GEN}/ge360_game_symbols.ld" "${XSDK_ROOT}/build/libxsdk.a")

add_custom_command(TARGET ge360_payload POST_BUILD
  COMMAND "${CMAKE_COMMAND}" -E copy "${GEN}/hooks.json" "$<TARGET_FILE_DIR:ge360_payload>/hooks.json"
  # What Xenia would skip, as xsdk_add_xex lists it for a title.
  COMMAND sh -c "'${CMAKE_OBJDUMP}' -d '$<TARGET_FILE:ge360_payload>' | python3 '${XSDK_ROOT}/tools/xenia_scan.py' || true"
  VERBATIM)
