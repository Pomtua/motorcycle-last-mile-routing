#include "router/hgs/solver.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <utility>

#include "router/hgs/individual.hpp"
#include "router/hgs/problem_data.hpp"
#include "router/hgs/search_context.hpp"
#include "router/local_search.hpp"
#include "router/solomon_i1.hpp"
#include "router/split.hpp"
#include "router/validate.hpp"

namespace router::hgs
{
    namespace
    {
        constexpr std::size_t kGranularity = 20;
        constexpr double kReserveShare = 0.01;
        constexpr double kMaxReserveMs = 100.0;
    }

    SolveResult solve(const Instance &inst, const SolveOptions &options)
    {
        const std::int64_t timeLimitNs = std::llround(options.timeLimitSeconds * 1e9);
        const double timeLimitMs = static_cast<double>(timeLimitNs) / 1e6;
        const double reserveMs = std::min(kMaxReserveMs, timeLimitMs * kReserveShare);
        const SteadyClock::time_point budgetEnd =
            SteadyClock::now() + std::chrono::duration_cast<SteadyClock::duration>(std::chrono::nanoseconds(timeLimitNs));
        const SteadyClock::time_point searchEnd =
            budgetEnd - std::chrono::duration_cast<SteadyClock::duration>(std::chrono::duration<double, std::milli>(reserveMs));

        const auto visitCatalog = splitCustomers(inst);
        const ProblemData data(inst, visitCatalog, {options.zoneOf, options.zonePenalty, kGranularity, 0.0});

        Solution seedSolution = solomonI1(inst, false);
        if (seedSolution.routes.size() > static_cast<std::size_t>(inst.fleet.size) && SteadyClock::now() < searchEnd)
        {
            seedSolution = localSearch(inst, std::move(seedSolution));
        }
        if (!validate(inst, seedSolution).feasible)
        {
            throw std::runtime_error(
                "no feasible starting solution fits the available riders: add riders, raise capacity "
                "or widen the shift");
        }

        GeneticConfig config;
        config.seed = options.seed;
        config.splitMode = options.splitMode;
        config.maxIterations = std::numeric_limits<std::size_t>::max();

        SolveResult result;
        result.search = runGenetic(data, individualFromSolution(data, seedSolution), config, Deadline(searchEnd));
        result.solution = toSolution(data, result.search.best);
        return result;
    }
}
