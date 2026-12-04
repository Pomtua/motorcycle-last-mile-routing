#include "router/partition_route.hpp"

#include <algorithm>
#include <chrono>
#include <limits>
#include <stdexcept>
#include <utility>
#include <vector>

#include "router/hgs/genetic.hpp"
#include "router/hgs/individual.hpp"
#include "router/hgs/problem_data.hpp"
#include "router/hgs/search_context.hpp"
#include "router/nearest_neighbour.hpp"
#include "router/schedule.hpp"
#include "router/solomon_i1.hpp"
#include "router/split.hpp"

namespace router
{
    namespace
    {
        std::vector<std::vector<double>> selectRowsAndColumns(
            const std::vector<std::vector<double>> &matrix,
            const std::vector<std::size_t> &nodes)
        {
            std::vector<std::vector<double>> selected(nodes.size(), std::vector<double>(nodes.size(), 0.0));
            for (std::size_t row = 0; row < nodes.size(); ++row)
            {
                for (std::size_t column = 0; column < nodes.size(); ++column)
                {
                    selected[row][column] = matrix[nodes[row]][nodes[column]];
                }
            }
            return selected;
        }

        Instance vehicleInstance(const Instance &inst, const std::vector<Visit> &visits, int fleetSize)
        {
            Instance vehicle;
            vehicle.seed = inst.seed;
            vehicle.n = static_cast<int>(visits.size());
            vehicle.horizon = inst.horizon;
            vehicle.fleet = inst.fleet;
            vehicle.fleet.size = fleetSize;

            std::vector<std::size_t> nodes{0};
            vehicle.nodes.push_back(inst.nodes.front());
            for (const Visit &visit : visits)
            {
                nodes.push_back(static_cast<std::size_t>(visit.nodeIndex));
                Node node = inst.nodes[nodes.back()];
                node.demandWeight = visit.weight;
                node.demandVolume = visit.volume;
                vehicle.nodes.push_back(std::move(node));
            }
            vehicle.durationMatrix = selectRowsAndColumns(inst.durationMatrix, nodes);
            vehicle.distanceMatrix = selectRowsAndColumns(inst.distanceMatrix, nodes);
            return vehicle;
        }

        Solution searchSequence(const Instance &vehicle, const SequencingOptions &options)
        {
            const std::vector<Visit> visits = splitCustomers(vehicle);
            const hgs::ProblemData data(vehicle, visits);
            Solution seed;
            seed.routes.push_back(Route{visits});

            hgs::GeneticConfig config;
            config.seed = options.seed;
            config.splitMode = hgs::SplitMode::Fixed;
            config.maxIterations = std::numeric_limits<std::size_t>::max();

            const auto budget = std::chrono::duration_cast<hgs::SteadyClock::duration>(
                std::chrono::duration<double>(options.secondsPerStop * static_cast<double>(visits.size())));
            const hgs::Deadline deadline(hgs::SteadyClock::now() + budget);
            const hgs::GeneticResult result =
                hgs::runGenetic(data, hgs::individualFromSolution(data, seed), config, deadline);
            return hgs::toSolution(data, result.best);
        }

        Route sequenceVehicle(
            const Instance &inst,
            const Route &route,
            RoutingMethod method,
            const SequencingOptions &options)
        {
            if (route.stops.size() < 2)
            {
                return route;
            }

            std::vector<Visit> visits = route.stops;
            Solution sequence;
            if (method == RoutingMethod::Hgs)
            {
                sequence = searchSequence(vehicleInstance(inst, visits, 1), options);
            }
            else
            {
                std::sort(visits.begin(), visits.end(),
                          [](const Visit &a, const Visit &b) { return a.nodeIndex < b.nodeIndex; });
                const Instance vehicle = vehicleInstance(inst, visits, static_cast<int>(visits.size()));
                sequence = method == RoutingMethod::NearestNeighbour ? nearestNeighbour(vehicle) : solomonI1(vehicle);
            }

            Route ordered;
            ordered.stops.reserve(visits.size());
            for (const Route &part : sequence.routes)
            {
                for (const Visit &stop : part.stops)
                {
                    ordered.stops.push_back(visits[static_cast<std::size_t>(stop.nodeIndex) - 1]);
                }
            }
            return ordered;
        }
    }

    const char *routingMethodName(RoutingMethod method)
    {
        switch (method)
        {
        case RoutingMethod::NearestNeighbour: return "nn";
        case RoutingMethod::SolomonI1: return "i1";
        case RoutingMethod::Hgs: return "hgs";
        }
        throw std::logic_error("unknown routing method");
    }

    Solution sequenceVehicles(
        const Instance &inst,
        const Solution &partition,
        RoutingMethod method,
        const SequencingOptions &options)
    {
        Solution sequenced;
        sequenced.routes.reserve(partition.routes.size());
        for (const Route &route : partition.routes)
        {
            sequenced.routes.push_back(sequenceVehicle(inst, route, method, options));
        }
        return sequenced;
    }

    ServiceSummary summarizeService(const Instance &inst, const Solution &solution)
    {
        ServiceSummary summary;
        for (const Route &route : solution.routes)
        {
            const RouteSchedule schedule = scheduleRoute(inst, route);
            summary.distance += schedule.distance;
            summary.stops += schedule.stops.size();
            summary.lateStops += static_cast<std::size_t>(std::count_if(
                schedule.stops.begin(), schedule.stops.end(), [](const StopTiming &timing) { return !timing.onTime; }));
            summary.lateReturns += schedule.withinHorizon ? 0 : 1;
        }
        return summary;
    }
}
