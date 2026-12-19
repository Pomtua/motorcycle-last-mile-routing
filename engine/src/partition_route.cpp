#include "router/partition_route.hpp"

#include <algorithm>
#include <chrono>
#include <limits>
#include <stdexcept>
#include <tuple>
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
            const auto budget = std::chrono::duration_cast<hgs::SteadyClock::duration>(
                std::chrono::duration<double>(options.secondsPerStop * static_cast<double>(vehicle.n)));
            const hgs::Deadline deadline(hgs::SteadyClock::now() + budget);

            const std::vector<Visit> visits = splitCustomers(vehicle);
            const hgs::ProblemData data(vehicle, visits);
            Solution seed;
            seed.routes.emplace_back();
            for (const Route &part : solomonI1(vehicle, false).routes)
            {
                seed.routes.front().stops.insert(seed.routes.front().stops.end(), part.stops.begin(), part.stops.end());
            }

            hgs::GeneticConfig config;
            config.seed = options.seed;
            config.splitMode = hgs::SplitMode::Fixed;
            config.maxIterations = std::numeric_limits<std::size_t>::max();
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
            std::sort(visits.begin(), visits.end(), [](const Visit &a, const Visit &b)
                      { return std::tie(a.nodeIndex, a.chunkIdx) < std::tie(b.nodeIndex, b.chunkIdx); });
            const int fleetSize = method == RoutingMethod::Hgs ? 1 : static_cast<int>(visits.size());
            const Instance vehicle = vehicleInstance(inst, visits, fleetSize);
            Solution sequence;
            switch (method)
            {
            case RoutingMethod::NearestNeighbour: sequence = nearestNeighbour(vehicle); break;
            case RoutingMethod::SolomonI1: sequence = solomonI1(vehicle); break;
            case RoutingMethod::Hgs: sequence = searchSequence(vehicle, options); break;
            }

            Route ordered;
            ordered.stops.reserve(visits.size());
            std::vector<bool> placed(visits.size(), false);
            for (const Route &part : sequence.routes)
            {
                for (const Visit &stop : part.stops)
                {
                    const auto index = static_cast<std::size_t>(stop.nodeIndex) - 1;
                    if (index >= visits.size() || placed[index])
                    {
                        throw std::logic_error("sequencing must visit every parcel of the vehicle exactly once");
                    }
                    placed[index] = true;
                    ordered.stops.push_back(visits[index]);
                }
            }
            if (ordered.stops.size() != visits.size())
            {
                throw std::logic_error("sequencing must visit every parcel of the vehicle exactly once");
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
