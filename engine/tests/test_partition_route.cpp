#include <algorithm>
#include <cstddef>
#include <utility>
#include <vector>

#include "hgs/test_support.hpp"
#include "router/nearest_neighbour.hpp"
#include "router/partition_route.hpp"
#include "router/solomon_i1.hpp"
#include "router/validate.hpp"

using hgs_test::expect;
using router::RoutingMethod;

namespace
{
    constexpr router::SequencingOptions kQuick{0.002, 42};

    std::vector<std::pair<int, double>> parcels(const router::Route &route)
    {
        std::vector<std::pair<int, double>> result;
        for (const router::Visit &stop : route.stops)
        {
            result.emplace_back(stop.nodeIndex, stop.weight);
        }
        return result;
    }

    bool sameOrder(const router::Solution &a, const router::Solution &b)
    {
        return std::equal(a.routes.begin(), a.routes.end(), b.routes.begin(), b.routes.end(),
                          [](const router::Route &x, const router::Route &y) { return parcels(x) == parcels(y); });
    }

    bool sameParcelsPerVehicle(const router::Solution &a, const router::Solution &b)
    {
        return std::equal(a.routes.begin(), a.routes.end(), b.routes.begin(), b.routes.end(),
                          [](const router::Route &x, const router::Route &y)
                          {
                              auto left = parcels(x);
                              auto right = parcels(y);
                              std::sort(left.begin(), left.end());
                              std::sort(right.begin(), right.end());
                              return left == right;
                          });
    }

    void testCombinationsOnRandomInstances()
    {
        bool ownSequenceReproduced = true;
        bool parcelsStay = true;
        bool searchNeverWorse = true;
        std::size_t onTimeComparisons = 0;
        for (std::uint32_t seed = 900; seed < 905; ++seed)
        {
            const router::Instance inst =
                hgs_test::makeRandomInstance(seed, {.customers = 40, .minWindow = 7200.0, .maxWindow = 14400.0});
            const router::Solution nn = router::nearestNeighbour(inst);
            const router::Solution i1 = router::solomonI1(inst);
            ownSequenceReproduced = ownSequenceReproduced &&
                                    sameOrder(nn, sequenceVehicles(inst, nn, RoutingMethod::NearestNeighbour)) &&
                                    sameOrder(i1, sequenceVehicles(inst, i1, RoutingMethod::SolomonI1));

            for (const router::Solution *partition : {&nn, &i1})
            {
                for (const RoutingMethod method :
                     {RoutingMethod::NearestNeighbour, RoutingMethod::SolomonI1, RoutingMethod::Hgs})
                {
                    parcelsStay = parcelsStay &&
                                  sameParcelsPerVehicle(*partition, router::sequenceVehicles(inst, *partition, method, kQuick));
                }
                const router::ServiceSummary rebuilt =
                    router::summarizeService(inst, router::sequenceVehicles(inst, *partition, RoutingMethod::SolomonI1, kQuick));
                if (rebuilt.lateStops == 0 && rebuilt.lateReturns == 0)
                {
                    ++onTimeComparisons;
                    const router::Solution searched = router::sequenceVehicles(inst, *partition, RoutingMethod::Hgs, kQuick);
                    searchNeverWorse = searchNeverWorse &&
                                       router::summarizeService(inst, searched).distance <= rebuilt.distance + 1e-6 &&
                                       router::validate(inst, searched).feasible;
                }
            }
        }
        expect(ownSequenceReproduced, "NN and I1 must reproduce their own order on their own partition");
        expect(parcelsStay, "sequencing must keep every parcel on its vehicle");
        expect(onTimeComparisons > 0, "some I1 sequences must be on time so HGS can be compared with them");
        expect(searchNeverWorse, "HGS starts from the I1 order, so it must stay on time and never be longer than an on-time I1 order");
    }

    void testLateStopsAreCounted()
    {
        router::Instance inst;
        inst.n = 2;
        inst.horizon = 1000.0;
        inst.fleet = {2, 10.0, 1.0};
        inst.nodes.resize(3);
        inst.nodes[0].twEnd = 1000;
        inst.nodes[1].demandWeight = 1.0;
        inst.nodes[1].demandVolume = 0.1;
        inst.nodes[1].twStart = 50;
        inst.nodes[1].twEnd = 1000;
        inst.nodes[2].demandWeight = 1.0;
        inst.nodes[2].demandVolume = 0.1;
        inst.nodes[2].twEnd = 30;
        inst.distanceMatrix = {{0.0, 10.0, 20.0}, {10.0, 0.0, 20.0}, {20.0, 20.0, 0.0}};
        inst.durationMatrix = inst.distanceMatrix;

        router::Solution partition;
        partition.routes.push_back(router::Route{{{2, 0, 1, 1.0, 0.1}, {1, 0, 1, 1.0, 0.1}}});
        const auto lateStops = [&](RoutingMethod method)
        {
            return router::summarizeService(inst, router::sequenceVehicles(inst, partition, method, kQuick)).lateStops;
        };
        expect(router::summarizeService(inst, partition).lateStops == 0, "the hand-made partition must be on time");
        expect(lateStops(RoutingMethod::NearestNeighbour) == 1, "NN must visit the near stop first and miss the tight window");
        expect(lateStops(RoutingMethod::SolomonI1) == 0, "I1 must start from the far stop and stay on time");
        expect(lateStops(RoutingMethod::Hgs) == 0, "HGS must keep the on-time I1 order on time");
    }
}

int main()
{
    testCombinationsOnRandomInstances();
    testLateStopsAreCounted();
    return hgs_test::finish("partition_route");
}
