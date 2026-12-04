#pragma once

#include <cstddef>
#include <cstdint>

#include "router/instance.hpp"
#include "router/solution.hpp"

namespace router
{
    enum class RoutingMethod
    {
        NearestNeighbour,
        SolomonI1,
        Hgs
    };

    struct SequencingOptions
    {
        double secondsPerStop = 0.03;
        std::uint32_t seed = 42;
    };

    struct ServiceSummary
    {
        double distance = 0.0;
        std::size_t stops = 0;
        std::size_t lateStops = 0;
        std::size_t lateReturns = 0;
    };

    const char *routingMethodName(RoutingMethod method);

    Solution sequenceVehicles(
        const Instance &inst,
        const Solution &partition,
        RoutingMethod method,
        const SequencingOptions &options = {});

    ServiceSummary summarizeService(const Instance &inst, const Solution &solution);
}
