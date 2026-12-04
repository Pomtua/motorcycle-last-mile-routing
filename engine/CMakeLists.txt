cmake_minimum_required(VERSION 3.20)

if(NOT DEFINED CMAKE_CXX_COMPILER)
    set(CMAKE_CXX_COMPILER g++-12)
endif()

project(motorcycle_router LANGUAGES CXX)

set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

include(CTest)
include(FetchContent)

if(POLICY CMP0135)
    cmake_policy(SET CMP0135 NEW)
endif()

FetchContent_Declare(
    json
    URL https://github.com/nlohmann/json/releases/download/v3.11.3/json.tar.xz
)
FetchContent_MakeAvailable(json)

message(STATUS "motorcycle_router: CMake configured OK, C++${CMAKE_CXX_STANDARD}")

# Library
add_library(router_core
    src/instance_io.cpp
    src/split.cpp
    src/solution_io.cpp
    src/validate.cpp
    src/cost.cpp
    src/zones.cpp
    src/nearest_neighbour.cpp
    src/insertion.cpp
    src/solomon_i1.cpp
    src/local_search.cpp
    src/schedule.cpp
    src/partition_route.cpp
    src/hgs/problem_data.cpp
    src/hgs/cost_model.cpp
    src/hgs/search_context.cpp
    src/hgs/individual.cpp
    src/hgs/split.cpp
    src/hgs/search_routes.cpp
    src/hgs/moves.cpp
    src/hgs/local_search.cpp
    src/hgs/penalty_controller.cpp
    src/hgs/crossover.cpp
    src/hgs/population.cpp
    src/hgs/initial_population.cpp
    src/hgs/genetic.cpp
    src/hgs/solver.cpp
)
target_include_directories(router_core PUBLIC include)
target_link_libraries(router_core PUBLIC nlohmann_json::nlohmann_json)


# App
add_executable(inspect_instance apps/inspect_instance.cpp)
target_link_libraries(inspect_instance PRIVATE router_core)

add_executable(validate_solution apps/validate_solution.cpp)
target_link_libraries(validate_solution PRIVATE router_core)

add_executable(compute_cost apps/compute_cost.cpp)
target_link_libraries(compute_cost PRIVATE router_core nlohmann_json::nlohmann_json)

add_executable(inspect_zones apps/inspect_zones.cpp)
target_link_libraries(inspect_zones PRIVATE router_core nlohmann_json::nlohmann_json)

add_executable(run_nn apps/run_nn.cpp)
target_link_libraries(run_nn PRIVATE router_core nlohmann_json::nlohmann_json)

add_executable(run_i1 apps/run_i1.cpp)
target_link_libraries(run_i1 PRIVATE router_core nlohmann_json::nlohmann_json)

add_executable(run_ls apps/run_ls.cpp)
target_link_libraries(run_ls PRIVATE router_core nlohmann_json::nlohmann_json)

add_executable(run_hgs apps/run_hgs.cpp)
target_link_libraries(run_hgs PRIVATE router_core nlohmann_json::nlohmann_json)

add_executable(run_partition_route apps/run_partition_route.cpp)
target_link_libraries(run_partition_route PRIVATE router_core nlohmann_json::nlohmann_json)

add_executable(bench_split apps/bench_split.cpp)
target_link_libraries(bench_split PRIVATE router_core)

add_executable(bench_local_search apps/bench_local_search.cpp)
target_link_libraries(bench_local_search PRIVATE router_core)

add_executable(solve apps/solve.cpp)
target_link_libraries(solve PRIVATE router_core nlohmann_json::nlohmann_json)

option(WITH_ORTOOLS "Build the OR-Tools comparison bridge (run_ortools)" OFF)

if(WITH_ORTOOLS)
    list(APPEND CMAKE_PREFIX_PATH "${CMAKE_SOURCE_DIR}/third_party/ortools")
    find_package(ortools CONFIG REQUIRED)

    add_library(router_ortools src/ortools_solver.cpp)
    target_link_libraries(router_ortools PUBLIC router_core ortools::ortools)

    add_executable(run_ortools apps/run_ortools.cpp)
    target_link_libraries(run_ortools PRIVATE router_ortools nlohmann_json::nlohmann_json)
    target_link_options(run_ortools PRIVATE -fuse-ld=mold)

    target_link_libraries(solve PRIVATE router_ortools)
    target_compile_definitions(solve PRIVATE ROUTER_WITH_ORTOOLS)
    target_link_options(solve PRIVATE -fuse-ld=mold)
endif()

if(BUILD_TESTING)
    add_executable(test_zones tests/test_zones.cpp)
    target_link_libraries(test_zones PRIVATE router_core)

    add_executable(test_local_search tests/test_local_search.cpp)
    target_link_libraries(test_local_search PRIVATE router_core)

    add_test(NAME zones COMMAND test_zones)

    add_executable(test_schedule tests/test_schedule.cpp)
    target_link_libraries(test_schedule PRIVATE router_core)
    add_test(NAME schedule COMMAND test_schedule)
    add_test(
        NAME local_search
        COMMAND test_local_search
            "${PROJECT_SOURCE_DIR}/tests/fixtures/zone_search_instance.json"
            "${PROJECT_SOURCE_DIR}/tests/fixtures/fleet_repair_instance.json"
    )

    add_executable(test_partition_route tests/test_partition_route.cpp)
    target_include_directories(test_partition_route PRIVATE tests)
    target_link_libraries(test_partition_route PRIVATE router_core)
    add_test(NAME partition_route COMMAND test_partition_route)

    set(HGS_TEST_MODULES
        problem_data
        route_summary
        search_context
        individual
        split
        local_search
        moves
        penalty_controller
        crossover
        population
        genetic
        quantity_moves
    )

    foreach(hgs_test_name IN LISTS HGS_TEST_MODULES)
        add_executable(test_hgs_${hgs_test_name} tests/hgs/test_${hgs_test_name}.cpp)
        target_include_directories(test_hgs_${hgs_test_name} PRIVATE tests)
        target_link_libraries(test_hgs_${hgs_test_name} PRIVATE router_core)
        add_test(NAME hgs_${hgs_test_name} COMMAND test_hgs_${hgs_test_name})
    endforeach()
endif()
