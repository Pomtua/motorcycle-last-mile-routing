import argparse
import concurrent.futures
import csv
import json
import math
import os
import sys
import requests
import numpy as np
import hashlib
from dotenv import dotenv_values
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from tqdm import tqdm

STANDARD_POOL_PATH = 'data/master_pool/refined_coordinates.csv'
LARGE_POOL_PATH = 'data/master_pool/refined_coordinates-large.csv'
MAX_INLINE_MATRIX_N = 1000
MATRIX_BLOCK_SIZE = 500

SIZES = [20, 50, 100, 200, 500, 1000]
SPATIAL_CLASSES = ['R', 'C', 'RC']
DEMAND_CLASSES = ['D1', 'D2', 'D3', 'D4']
TIME_WINDOWS = {
    'tight': (1800.0, 3600.0),
    'loose': (5400.0, 14400.0)
}


class InstanceGenerator:
    def __init__(self, seed, master_pool_path, depot_pool_path=None):
        self.rng = np.random.default_rng(seed)
        self.master_pool_path = master_pool_path
        self.depot_pool_path = depot_pool_path or master_pool_path
        self.pool = []
        self.pool_by_id = {}
        self.http_session = requests.Session()
        self.http_session.mount('http://', HTTPAdapter(
            pool_maxsize=16, max_retries=Retry(total=5, backoff_factor=1, allowed_methods={'GET'})
        ))
        self.osrm_base_url = os.environ.get(
            "OSRM_BASE_URL", "http://localhost:5000"
        ).rstrip("/")
        self.osrm_dataset_id = (
            os.environ.get("OSRM_DATASET_ID") or dotenv_values().get("OSRM_DATASET_ID") or ""
        ).strip()
        self.pop_eps = 1.0
        self.service_times = {
            "house": 120,
            "apartments": 240,
            "residential": 150,
            "office": 180,
            "retail": 300,
            "school": 240,
            "university": 240,
            "hospital": 300
        }

    @staticmethod
    def read_pool(path):
        with open(path, mode='r', encoding='utf-8') as f:
            reader = csv.DictReader(f, skipinitialspace=True)
            pool = [{k.strip(): v.strip() for k, v in r.items() if k is not None} for r in reader]
        for r in pool:
            r['lng'] = float(r['snapped_lng'])
            r['lat'] = float(r['snapped_lat'])
            r['worldpop'] = float(r.get('worldpop', 0.0))
        return pool

    def load_coordinates(self):
        self.pool = self.read_pool(self.master_pool_path)
        self.depot_pool = (
            self.pool if self.depot_pool_path == self.master_pool_path
            else self.read_pool(self.depot_pool_path)
        )
        self.pool_by_id = {r['osm_id']: r for r in self.pool}

        pop_values = np.array([r['worldpop'] for r in self.pool], dtype=np.float64)
        non_zero = pop_values[pop_values > 0]
        min_pos = float(non_zero.min()) if len(non_zero) > 0 else 1.0
        self.pop_eps = min_pos * 0.5

    def _get_candidate_weights(self, candidates):
        raw = np.array([c['worldpop'] for c in candidates], dtype=np.float64)
        log_vals = np.log10(raw + self.pop_eps)
        weights = log_vals - log_vals.min() + 1e-6
        total = weights.sum()
        if total <= 0:
            return np.ones(len(candidates)) / len(candidates)
        return weights / total

    def _sample_weighted_candidates(self, candidates, n):
        if not candidates or n <= 0:
            return []
        n_sample = min(n, len(candidates))
        probs = self._get_candidate_weights(candidates)
        indices = self.rng.choice(len(candidates), size=n_sample, replace=False, p=probs)
        return [candidates[i] for i in indices]

    def select_depot(self):
        candidates = [r for r in self.depot_pool if r['type'] in ('office', 'retail')]
        if not candidates:
            candidates = self.depot_pool
        lats = [r['lat'] for r in self.depot_pool]
        lngs = [r['lng'] for r in self.depot_pool]
        c_lat = sum(lats) / len(lats)
        c_lng = sum(lngs) / len(lngs)
        return min(
            candidates,
            key=lambda r: (r['lat'] - c_lat)**2 + (r['lng'] - c_lng)**2
        )

    def sample_customers(self, n, spatial_class, depot):
        candidates = [r for r in self.pool if r['osm_id'] != depot['osm_id']]
        if spatial_class == 'R':
           return self._sample_weighted_candidates(candidates, n)
        elif spatial_class == 'C':
            s = max(1, int(math.ceil(n / 25)))
            seed_probs = self._get_candidate_weights(candidates)
            seed_indices = self.rng.choice(len(candidates), size=s, replace=False, p=seed_probs)
            seeds = [candidates[i] for i in seed_indices]
            clusters = [[] for _ in range(s)]
            for r in candidates:
                closest_idx, dist = min(
                    ((idx, math.sqrt((r['lat'] - seed['lat'])**2 + (r['lng'] - seed['lng'])**2))
                        for idx, seed in enumerate(seeds)),
                    key=lambda x: x[1]
                )
                pop_log_weight = np.log10(r['worldpop'] + self.pop_eps)
                prob = math.exp(-dist / 0.05) * pop_log_weight
                clusters[closest_idx].append((prob, r))
            sampled = []
            per_cluster = n // s
            for idx in range(s):
                cluster_candidates = clusters[idx]
                cluster_candidates.sort(key=lambda x: x[0], reverse=True)
                candidates_only = [x[1] for x in cluster_candidates[:per_cluster * 3]]
                if candidates_only:
                    sampled_from_cluster = self._sample_weighted_candidates(candidates_only, min(len(candidates_only), per_cluster))
                    sampled.extend(sampled_from_cluster)

            if len(sampled) < n:
                rem = n - len(sampled)
                sampled_ids = {r['osm_id'] for r in sampled}
                remaining_candidates = [r for r in candidates if r['osm_id'] not in sampled_ids]
                sampled.extend(self._sample_weighted_candidates(remaining_candidates, rem))
            return sampled[:n]
        elif spatial_class == 'RC':
            n_c = n // 2
            n_r = n - n_c
            sampled_c = self.sample_customers(n_c, 'C', depot)
            sampled_c_ids = {r['osm_id'] for r in sampled_c}
            remaining_candidates = [r for r in candidates if r['osm_id'] not in sampled_c_ids]
            sampled_r = self._sample_weighted_candidates(remaining_candidates, n_r)
            return sampled_c + sampled_r

    def _clipped_normal(self, mean, std, low, high):
        x = self.rng.normal(mean, std)
        return max(low, min(high, x))

    def generate_demands(self, customers, demand_class, w_max, v_max):
        demands = []
        n = len(customers)
        for i in range(n):
            category = self.rng.choice(
                ["TEXTILE_AND_SOFT_GOODS", "CONSUMER_PACKAGED_GOODS", "DENSE_COMMODITIES"],
                p=[0.3, 0.5, 0.2]
            )

            if category == "TEXTILE_AND_SOFT_GOODS":
                rho = self._clipped_normal(120.0, 30.0, 50.0, 200.0)
            elif category == "CONSUMER_PACKAGED_GOODS":
                rho = self._clipped_normal(400.0, 100.0, 150.0, 700.0)
            else:
                rho = self._clipped_normal(800.0, 150.0, 400.0, 1400.0)

            packing_efficiency = self.rng.uniform(0.35, 0.75)

            if demand_class == 'D1':
                phi = self.rng.uniform(0.01, 0.10)
            elif demand_class == 'D2':
                phi = self.rng.uniform(0.10, 0.30)
            elif demand_class == 'D3':
                phi = self.rng.uniform(0.10, 0.90)
            elif demand_class == 'D4':
                phi = self.rng.uniform(0.70, 1.30)
            else:
                phi = self.rng.uniform(0.10, 0.50)

            c_effective = min(w_max, v_max * packing_efficiency * rho)
            w = phi * c_effective
            vol = (w / rho) / packing_efficiency

            demands.append({
                'osm_id': customers[i]['osm_id'],
                'weight': round(w, 2),
                'volume': round(vol, 4)
            })
        return demands

    @staticmethod
    def validate_osrm_matrix(matrix, expected_size, label):
        if (
            not isinstance(matrix, list) or
            len(matrix) != expected_size or
            any(
                not isinstance(row, list) or len(row) != expected_size
                for row in matrix
            )
        ):
            raise ValueError(
                f"{label} must be a {expected_size}x{expected_size} matrix"
            )
        for i, row in enumerate(matrix):
            for j, value in enumerate(row):
                if (
                    isinstance(value, bool) or
                    not isinstance(value, (int, float)) or
                    not math.isfinite(value) or
                    value < 0.0
                ):
                    raise ValueError(
                        f"{label}[{i}][{j}] must be finite and >= 0; got {value!r}"
                    )
                if i == j and value != 0.0:
                    raise ValueError(f"{label}[{i}][{j}] must be zero")

    def call_osrm_table(self, locations):
        if not self.osrm_dataset_id:
            raise ValueError("OSRM_DATASET_ID must identify the graph and OSRM build")
        if not locations:
            raise ValueError("OSRM table requires at least one location")

        coords_str = ";".join([f"{loc['lng']},{loc['lat']}" for loc in locations])
        request_metadata = {
            'schema_version': 1,
            'base_url': self.osrm_base_url,
            'profile': 'motorcycle',
            'dataset_id': self.osrm_dataset_id,
            'coordinates': coords_str
        }
        cache_key = hashlib.sha256(
            json.dumps(
                request_metadata, sort_keys=True, separators=(',', ':')
            ).encode('utf-8')
        ).hexdigest()
        cache_path = f"infra/osrm/cache/{cache_key}.json"

        if os.path.exists(cache_path):
            with open(cache_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict) or data.get('request') != request_metadata:
                raise ValueError(f"OSRM cache metadata mismatch: {cache_path}")
        else:
            url = (
                f"{self.osrm_base_url}/table/v1/motorcycle/{coords_str}"
                "?annotations=duration,distance"
            )
            response = self.http_session.get(url, timeout=60)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or data.get('code') != 'Ok':
                raise ValueError("OSRM table response must contain code=Ok")
            data = {
                'request': request_metadata,
                'durations': data.get('durations'),
                'distances': data.get('distances')
            }

        self.validate_osrm_matrix(data.get('durations'), len(locations), 'durations')
        self.validate_osrm_matrix(data.get('distances'), len(locations), 'distances')

        if not os.path.exists(cache_path):
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            with open(cache_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, allow_nan=False)
        return data['durations'], data['distances']

    def fetch_table_block(self, all_locations, rows, columns):
        same = rows == columns
        sources = all_locations[rows]
        destinations = all_locations[columns]
        locations = sources if same else sources + destinations
        coords_str = ";".join([f"{loc['lng']},{loc['lat']}" for loc in locations])
        params = {'annotations': 'duration,distance'}
        if not same:
            params['sources'] = ";".join(str(i) for i in range(len(sources)))
            params['destinations'] = ";".join(str(i) for i in range(len(sources), len(locations)))
        response = self.http_session.get(
            f"{self.osrm_base_url}/table/v1/motorcycle/{coords_str}?"
            + "&".join(f"{key}={value}" for key, value in params.items()),
            timeout=600
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or data.get('code') != 'Ok':
            raise ValueError("OSRM table response must contain code=Ok")
        blocks = []
        for label in ('durations', 'distances'):
            block = np.array(data.get(label), dtype=np.float64)
            if block.shape != (len(sources), len(destinations)):
                raise ValueError(f"{label} block must be {len(sources)}x{len(destinations)}; got {block.shape}")
            if not np.isfinite(block).all() or (block < 0.0).any():
                raise ValueError(f"{label} block must be finite and >= 0")
            if same and np.diagonal(block).any():
                raise ValueError(f"{label} diagonal must be zero")
            blocks.append(block)
        return blocks

    def matrix_file(self, locations, matrix_dir):
        if not self.osrm_dataset_id:
            raise ValueError("OSRM_DATASET_ID must identify the graph and OSRM build")
        size = len(locations)
        key = hashlib.sha256(json.dumps({
            'base_url': self.osrm_base_url,
            'profile': 'motorcycle',
            'dataset_id': self.osrm_dataset_id,
            'coordinates': [[loc['lng'], loc['lat']] for loc in locations]
        }, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()[:16]
        path = os.path.join(matrix_dir, f"n{size - 1}-{key}.bin")
        if os.path.exists(path):
            return path

        os.makedirs(matrix_dir, exist_ok=True)
        partial = f"{path}.{os.getpid()}.partial"
        try:
            matrices = np.memmap(partial, dtype='<f8', mode='w+', shape=(2, size, size))
            bounds = np.linspace(0, size, math.ceil(size / MATRIX_BLOCK_SIZE) + 1).astype(int).tolist()
            ranges = [slice(start, end) for start, end in zip(bounds, bounds[1:])]
            pairs = [(rows, columns) for rows in ranges for columns in ranges]
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as executor:
                blocks = executor.map(lambda pair: self.fetch_table_block(locations, *pair), pairs)
                progress = tqdm(zip(pairs, blocks), total=len(pairs), desc=f"OSRM n={size - 1}", leave=False)
                for (rows, columns), (durations, distances) in progress:
                    matrices[0, rows, columns] = durations
                    matrices[1, rows, columns] = distances
            matrices.flush()
            del matrices
            os.replace(partial, path)
        finally:
            if os.path.exists(partial):
                os.remove(partial)
        return path

    def travel_matrices(self, locations, matrix_dir):
        if len(locations) - 1 <= MAX_INLINE_MATRIX_N:
            durations, distances = self.call_osrm_table(locations)
            return durations, distances, None
        path = self.matrix_file(locations, matrix_dir)
        size = len(locations)
        matrices = np.memmap(path, dtype='<f8', mode='r', shape=(2, size, size))
        return matrices[0], matrices[1], path

    def split_value(self, total_val, m, precision):
        scale = 10**precision
        total_val_scaled = int(round(total_val * scale))
        base_scaled = total_val_scaled // m
        remainder = total_val_scaled % m
        chunks_scaled = [base_scaled] * m
        for i in range(remainder):
            chunks_scaled[i] += 1
        return [c / scale for c in chunks_scaled]

    def split_chunks(self, w, v, w_max, v_max):
        w_scaled = int(round(w * 100))
        v_scaled = int(round(v * 10000))
        w_cap = int(math.floor(w_max * 100))
        v_cap = int(math.floor(v_max * 10000))
        if w_scaled == 0:
            if v > 0.0:
                raise ValueError("a customer with volume demand must also have weight demand")
            return 1, [0.0], [0.0]
        volume_per_unit = v / w_scaled

        w_full = w_cap if w_cap * v_scaled <= v_cap * w_scaled else (w_scaled * v_cap) // v_scaled
        if w_full <= 0:
            raise ValueError("a customer's volume per kilogram leaves no room for 0.01 kg in one vehicle")
        m = max(1, -(-w_scaled // w_full))

        w_chunks = [w_full] * (m - 1) + [w_scaled - w_full * (m - 1)]
        v_chunks = [c * volume_per_unit for c in w_chunks] if m > 1 else [v]
        return m, [c / 100.0 for c in w_chunks], v_chunks
    
    def generate_reference_routes(self, customers, demands, distances, w_max, v_max, alpha):
        visits = []
        for d in demands:
            w = d['weight']
            v = d['volume']
            m, w_chunks, v_chunks = self.split_chunks(w, v, w_max, v_max)
            for chunk_idx in range(m):
                visits.append({
                    'osm_id': d['osm_id'],
                    'original_weight': w,
                    'original_volume': v,
                    'weight': w_chunks[chunk_idx],
                    'volume': v_chunks[chunk_idx],
                    'chunk_idx': chunk_idx,
                    'total_chunks': m
                })
        cust_id_to_idx = {c['osm_id']: i for i, c in enumerate(customers)}
        for v in visits:
            v['cust_index'] = cust_id_to_idx[v['osm_id']]

        weights = np.array([v['weight'] for v in visits], dtype=np.float64)
        volumes = np.array([v['volume'] for v in visits], dtype=np.float64)
        location_of = np.array([v['cust_index'] + 1 for v in visits], dtype=np.int64)
        unvisited = np.ones(len(visits), dtype=bool)

        routes = []
        while unvisited.any():
            current_route = []
            curr_w = 0.0
            curr_v = 0.0
            curr_loc_idx = 0
            candidates = np.flatnonzero(unvisited)
            while candidates.size > 0:
                row = np.asarray(distances[curr_loc_idx])
                best = int(candidates[np.argmin(row[location_of[candidates]])])
                current_route.append(visits[best])
                unvisited[best] = False
                curr_w += visits[best]['weight']
                curr_v += visits[best]['volume']
                curr_loc_idx = int(location_of[best])
                candidates = candidates[
                    (location_of[candidates] != curr_loc_idx)
                    & (curr_w + weights[candidates] <= alpha * w_max)
                    & (curr_v + volumes[candidates] <= alpha * v_max)
                ]
            routes.append(current_route)
        return routes

    def simulate_and_refine_routes(self, routes, durations, horizon):
        refined_routes = []
        for r in routes:
            segments = []
            curr_seg = []
            curr_t = 0.0
            prev_loc_idx = 0
            for visit in r:
                loc_idx = visit['cust_index'] + 1
                travel_t = durations[prev_loc_idx][loc_idx]
                cust_type = self.pool_by_id[visit['osm_id']]['type']
                serv_t = self.service_times.get(cust_type, 180)
                arrival_t = curr_t + travel_t
                return_t = arrival_t + serv_t + durations[loc_idx][0]
                if return_t <= horizon:
                    curr_seg.append((visit, arrival_t))
                    curr_t = arrival_t + serv_t
                    prev_loc_idx = loc_idx
                else:
                    if curr_seg:
                        segments.append(curr_seg)
                    curr_seg = [(visit, durations[0][loc_idx])]
                    curr_t = durations[0][loc_idx] + serv_t
                    prev_loc_idx = loc_idx
            if curr_seg:
                segments.append(curr_seg)
            refined_routes.extend(segments)
        return refined_routes

    def generate_time_windows(self, refined_routes, customers, delta_min, delta_max, horizon):
        arrival_map = {}
        for r in refined_routes:
            for visit, arr_t in r:
                osm_id = visit['osm_id']
                if osm_id not in arrival_map:
                    arrival_map[osm_id] = []
                arrival_map[osm_id].append(arr_t)
        time_windows = {}
        for osm_id, arrivals in arrival_map.items():
            t_min = min(arrivals)
            t_max = max(arrivals)
            span = t_max - t_min
            base_width = self.rng.uniform(delta_min, delta_max)
            width = max(base_width, span)
            slack = width - span
            theta = self.rng.uniform(0.0, 1.0)
            a = max(0.0, t_min - theta * slack)
            b = min(horizon, a + width)
            if b < t_max:
                b = t_max
                a = max(0.0, b - width)
            a_quant = 300 * math.floor(a / 300)
            b_quant = min(int(horizon), 300 * math.ceil(b / 300))
            time_windows[osm_id] = {
                'tw_start': int(a_quant),
                'tw_end': int(b_quant)
            }
        return time_windows

    def calculate_difficulty_metrics(self, depot, customers, demands, time_windows, fleet_size, durations, distances, refined_routes, horizon, w_max,
v_max):
        total_w = sum(d['weight'] for d in demands)
        total_v = sum(d['volume'] for d in demands)
        load_f = total_w / (fleet_size * w_max) if fleet_size > 0 else 0.0
        vol_f = total_v / (fleet_size * v_max) if fleet_size > 0 else 0.0
        tw_tights = []
        for osm_id, tw in time_windows.items():
            tw_tights.append((tw['tw_end'] - tw['tw_start']) / horizon)
        mean_tw_tight = sum(tw_tights) / len(tw_tights) if tw_tights else 0.0

        total_osrm_dist = 0.0
        total_eucl_dist = 0.0
        for idx, c in enumerate(customers):
            d_osrm = distances[0][idx + 1]
            dy = (c['lat'] - depot['lat']) * 111300
            dx = (c['lng'] - depot['lng']) * 111300 * math.cos(math.radians(depot['lat']))
            d_eucl = math.sqrt(dx**2 + dy**2)
            total_osrm_dist += d_osrm
            total_eucl_dist += d_eucl

        circuity_factor = total_osrm_dist / total_eucl_dist if total_eucl_dist > 0 else 1.0

        ref_cost = 0.0
        for r in refined_routes:
            prev_idx = 0
            for visit, _ in r:
                curr_idx = visit['cust_index'] + 1
                ref_cost += distances[prev_idx][curr_idx]
                prev_idx = curr_idx
            ref_cost += distances[prev_idx][0]
        return {
            'load_factor': round(load_f, 4),
            'volume_factor': round(vol_f, 4),
            'tw_tightness': round(mean_tw_tight, 4),
            'circuity_factor': round(circuity_factor, 4),
            'reference_cost': round(ref_cost, 2)
        }

    def validate_instance(self, depot, customers, demands, time_windows, fleet_size, durations, distances, refined_routes, horizon, w_max, v_max):
        customer_demands = {d['osm_id']: d['weight'] for d in demands}
        customer_volumes = {d['osm_id']: d['volume'] for d in demands}
        served_weights = {d['osm_id']: 0.0 for d in demands}
        served_volumes = {d['osm_id']: 0.0 for d in demands}
        for r in refined_routes:
            r_w = 0.0
            r_v = 0.0
            for visit, _ in r:
                r_w += visit['weight']
                r_v += visit['volume']
                served_weights[visit['osm_id']] += visit['weight']
                served_volumes[visit['osm_id']] += visit['volume']
            if r_w > w_max:
                raise Exception("Route weight exceeds limit")
            if r_v > v_max + 1e-9:
                raise Exception("Route volume exceeds limit")
        for osm_id, w in customer_demands.items():
            if abs(w - served_weights[osm_id]) > 1e-9:
                raise Exception("Served weight does not match demand")
        for osm_id, v in customer_volumes.items():
            if abs(v - served_volumes[osm_id]) > 1e-9:
                raise Exception("Served volume does not match demand")
        for r in refined_routes:
            curr_t = 0.0
            prev_loc_idx = 0
            for visit, expected_arr in r:
                loc_idx = visit['cust_index'] + 1
                travel_t = durations[prev_loc_idx][loc_idx]
                arrival_t = curr_t + travel_t
                if abs(arrival_t - expected_arr) > 1.0:
                    raise Exception("Arrival time mismatch")
                cust_type = self.pool_by_id[visit['osm_id']]['type']
                serv_t = self.service_times.get(cust_type, 180)
                tw = time_windows[visit['osm_id']]
                if arrival_t < tw['tw_start'] - 300 or arrival_t > tw['tw_end'] + 300:
                    raise Exception("Time window violation")
                curr_t = arrival_t + serv_t
                prev_loc_idx = loc_idx
            return_t = curr_t + durations[prev_loc_idx][0]
            if return_t > horizon + 1.0:
                raise Exception("Route duration exceeds horizon")
        if len(refined_routes) > fleet_size:
            raise Exception("More routes than fleet size")

    def run(self, config, output_path):
        self.rng = np.random.default_rng(config['seed'])
        self.load_coordinates()
        depot = self.select_depot()
        customers = self.sample_customers(config['n'], config['spatial_class'], depot)
        demands = self.generate_demands(customers, config['demand_class'], config['w_max'], config['v_max'])
        output_dir = os.path.dirname(output_path)
        durations, distances, matrix_path = self.travel_matrices(
            [depot] + customers, os.path.join(output_dir, 'matrices')
        )
        routes = self.generate_reference_routes(
            customers, demands, distances, config['w_max'], config['v_max'], config['alpha']
        )
        refined_routes = self.simulate_and_refine_routes(routes, durations, config['horizon'])
        time_windows = self.generate_time_windows(
            refined_routes, customers, config['delta_min'], config['delta_max'], config['horizon']
        )
        fleet_size = int(math.ceil(config['beta'] * len(refined_routes)))
        self.validate_instance(
            depot, customers, demands, time_windows, fleet_size, durations, distances, refined_routes, config['horizon'], config['w_max'],
            config['v_max']
        )
        diff_metrics = self.calculate_difficulty_metrics(
            depot, customers, demands, time_windows, fleet_size, durations, distances, refined_routes, config['horizon'], config['w_max'],
            config['v_max']
        )
        nodes = []
        nodes.append({
            'osm_id': depot['osm_id'],
            'type': depot['type'],
            'lng': depot['lng'],
            'lat': depot['lat'],
            'demand_weight': 0.0,
            'demand_volume': 0.0,
            'tw_start': 0,
            'tw_end': int(config['horizon']),
            'service_time': 0
        })
        demand_of = {d['osm_id']: d for d in demands}
        for c in customers:
            d = demand_of[c['osm_id']]
            tw = time_windows[c['osm_id']]
            st = self.service_times.get(c['type'], 180)
            nodes.append({
                'osm_id': c['osm_id'],
                'type': c['type'],
                'lng': c['lng'],
                'lat': c['lat'],
                'demand_weight': d['weight'],
                'demand_volume': d['volume'],
                'tw_start': tw['tw_start'],
                'tw_end': tw['tw_end'],
                'service_time': st
            })
        instance_data = {
            'meta': {
                'seed': config['seed'],
                'n': config['n'],
                'spatial_class': config['spatial_class'],
                'demand_class': config['demand_class'],
                'w_max': config['w_max'],
                'v_max': config['v_max'],
                'horizon': config['horizon'],
                'difficulty': diff_metrics
            },
            'fleet': {
                'size': fleet_size,
                'weight_capacity': config['w_max'],
                'volume_capacity': config['v_max']
            },
            'nodes': nodes
        }
        if matrix_path is None:
            instance_data['duration_matrix'] = durations
            instance_data['distance_matrix'] = distances
        else:
            instance_data['matrix_file'] = os.path.relpath(matrix_path, output_dir)
        os.makedirs(output_dir, exist_ok=True)
        solution_data = {
            'routes': [
                [{'osm_id': visit['osm_id'], 'chunk_idx': visit['chunk_idx'], 'weight': visit['weight']} for visit, _ in r]
                for r in refined_routes
            ]
        }
        solution_path = output_path.replace('_instance.json', '_solution.json')
        with open(solution_path, 'w', encoding='utf-8') as f:
            json.dump(solution_data, f, indent=2)
        partial_path = output_path + '.partial'
        with open(partial_path, 'w', encoding='utf-8') as f:
            json.dump(instance_data, f, indent=2)
        os.replace(partial_path, output_path)


def pool_path_for(n):
    return STANDARD_POOL_PATH if n <= MAX_INLINE_MATRIX_N else LARGE_POOL_PATH


def make_generator(config):
    return InstanceGenerator(
        seed=config['seed'],
        master_pool_path=pool_path_for(config['n']),
        depot_pool_path=STANDARD_POOL_PATH
    )


def run_task(task):
    config, filepath = task
    try:
        make_generator(config).run(config, filepath)
        return None
    except Exception as e:
        return str(e) or type(e).__name__


def build_tasks(args):
    tasks = []
    for n in args.sizes:
        for sp in SPATIAL_CLASSES:
            for dm in DEMAND_CLASSES:
                for tw_name, (d_min, d_max) in TIME_WINDOWS.items():
                    if args.configs and f"{sp}_{dm}_{tw_name}" not in args.configs:
                        continue
                    for seed in args.seeds:
                        config = {
                            'seed': seed,
                            'n': n,
                            'spatial_class': sp,
                            'demand_class': dm,
                            'w_max': 50.0,
                            'v_max': 0.125,
                            'horizon': 28800.0,
                            'alpha': 0.85,
                            'beta': 1.1,
                            'delta_min': d_min,
                            'delta_max': d_max
                        }
                        filename = f"{sp}_{dm}_n{n}_{tw_name}_s{seed}_instance.json"
                        tasks.append((config, os.path.join(args.output_dir, filename)))
    return tasks


def fetch_matrices(tasks):
    unique_sets = {}
    for config, filepath in tasks:
        unique_sets.setdefault((config['n'], config['spatial_class'], config['seed']), (config, filepath))

    generators = {}
    for config, filepath in tqdm(unique_sets.values(), desc="Fetching OSRM matrices"):
        pool_path = pool_path_for(config['n'])
        if pool_path not in generators:
            generators[pool_path] = make_generator(config)
            generators[pool_path].load_coordinates()
        generator = generators[pool_path]
        generator.rng = np.random.default_rng(config['seed'])
        depot = generator.select_depot()
        customers = generator.sample_customers(config['n'], config['spatial_class'], depot)
        generator.travel_matrices([depot] + customers, os.path.join(os.path.dirname(filepath), 'matrices'))


def parse_arguments():
    all_configs = [f"{sp}_{dm}_{tw}" for sp in SPATIAL_CLASSES for dm in DEMAND_CLASSES for tw in TIME_WINDOWS]
    parser = argparse.ArgumentParser(description="Generate benchmark instances from the master pool and OSRM.")
    parser.add_argument('--sizes', type=int, nargs='+', default=SIZES, help="Customer counts")
    parser.add_argument('--seeds', type=int, nargs='+', default=[42, 43, 44], help="Instance seeds")
    parser.add_argument('--configs', nargs='+', choices=all_configs, metavar='CONFIG',
                        help="Only these configurations, e.g. RC_D1_loose (default all 24)")
    parser.add_argument('--output-dir', default='data/instances')
    parser.add_argument('--jobs', type=int, default=os.cpu_count(), help="Instances to generate at the same time")
    parser.add_argument('--overwrite', action='store_true', help="Regenerate instances that already exist")
    return parser.parse_args()


def main():
    args = parse_arguments()
    selected = build_tasks(args)
    tasks = [task for task in selected if args.overwrite or not os.path.exists(task[1])]
    print(f"{len(selected)} instances selected, {len(selected) - len(tasks)} already exist")
    if not tasks:
        return 0

    for path in {STANDARD_POOL_PATH} | {pool_path_for(config['n']) for config, _ in tasks}:
        if not os.path.exists(path):
            print(f"ERROR: master pool not found: {path}", file=sys.stderr)
            return 2

    fetch_matrices(tasks)

    failed = {}
    with concurrent.futures.ProcessPoolExecutor(max_workers=max(1, args.jobs)) as executor:
        futures = {executor.submit(run_task, task): task[1] for task in tasks}
        for future in tqdm(concurrent.futures.as_completed(futures), total=len(futures), desc="Generating instances"):
            error = future.result()
            if error is not None:
                failed[os.path.basename(futures[future])] = error

    print(f"Generated {len(tasks) - len(failed)} of {len(tasks)} instances in {args.output_dir}")
    for filename, error in sorted(failed.items()):
        print(f"  FAILED {filename}: {error}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
