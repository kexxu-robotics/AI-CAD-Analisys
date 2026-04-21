cmake_minimum_required(VERSION 3.20)
project(KexxuDiffPDFEngine CXX)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

include(${CMAKE_BINARY_DIR}/conanbuildinfo.cmake)
conan_basic_setup()

if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU" OR CMAKE_CXX_COMPILER_ID STREQUAL "Clang")
    add_compile_options(-Wall -Wextra -Wpedantic -fvisibility=hidden)
endif()

add_executable(pdf_comparator
    src/main.cpp
    src/pdf_reader.cpp
    src/pdf_writer.cpp
)

target_include_directories(pdf_comparator PRIVATE ${CONAN_INCLUDE_DIRS})

target_link_libraries(pdf_comparator PRIVATE ${CONAN_LIBS})

target_compile_definitions(pdf_comparator PRIVATE
    PDFIUM_USE_SYSTEM_LIBS=1
    PDFHUMMUS_NO_CONFLICT=1
)
