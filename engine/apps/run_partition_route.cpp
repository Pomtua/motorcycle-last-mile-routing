#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include <nlohmann/json.hpp>

#include "router/hgs/solver.hpp"
#include "router/instance_io.hpp"
#include "router/nearest_neighbour.hpp"
#include "router/partition_route.hpp"
#include "router/solomon_i1.hpp"
#include "router/validate.hpp"

namespace
{
    using Clock = std::chrono::steady_clock;
    using router::RoutingMethod;

    constexpr std::array kMethods{RoutingMethod::NearestNeighbour, RoutingMethod::SolomonI1, RoutingMethod::Hgs};

    double elapsedMs(Clock::time_point start)
    {
        return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
    }

    double positiveNumber(const std::string &text, const std::string &name)
    {
        std::size_t parsed = 0;
        const double value = std::stod(text, &parsed);
        if (parsed != text.size() || !std::isfinite(value) || value <= 0.0)
        {
            throw std::invalid_argument(name + " must be a positive number");
        }
        return value;
    }

    std::uint32_t searchSeed(const std::string &text)
    {
        std::size_t parsed = 0;
        const long long value = std::stoll(text, &parsed);
        if (parsed != text.size() || value < 0 || value > std::numeric_limits<std::uint32_t>::max())
        {
            throw std::invalid_argument("--seed must be an unsigned 32-bit integer");
        }
        return static_cast<std::uint32_t>(value);
    }

    router::Solution makePartition(
        const router::Instance &inst,
        RoutingMethod method,
        double secondsPerCustomer,
        std::uint32_t seed)
    {
        switch (method)
        {
        case RoutingMethod::NearestNeighbour: return router::nearestNeighbour(inst);
        case RoutingMethod::SolomonI1: return router::solomonI1(inst);
        case RoutingMethod::Hgs:
        {
            router::hgs::SolveOptions options;
            options.timeLimitSeconds = secondsPerCustomer * inst.n;
            options.seed = seed;
            return router::hgs::solve(inst, options).solution;
        }
        }
        throw std::logic_error("unknown partition method");
    }

    nlohmann::json runCombinations(
        const router::Instance &inst,
        double partitionSecondsPerCustomer,
        const router::SequencingOptions &sequencing)
    {
        nlohmann::json combinations = nlohmann::json::array();
        for (const RoutingMethod partitionMethod : kMethods)
        {
            const std::string partitionName = router::routingMethodName(partitionMethod);
            router::Solution partition;
            std::string partitionError;
            const auto partitionStart = Clock::now();
            try
            {
                partition = makePartition(inst, partitionMethod, partitionSecondsPerCustomer, sequencing.seed);
                const router::ValidationReport report = router::validate(inst, partition);
                if (!report.feasible)
                {
                    partitionError = "invalid partition: " + report.violations.front();
                }
            }
            catch (const std::exception &error)
            {
                partitionError = error.what();
            }
            const double partitionMs = elapsedMs(partitionStart);

            for (const RoutingMethod routeMethod : kMethods)
            {
                nlohmann::json row = {
                    {"partition", partitionName},
                    {"route", router::routingMethodName(routeMethod)},
                    {"solved", false},
                    {"error", partitionError},
                    {"partition_ms", partitionMs}};
                if (partitionError.empty())
                {
                    try
                    {
                        const auto routeStart = Clock::now();
                        const router::Solution solution =
                            router::sequenceVehicles(inst, partition, routeMethod, sequencing);
                        row["route_ms"] = elapsedMs(routeStart);
                        const router::ServiceSummary service = router::summarizeService(inst, solution);
                        row["partition_distance"] = router::summarizeService(inst, partition).distance;
                        row["distance"] = service.distance;
                        row["vehicles"] = solution.routes.size();
                        row["stops"] = service.stops;
                        row["late_stops"] = service.lateStops;
                        row["late_returns"] = service.lateReturns;
                        row["solved"] = true;
                        row["error"] = nullptr;
                    }
                    catch (const std::exception &error)
                    {
                        row["error"] = error.what();
                    }
                }
                combinations.push_back(std::move(row));
            }
        }
        return combinations;
    }

    void printTable(const nlohmann::json &combinations)
    {
        std::cout << std::left << std::setw(12) << "partition" << std::setw(8) << "route" << std::right
                  << std::setw(14) << "distance km" << std::setw(10) << "vehicles" << std::setw(8) << "late"
                  << std::setw(14) << "partition ms" << std::setw(12) << "route ms" << "\n"
                  << std::fixed << std::setprecision(2);
        for (const auto &row : combinations)
        {
            std::cout << std::left << std::setw(12) << row.at("partition").get<std::string>()
                      << std::setw(8) << row.at("route").get<std::string>() << std::right;
            if (!row.at("solved").get<bool>())
            {
                std::cout << "  failed: " << row.at("error").get<std::string>() << "\n";
                continue;
            }
            std::cout << std::setw(14) << row.at("distance").get<double>() / 1000.0
                      << std::setw(10) << row.at("vehicles").get<std::size_t>()
                      << std::setw(8) << row.at("late_stops").get<std::size_t>()
                      << std::setw(14) << row.at("partition_ms").get<double>()
                      << std::setw(12) << row.at("route_ms").get<double>() << "\n";
        }
    }
}

int main(int argc, char **argv)
{
    try
    {
        std::vector<std::string> positional;
        router::SequencingOptions sequencing;
        for (int index = 1; index < argc; ++index)
        {
            const std::string arg = argv[index];
            if (arg == "--seed" && index + 1 < argc)
            {
                sequencing.seed = searchSeed(argv[++index]);
            }
            else if (arg.starts_with("--"))
            {
                throw std::invalid_argument("unknown or incomplete option: " + arg);
            }
            else
            {
                positional.push_back(arg);
            }
        }
        if (positional.size() != 3)
        {
            std::cerr << "usage: run_partition_route <instance.json> <partition_seconds_per_customer> "
                         "<route_seconds_per_stop> [--seed N]\n";
            return 2;
        }
        const double partitionSeconds = positiveNumber(positional[1], "partition_seconds_per_customer");
        sequencing.secondsPerStop = positiveNumber(positional[2], "route_seconds_per_stop");

        const router::Instance inst = router::loadInstance(positional[0]);
        const nlohmann::json combinations = runCombinations(inst, partitionSeconds, sequencing);
        printTable(combinations);

        const nlohmann::json result = {
            {"schema_version", 1},
            {"instance", positional[0]},
            {"size", inst.n},
            {"instance_seed", inst.seed},
            {"search_seed", sequencing.seed},
            {"partition_seconds_per_customer", partitionSeconds},
            {"route_seconds_per_stop", sequencing.secondsPerStop},
            {"combinations", combinations}};
        std::cout << "RESULT_JSON " << result.dump() << "\n";
        return 0;
    }
    catch (const std::exception &error)
    {
        std::cerr << "ERROR: " << error.what() << "\n";
        return 1;
    }
}
