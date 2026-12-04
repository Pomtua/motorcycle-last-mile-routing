#include "router/instance_io.hpp"

#include <bit>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <utility>
#include <vector>

namespace router
{
    namespace
    {
        Instance readWithoutMatrices(const nlohmann::json &j)
        {
            Instance inst;

            const auto &meta = j.at("meta");
            inst.seed = meta.at("seed").get<int>();
            inst.n = meta.at("n").get<int>();
            inst.horizon = meta.at("horizon").get<double>();

            const auto &fleet = j.at("fleet");
            inst.fleet.size = fleet.at("size").get<int>();
            inst.fleet.weightCapacity = fleet.at("weight_capacity").get<double>();
            inst.fleet.volumeCapacity = fleet.at("volume_capacity").get<double>();

            const auto &nodesJson = j.at("nodes");
            inst.nodes.reserve(nodesJson.size());
            for (const auto &nj : nodesJson)
            {
                Node node;
                node.osmId = nj.at("osm_id").get<std::string>();
                node.type = nj.at("type").get<std::string>();
                node.lng = nj.at("lng").get<double>();
                node.lat = nj.at("lat").get<double>();
                node.demandWeight = nj.at("demand_weight").get<double>();
                node.demandVolume = nj.at("demand_volume").get<double>();
                node.twStart = nj.at("tw_start").get<int>();
                node.twEnd = nj.at("tw_end").get<int>();
                node.serviceTime = nj.at("service_time").get<int>();
                inst.nodes.push_back(std::move(node));
            }

            return inst;
        }

        void checkDimensions(const Instance &inst, const std::string &source)
        {
            const std::size_t expectedSize = static_cast<std::size_t>(inst.n) + 1;
            if (inst.nodes.size() != expectedSize)
            {
                throw std::runtime_error(
                    "loadInstance: nodes.size()=" + std::to_string(inst.nodes.size()) +
                    " but meta.n+1=" + std::to_string(expectedSize) + " in " + source);
            }
            if (inst.durationMatrix.size() != expectedSize || inst.distanceMatrix.size() != expectedSize)
            {
                throw std::runtime_error("loadInstance: matrix dimensions do not match nodes.size() in " + source);
            }
            for (std::size_t row = 0; row < expectedSize; ++row)
            {
                if (inst.durationMatrix[row].size() != expectedSize || inst.distanceMatrix[row].size() != expectedSize)
                {
                    throw std::runtime_error("loadInstance: matrix row " + std::to_string(row) +
                                             " does not have nodes.size() columns in " + source);
                }
            }
        }

        std::vector<std::vector<double>> readMatrix(std::ifstream &file, std::size_t size)
        {
            std::vector<std::vector<double>> matrix(size, std::vector<double>(size));
            for (std::vector<double> &row : matrix)
            {
                file.read(reinterpret_cast<char *>(row.data()), static_cast<std::streamsize>(size * sizeof(double)));
            }
            return matrix;
        }

        void readMatrixFile(Instance &inst, const std::filesystem::path &path)
        {
            static_assert(std::endian::native == std::endian::little && sizeof(double) == 8);

            std::ifstream file(path, std::ios::binary);
            if (!file.is_open())
            {
                throw std::runtime_error("loadInstance: could not open matrix file: " + path.string());
            }
            const std::size_t size = inst.nodes.size();
            const std::uintmax_t expectedBytes = std::uintmax_t{2} * size * size * sizeof(double);
            if (std::filesystem::file_size(path) != expectedBytes)
            {
                throw std::runtime_error("loadInstance: matrix file does not match nodes.size(): " + path.string());
            }
            inst.durationMatrix = readMatrix(file, size);
            inst.distanceMatrix = readMatrix(file, size);
            if (!file)
            {
                throw std::runtime_error("loadInstance: could not read matrix file: " + path.string());
            }
        }
    }

    Instance loadInstance(const std::string &path)
    {
        std::ifstream file(path);
        if (!file.is_open())
        {
            throw std::runtime_error("loadInstance: could not open file: " + path);
        }

        nlohmann::json j;
        try
        {
            file >> j;
        }
        catch (const nlohmann::json::parse_error &e)
        {
            throw std::runtime_error("loadInstance: invalid JSON in " + path + ": " + e.what());
        }

        if (!j.contains("matrix_file"))
        {
            return instanceFromJson(j, path);
        }

        Instance inst = readWithoutMatrices(j);
        readMatrixFile(inst, std::filesystem::path(path).parent_path() / j.at("matrix_file").get<std::string>());
        checkDimensions(inst, path);
        return inst;
    }

    Instance instanceFromJson(const nlohmann::json &j, const std::string &source)
    {
        Instance inst = readWithoutMatrices(j);
        inst.durationMatrix = j.at("duration_matrix").get<std::vector<std::vector<double>>>();
        inst.distanceMatrix = j.at("distance_matrix").get<std::vector<std::vector<double>>>();
        checkDimensions(inst, source);
        return inst;
    }
}
