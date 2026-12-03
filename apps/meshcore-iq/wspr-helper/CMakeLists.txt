cmake_minimum_required(VERSION 3.21)
project(radiomesh_wsprd LANGUAGES C Fortran)

set(WSPR_ARCHIVES "${CMAKE_CURRENT_SOURCE_DIR}" CACHE PATH "WSJT-X and FFTW source archives")
foreach(source IN ITEMS wsjtx-3.0.2-src fftw-3.3.10)
    file(ARCHIVE_EXTRACT INPUT "${WSPR_ARCHIVES}/${source}.tar.gz"
         DESTINATION "${CMAKE_CURRENT_BINARY_DIR}/upstream")
endforeach()
set(wsjtx "${CMAKE_CURRENT_BINARY_DIR}/upstream/wsjtx-3.0.2")
set(fftw "${CMAKE_CURRENT_BINARY_DIR}/upstream/fftw-3.3.10")

set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
set(BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(ENABLE_FLOAT ON CACHE BOOL "" FORCE)
set(ENABLE_FORTRAN OFF CACHE BOOL "" FORCE)
set(CMAKE_POLICY_VERSION_MINIMUM 3.10)
add_subdirectory("${fftw}" fftw EXCLUDE_FROM_ALL)

set(wspr "${wsjtx}/lib/wsprd")
add_executable(wsprd
    "${wspr}/wsprd.c"
    "${wspr}/wsprsim_utils.c"
    "${wspr}/wsprd_utils.c"
    "${wspr}/fano.c"
    "${wspr}/jelinek.c"
    "${wspr}/tab.c"
    "${wspr}/nhash.c"
    "${wsjtx}/lib/init_random_seed.c"
    "${wsjtx}/lib/indexx.f90"
    "${wspr}/osdwspr.f90"
)
target_include_directories(wsprd PRIVATE "${fftw}/api")
target_link_libraries(wsprd PRIVATE fftw3f)
if(WIN32 AND CMAKE_Fortran_COMPILER_ID STREQUAL "GNU")
    target_link_options(wsprd PRIVATE -static)
elseif(UNIX)
    target_link_libraries(wsprd PRIVATE m)
endif()

install(TARGETS wsprd RUNTIME DESTINATION . COMPONENT decoder)
install(FILES "${wsjtx}/COPYING" "${wsjtx}/AUTHORS" DESTINATION . COMPONENT decoder)
install(FILES "${fftw}/COPYING" DESTINATION . RENAME COPYING-FFTW COMPONENT decoder)
