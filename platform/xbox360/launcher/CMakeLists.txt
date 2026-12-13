# default.xex, the launcher (main.cpp says what it does). platform/xbox360/CMakeLists.txt adds this folder.
configure_file(embed.S.in "${CMAKE_CURRENT_BINARY_DIR}/embed.S" @ONLY)
add_executable(default
  main.cpp
  ../patcher/patcher.cpp
  ../patcher/sha1.cpp
  "${CMAKE_CURRENT_BINARY_DIR}/embed.S")
target_include_directories(default PRIVATE ../patcher)
target_compile_definitions(default PRIVATE GE360_VERSION="${GE360_VERSION}")
target_compile_options(default PRIVATE $<$<COMPILE_LANGUAGE:C,CXX>:-O2 -Wall -Wextra -Wno-unused-parameter>)
set_source_files_properties("${CMAKE_CURRENT_BINARY_DIR}/embed.S" PROPERTIES
  OBJECT_DEPENDS "${GE360_PAYLOAD_ELF};${GE360_PLAN}")
add_dependencies(default ge360_payload)
xsdk_add_xex(default TITLE_ID ${GE360_TITLE_ID} NAME "GoldenEye 360" VERSION ${GE360_VERSION})
