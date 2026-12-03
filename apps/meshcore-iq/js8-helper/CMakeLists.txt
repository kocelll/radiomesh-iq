cmake_minimum_required(VERSION 3.21)
project(radiomesh_js8 LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(JS8CALL_SOURCE "" CACHE PATH "Path to the JS8Call source checkout")
find_package(Qt6 REQUIRED COMPONENTS Core)
find_package(Boost 1.77 REQUIRED)
find_path(FFTW_INCLUDE_DIR fftw3.h REQUIRED)
find_library(FFTW_LIBRARY NAMES fftw3f libfftw3f-3 REQUIRED)
add_executable(radiomesh-js8 main.cpp
    "${JS8CALL_SOURCE}/JS8.cpp" "${JS8CALL_SOURCE}/JS8.hpp"
    "${JS8CALL_SOURCE}/decodedtext.cpp"
    "${JS8CALL_SOURCE}/varicode.cpp" "${JS8CALL_SOURCE}/varicode.h"
    "${JS8CALL_SOURCE}/jsc.cpp" "${JS8CALL_SOURCE}/jsc_list.cpp"
    "${JS8CALL_SOURCE}/jsc_map.cpp")
target_include_directories(radiomesh-js8 PRIVATE "${JS8CALL_SOURCE}" "${FFTW_INCLUDE_DIR}")
target_link_libraries(radiomesh-js8 PRIVATE Qt6::Core Boost::headers "${FFTW_LIBRARY}")
