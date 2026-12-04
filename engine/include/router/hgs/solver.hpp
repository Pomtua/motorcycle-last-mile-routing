#pragma once

#include <cstdint>
#include <vector>

#include "router/hgs/genetic.hpp"
#include "router/instance.hpp"
#include "router/solution.hpp"

namespace router::hgs
{
    struct SolveOptions
    {
        double timeLimitSeconds = 1.0;
        std::uint32_t seed = 42;
        SplitMode splitMode = SplitMode::Dynamic;
        std::vector<int> zoneOf;
        double zonePenalty = 0.0;
    };

    struct SolveResult
    {
        Solution solution;
        GeneticResult search;
    };

    SolveResult solve(const Instance &inst, const SolveOptions &options);
}
