cmake_minimum_required(VERSION 3.20)
project(pressure_comparison LANGUAGES C CXX)

set(SHADOWDEPLOY_SOURCE "${CMAKE_CURRENT_LIST_DIR}/../.." CACHE PATH "ShadowDeploy source checkout")
add_subdirectory("${SHADOWDEPLOY_SOURCE}" shadowdeploy EXCLUDE_FROM_ALL)

add_executable(pressure-incumbent worker.cpp)
add_executable(pressure-candidate worker.cpp)
foreach(worker IN ITEMS pressure-incumbent pressure-candidate)
  target_link_libraries(${worker} PRIVATE shadow_application_wire)
  target_compile_features(${worker} PRIVATE cxx_std_17)
endforeach()
target_compile_definitions(pressure-incumbent PRIVATE PRESSURE_ALPHA=0.75)
target_compile_definitions(pressure-candidate PRIVATE PRESSURE_ALPHA=0.5)

shadow_application_manifest(pressure-candidate pressure coolant-pressure-v1:coolant_pressure:kPa 8 16 0 3)
add_custom_target(pressure-comparison ALL DEPENDS
    shadow-demo shadow-receive-authority pressure-incumbent pressure-candidate)
