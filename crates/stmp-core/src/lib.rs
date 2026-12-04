use serde::{Deserialize, Serialize};
use std::collections::HashMap;

/// Spatial coordinate representation.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Coordinate {
    pub lat: f64,
    pub lng: f64,
}

impl Coordinate {
    pub const fn new(lat: f64, lng: f64) -> Self {
        Self { lat, lng }
    }

    /// Approximate Haversine distance in kilometers.
    pub fn distance_to(&self, other: &Coordinate) -> f64 {
        let r = 6371.0; // Earth radius in km
        let d_lat = (other.lat - self.lat).to_radians();
        let d_lng = (other.lng - self.lng).to_radians();
        let a = (d_lat / 2.0).sin().powi(2)
            + self.lat.to_radians().cos()
                * other.lat.to_radians().cos()
                * (d_lng / 2.0).sin().powi(2);
        let c = 2.0 * a.sqrt().atan2((1.0 - a).sqrt());
        r * c
    }
}

/// Lightweight H3 cell abstraction supporting index parsing and distance computation.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct H3Cell {
    pub index_hex: String,
    pub resolution: u8,
}

impl H3Cell {
    pub fn new(index_hex: impl Into<String>, resolution: u8) -> Self {
        Self {
            index_hex: index_hex.into().to_lowercase(),
            resolution,
        }
    }

    /// Parses `index_hex` into an h3o `CellIndex`.
    fn to_cell_index(&self) -> Option<h3o::CellIndex> {
        let raw = u64::from_str_radix(&self.index_hex, 16).ok()?;
        h3o::CellIndex::try_from(raw).ok()
    }

    /// Grid (k-ring) distance in cells between two H3 indices, computed with h3o.
    ///
    /// Returns `u32::MAX` when either index fails to parse, when the two cells
    /// are at different resolutions, or when h3o cannot define a grid distance
    /// between them (for example, cells on different base cells or pentagon
    /// distortion cases where the local IJ coordinate system is undefined).
    pub fn grid_distance(&self, other: &H3Cell) -> u32 {
        let (Some(a), Some(b)) = (self.to_cell_index(), other.to_cell_index()) else {
            return u32::MAX;
        };
        if a.resolution() != b.resolution() {
            return u32::MAX;
        }
        match a.grid_distance(b) {
            Ok(d) => u32::try_from(d).unwrap_or(u32::MAX),
            Err(_) => u32::MAX,
        }
    }
}

/// 1099 Independent contractor driver capacity matrix.
/// Spec: 500-1000 lbs, 15-60 cu ft, cold-chain flag, planned trajectory.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DriverCapacityMatrix {
    pub driver_id: String,
    /// Maximum payload weight in lbs (typically 500 - 1000 lbs)
    pub max_weight_lbs: f64,
    /// Available payload weight in lbs
    pub available_weight_lbs: f64,
    /// Maximum cargo volume in cu ft (typically 15 - 60 cu ft)
    pub max_volume_cuft: f64,
    /// Available cargo volume in cu ft
    pub available_volume_cuft: f64,
    /// Active cold-chain capability flag (e.g. refrigerated cooler / active freezer)
    pub cold_chain_capable: bool,
    /// Current driver location
    pub current_location: Coordinate,
    /// Current H3 cell
    pub current_cell: H3Cell,
    /// Planned trajectory waypoints with anticipated timestamps
    pub planned_trajectory: Vec<TrajectoryWaypoint>,
    /// Driver status
    pub is_online: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TrajectoryWaypoint {
    pub sequence: u32,
    pub coordinate: Coordinate,
    pub cell: H3Cell,
    pub estimated_arrival_epoch_s: u64,
}

impl DriverCapacityMatrix {
    pub fn can_accommodate(&self, request: &DeliveryRequest) -> bool {
        if !self.is_online {
            return false;
        }
        if request.requires_cold_chain && !self.cold_chain_capable {
            return false;
        }
        if request.weight_lbs > self.available_weight_lbs {
            return false;
        }
        if request.volume_cuft > self.available_volume_cuft {
            return false;
        }
        true
    }

    pub fn reserve_capacity(&mut self, request: &DeliveryRequest) -> Result<(), &'static str> {
        if !self.can_accommodate(request) {
            return Err("Driver does not meet capacity or cold-chain constraints");
        }
        self.available_weight_lbs -= request.weight_lbs;
        self.available_volume_cuft -= request.volume_cuft;
        Ok(())
    }
}

/// Delivery request priority tier.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
pub enum PriorityLevel {
    Standard = 1,
    Expedited = 2,
    MedicalCritical = 3,
    DisasterTriageFema = 4,
}

/// Welfare multiplier applied to payout for `PriorityLevel::DisasterTriageFema`.
/// This is the single source of the FEMA weight; Python does not duplicate it.
pub const FEMA_TRIAGE_WELFARE_MULTIPLIER: f64 = 6.0;

pub const DEADHEAD_CUTOFF_KM: f64 = 40.0;

impl PriorityLevel {
    /// Multiplier applied to a request's payout when scoring welfare.
    pub const fn welfare_multiplier(self) -> f64 {
        match self {
            PriorityLevel::Standard => 1.0,
            PriorityLevel::Expedited => 1.5,
            PriorityLevel::MedicalCritical => 2.5,
            PriorityLevel::DisasterTriageFema => FEMA_TRIAGE_WELFARE_MULTIPLIER,
        }
    }
}

/// Delivery request specification.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DeliveryRequest {
    pub request_id: String,
    pub pickup_location: Coordinate,
    pub pickup_cell: H3Cell,
    pub dropoff_location: Coordinate,
    pub dropoff_cell: H3Cell,
    pub weight_lbs: f64,
    pub volume_cuft: f64,
    pub requires_cold_chain: bool,
    pub min_temp_celsius: Option<f64>,
    pub max_temp_celsius: Option<f64>,
    pub priority: PriorityLevel,
    pub deadline_epoch_s: u64,
    pub payout_usd: f64,
}

/// Bipartite match candidate edge between a driver and a request.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MatchEdge {
    pub driver_id: String,
    pub request_id: String,
    pub deadhead_distance_km: f64,
    pub delivery_distance_km: f64,
    pub welfare_score: f64,
    pub is_feasible: bool,
}

/// Bipartite graph structure containing driver partition and request partition.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct BipartiteGraph {
    pub drivers: HashMap<String, DriverCapacityMatrix>,
    pub requests: HashMap<String, DeliveryRequest>,
    pub candidate_edges: Vec<MatchEdge>,
}

impl BipartiteGraph {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn add_driver(&mut self, driver: DriverCapacityMatrix) {
        self.drivers.insert(driver.driver_id.clone(), driver);
    }

    pub fn add_request(&mut self, request: DeliveryRequest) {
        self.requests.insert(request.request_id.clone(), request);
    }

    /// Evaluates candidate edges across partitions and scores social welfare.
    pub fn compute_candidate_edges(&mut self) {
        self.candidate_edges.clear();
        for (d_id, driver) in &self.drivers {
            for (r_id, req) in &self.requests {
                if !driver.can_accommodate(req) {
                    continue;
                }
                let deadhead = driver.current_location.distance_to(&req.pickup_location);
                if deadhead > DEADHEAD_CUTOFF_KM {
                    continue;
                }
                let delivery_dist = req.pickup_location.distance_to(&req.dropoff_location);

                // Welfare formulation:
                // Base reward from payout and priority multiplier, penalized by deadhead distance
                let welfare_score = (req.payout_usd * req.priority.welfare_multiplier())
                    - (deadhead * 0.75)
                    + (delivery_dist * 0.2);

                self.candidate_edges.push(MatchEdge {
                    driver_id: d_id.clone(),
                    request_id: r_id.clone(),
                    deadhead_distance_km: deadhead,
                    delivery_distance_km: delivery_dist,
                    welfare_score,
                    is_feasible: true,
                });
            }
        }
        // Sort candidate edges descending by welfare score; ties break on ids so the
        // result does not depend on HashMap iteration order.
        self.candidate_edges.sort_by(|a, b| {
            b.welfare_score
                .partial_cmp(&a.welfare_score)
                .unwrap_or(std::cmp::Ordering::Equal)
                .then_with(|| a.driver_id.cmp(&b.driver_id))
                .then_with(|| a.request_id.cmp(&b.request_id))
        });
    }

    /// Greedy bipartite matching solver maximizing welfare under non-overlapping assignment.
    pub fn solve_greedy_welfare_max(&self) -> Vec<MatchEdge> {
        let mut assigned_drivers = std::collections::HashSet::new();
        let mut assigned_requests = std::collections::HashSet::new();
        let mut assignments = Vec::new();

        for edge in &self.candidate_edges {
            if !assigned_drivers.contains(&edge.driver_id)
                && !assigned_requests.contains(&edge.request_id)
            {
                assigned_drivers.insert(edge.driver_id.clone());
                assigned_requests.insert(edge.request_id.clone());
                assignments.push(edge.clone());
            }
        }
        assignments
    }

    /// Optimal maximum-weight bipartite matching solver using the Kuhn-Munkres
    /// (Hungarian) algorithm over exact fixed-point integer weights.
    ///
    /// Maximizes total `welfare_score` across non-overlapping `(driver, request)`
    /// assignments while respecting all hard feasibility constraints already
    /// encoded in `self.candidate_edges`. Edges with non-positive or non-finite
    /// welfare scores are excluded (leaving a node unmatched contributes 0).
    pub fn solve_optimal_welfare_max(&self) -> Vec<MatchEdge> {
        // Scale f64 welfare scores to fixed-point i128 (micro-units) so dual
        // potentials and slack updates are exact with zero floating-point drift.
        const WEIGHT_SCALE: f64 = 1_000_000.0;

        let feasible_edges: Vec<&MatchEdge> = self
            .candidate_edges
            .iter()
            .filter(|e| e.is_feasible && e.welfare_score.is_finite() && e.welfare_score > 0.0)
            .collect();

        if feasible_edges.is_empty() {
            return Vec::new();
        }

        // Deterministically sort driver and request partitions so output never
        // depends on HashMap iteration order.
        let mut driver_ids: Vec<&str> = feasible_edges
            .iter()
            .map(|e| e.driver_id.as_str())
            .collect();
        driver_ids.sort_unstable();
        driver_ids.dedup();

        let mut request_ids: Vec<&str> = feasible_edges
            .iter()
            .map(|e| e.request_id.as_str())
            .collect();
        request_ids.sort_unstable();
        request_ids.dedup();

        let driver_idx: HashMap<&str, usize> = driver_ids
            .iter()
            .enumerate()
            .map(|(i, &id)| (id, i))
            .collect();
        let request_idx: HashMap<&str, usize> = request_ids
            .iter()
            .enumerate()
            .map(|(j, &id)| (id, j))
            .collect();

        let num_drivers = driver_ids.len();
        let num_requests = request_ids.len();

        // Ensure rows <= cols for the O(n^2 * m) rectangular Hungarian solver.
        let transposed = num_drivers > num_requests;
        let (rows, cols) = if transposed {
            (num_requests, num_drivers)
        } else {
            (num_drivers, num_requests)
        };

        let mut weights = vec![0i128; rows * cols];
        let mut edge_grid: Vec<Option<&MatchEdge>> = vec![None; rows * cols];
        let mut max_weight: i128 = 0;

        for edge in feasible_edges {
            let d = driver_idx[edge.driver_id.as_str()];
            let r = request_idx[edge.request_id.as_str()];
            let (row, col) = if transposed { (r, d) } else { (d, r) };
            let scaled = ((edge.welfare_score * WEIGHT_SCALE).round() as i128).max(1);
            let slot = row * cols + col;
            if scaled > weights[slot] {
                weights[slot] = scaled;
                edge_grid[slot] = Some(edge);
                if scaled > max_weight {
                    max_weight = scaled;
                }
            }
        }

        if max_weight == 0 {
            return Vec::new();
        }

        // Convert maximization to non-negative minimization: cost = max_weight - weight.
        // Missing / infeasible edges have weight 0 (cost = max_weight), so leaving a
        // node unmatched is implicitly represented and filtered out after solving.
        let cost: Vec<i128> = weights.iter().map(|&w| max_weight - w).collect();

        // Potentials-based Hungarian algorithm (1-indexed, rows <= cols).
        let mut u = vec![0i128; rows + 1];
        let mut v = vec![0i128; cols + 1];
        let mut p = vec![0usize; cols + 1];
        let mut way = vec![0usize; cols + 1];

        for i in 1..=rows {
            p[0] = i;
            let mut j0 = 0usize;
            let mut minv = vec![i128::MAX; cols + 1];
            let mut used = vec![false; cols + 1];

            loop {
                used[j0] = true;
                let i0 = p[j0];
                let mut delta = i128::MAX;
                let mut j1 = 0usize;

                let row_offset = (i0 - 1) * cols;
                for j in 1..=cols {
                    if !used[j] {
                        let cur = cost[row_offset + (j - 1)] - u[i0] - v[j];
                        if cur < minv[j] {
                            minv[j] = cur;
                            way[j] = j0;
                        }
                        if minv[j] < delta {
                            delta = minv[j];
                            j1 = j;
                        }
                    }
                }

                for j in 0..=cols {
                    if used[j] {
                        u[p[j]] += delta;
                        v[j] -= delta;
                    } else {
                        minv[j] -= delta;
                    }
                }

                j0 = j1;
                if p[j0] == 0 {
                    break;
                }
            }

            loop {
                let j1 = way[j0];
                p[j0] = p[j1];
                j0 = j1;
                if j0 == 0 {
                    break;
                }
            }
        }

        // Extract matched real edges (ignoring zero-weight non-edge pairings).
        let mut assignments = Vec::new();
        for j in 1..=cols {
            let row = p[j];
            if row != 0 {
                let slot = (row - 1) * cols + (j - 1);
                if weights[slot] > 0 {
                    if let Some(edge) = edge_grid[slot] {
                        assignments.push(edge.clone());
                    }
                }
            }
        }

        // Sort deterministically descending by welfare score, then driver/request IDs.
        assignments.sort_by(|a, b| {
            b.welfare_score
                .partial_cmp(&a.welfare_score)
                .unwrap_or(std::cmp::Ordering::Equal)
                .then_with(|| a.driver_id.cmp(&b.driver_id))
                .then_with(|| a.request_id.cmp(&b.request_id))
        });

        assignments
    }
}

/// Wire input for one matching pass (the JSON document read by `stmp_match`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MatchInput {
    pub drivers: Vec<DriverCapacityMatrix>,
    pub requests: Vec<DeliveryRequest>,
}

/// Wire output for one matching pass (the JSON document written by `stmp_match`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MatchOutput {
    pub matches: Vec<MatchEdge>,
}

/// Builds the bipartite graph, scores feasible edges, and returns the optimal
/// welfare-maximizing non-overlapping assignment.
pub fn run_matching(input: MatchInput) -> MatchOutput {
    let mut graph = BipartiteGraph::new();
    for driver in input.drivers {
        graph.add_driver(driver);
    }
    for request in input.requests {
        graph.add_request(request);
    }
    graph.compute_candidate_edges();
    MatchOutput {
        matches: graph.solve_optimal_welfare_max(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const FEMA_VS_STANDARD: &str = include_str!("../tests/fixtures/fema_vs_standard.json");

    #[test]
    fn match_json_fixture_round_trip_prefers_fema() {
        let input: MatchInput = serde_json::from_str(FEMA_VS_STANDARD).expect("fixture parses");
        let output = run_matching(input);
        let text = serde_json::to_string(&output).expect("output serializes");
        let back: MatchOutput = serde_json::from_str(&text).expect("output round-trips");

        assert_eq!(back.matches.len(), 1);
        assert_eq!(back.matches[0].driver_id, "drv_001");
        assert_eq!(back.matches[0].request_id, "req_fema");
        // Deadhead is zero (driver starts at pickup), so welfare is payout * 6.0 + delivery * 0.2.
        assert!(back.matches[0].welfare_score > 600.0);
    }

    #[test]
    fn h3_grid_distance_self_is_zero() {
        let cell = H3Cell::new("8844594245fffff", 8);
        assert_eq!(cell.grid_distance(&cell), 0);
    }

    #[test]
    fn h3_grid_distance_neighbor_is_one() {
        let origin = h3o::CellIndex::try_from(0x8844594245fffff_u64).unwrap();
        let neighbor = origin
            .grid_disk::<Vec<_>>(1)
            .into_iter()
            .find(|c| *c != origin)
            .expect("grid_disk(1) yields at least one neighbor");
        let a = H3Cell::new(format!("{:x}", u64::from(origin)), 8);
        let b = H3Cell::new(format!("{:x}", u64::from(neighbor)), 8);
        assert_eq!(a.grid_distance(&b), 1);
    }

    #[test]
    fn h3_grid_distance_invalid_hex_is_max() {
        let good = H3Cell::new("8844594245fffff", 8);
        let bad = H3Cell::new("not-hex", 8);
        assert_eq!(good.grid_distance(&bad), u32::MAX);
        assert_eq!(bad.grid_distance(&good), u32::MAX);
    }

    #[test]
    fn test_driver_capacity_matrix_and_matching() {
        let coord_a = Coordinate::new(29.9511, -90.0715); // New Orleans
        let coord_b = Coordinate::new(29.9650, -90.0500);

        let driver = DriverCapacityMatrix {
            driver_id: "drv_001".to_string(),
            max_weight_lbs: 800.0,
            available_weight_lbs: 800.0,
            max_volume_cuft: 45.0,
            available_volume_cuft: 45.0,
            cold_chain_capable: true,
            current_location: coord_a,
            current_cell: H3Cell::new("8844594245fffff", 8),
            planned_trajectory: vec![],
            is_online: true,
        };

        let req = DeliveryRequest {
            request_id: "req_fema_101".to_string(),
            pickup_location: coord_a,
            pickup_cell: H3Cell::new("8844594245fffff", 8),
            dropoff_location: coord_b,
            dropoff_cell: H3Cell::new("8844594247fffff", 8),
            weight_lbs: 250.0,
            volume_cuft: 18.0,
            requires_cold_chain: true,
            min_temp_celsius: Some(2.0),
            max_temp_celsius: Some(8.0),
            priority: PriorityLevel::DisasterTriageFema,
            deadline_epoch_s: 1770000000,
            payout_usd: 120.0,
        };

        assert!(driver.can_accommodate(&req));

        let mut graph = BipartiteGraph::new();
        graph.add_driver(driver);
        graph.add_request(req);
        graph.compute_candidate_edges();

        let matches = graph.solve_greedy_welfare_max();
        assert_eq!(matches.len(), 1);
        assert_eq!(matches[0].driver_id, "drv_001");
        assert_eq!(matches[0].request_id, "req_fema_101");
        assert!(matches[0].welfare_score > 0.0);
    }

    fn make_driver(
        id: &str,
        lat: f64,
        lng: f64,
        weight_lbs: f64,
        volume_cuft: f64,
        cold_chain: bool,
        is_online: bool,
    ) -> DriverCapacityMatrix {
        DriverCapacityMatrix {
            driver_id: id.to_string(),
            max_weight_lbs: weight_lbs,
            available_weight_lbs: weight_lbs,
            max_volume_cuft: volume_cuft,
            available_volume_cuft: volume_cuft,
            cold_chain_capable: cold_chain,
            current_location: Coordinate::new(lat, lng),
            current_cell: H3Cell::new("8844594245fffff", 8),
            planned_trajectory: vec![],
            is_online,
        }
    }

    fn make_request(
        id: &str,
        pickup: Coordinate,
        dropoff: Coordinate,
        weight_lbs: f64,
        volume_cuft: f64,
        requires_cold_chain: bool,
        priority: PriorityLevel,
        payout_usd: f64,
    ) -> DeliveryRequest {
        DeliveryRequest {
            request_id: id.to_string(),
            pickup_location: pickup,
            pickup_cell: H3Cell::new("8844594245fffff", 8),
            dropoff_location: dropoff,
            dropoff_cell: H3Cell::new("8844594247fffff", 8),
            weight_lbs,
            volume_cuft,
            requires_cold_chain,
            min_temp_celsius: if requires_cold_chain { Some(2.0) } else { None },
            max_temp_celsius: if requires_cold_chain { Some(8.0) } else { None },
            priority,
            deadline_epoch_s: 1770000000,
            payout_usd,
        }
    }

    fn total_welfare(edges: &[MatchEdge]) -> f64 {
        edges.iter().map(|e| e.welfare_score).sum()
    }

    #[test]
    fn optimal_matching_beats_greedy_on_complete_graph_counterexample() {
        // Classic 2x2 crossing-path counterexample where all 4 edges are feasible:
        // drv_a is slightly closer to req_1 than drv_b is, making (drv_a, req_1)
        // the single highest-welfare edge. Greedy locks in (drv_a, req_1) and is
        // forced into the long-deadhead pair (drv_b, req_2), whereas optimal
        // pairs (drv_a, req_2) + (drv_b, req_1) for strictly higher total welfare.
        let mut graph = BipartiteGraph::new();
        graph.add_driver(make_driver("drv_a", 29.95, -90.07, 800.0, 45.0, false, true));
        graph.add_driver(make_driver("drv_b", 29.95, -90.20, 800.0, 45.0, false, true));

        let req_1_pickup = Coordinate::new(29.95, -90.13); // ~5.8 km from A, ~6.7 km from B
        let req_2_pickup = Coordinate::new(29.95, -89.95); // ~11.6 km from A, ~24.1 km from B
        let dropoff_1 = Coordinate::new(29.96, -90.13);
        let dropoff_2 = Coordinate::new(29.96, -89.95);

        graph.add_request(make_request(
            "req_1",
            req_1_pickup,
            dropoff_1,
            100.0,
            10.0,
            false,
            PriorityLevel::Standard,
            100.0,
        ));
        graph.add_request(make_request(
            "req_2",
            req_2_pickup,
            dropoff_2,
            100.0,
            10.0,
            false,
            PriorityLevel::Standard,
            98.0,
        ));
        graph.compute_candidate_edges();

        let greedy = graph.solve_greedy_welfare_max();
        let optimal = graph.solve_optimal_welfare_max();

        assert_eq!(greedy.len(), 2);
        assert_eq!(optimal.len(), 2);
        assert!(
            total_welfare(&optimal) > total_welfare(&greedy) + 5.0,
            "expected optimal ({:.2}) to beat greedy ({:.2}) by > 5.0",
            total_welfare(&optimal),
            total_welfare(&greedy)
        );

        let opt_pairs: HashMap<&str, &str> = optimal
            .iter()
            .map(|e| (e.driver_id.as_str(), e.request_id.as_str()))
            .collect();
        assert_eq!(opt_pairs.get("drv_a"), Some(&"req_2"));
        assert_eq!(opt_pairs.get("drv_b"), Some(&"req_1"));
    }

    #[test]
    fn optimal_matching_beats_greedy_on_constrained_blocking_counterexample() {
        // drv_a has cold-chain capability; drv_b does not.
        // Greedy assigns drv_a to req_standard (highest individual edge) and leaves
        // req_cold completely unserved; optimal assigns drv_a -> req_cold and
        // drv_b -> req_standard, serving both requests with much higher welfare.
        let origin = Coordinate::new(29.9511, -90.0715);
        let dropoff = Coordinate::new(29.9700, -90.0500);

        let mut graph = BipartiteGraph::new();
        graph.add_driver(make_driver("drv_a", origin.lat, origin.lng, 800.0, 45.0, true, true));
        graph.add_driver(make_driver("drv_b", 30.0800, -90.0715, 800.0, 45.0, false, true));

        graph.add_request(make_request(
            "req_standard",
            origin,
            dropoff,
            100.0,
            10.0,
            false,
            PriorityLevel::Standard,
            100.0,
        ));
        graph.add_request(make_request(
            "req_cold",
            origin,
            dropoff,
            100.0,
            10.0,
            true,
            PriorityLevel::Standard,
            90.0,
        ));
        graph.compute_candidate_edges();

        let greedy = graph.solve_greedy_welfare_max();
        let optimal = graph.solve_optimal_welfare_max();

        assert_eq!(greedy.len(), 1);
        assert_eq!(optimal.len(), 2);
        assert!(
            total_welfare(&optimal) > total_welfare(&greedy) + 70.0,
            "expected optimal ({:.2}) to beat greedy ({:.2}) by > 70.0",
            total_welfare(&optimal),
            total_welfare(&greedy)
        );

        let opt_pairs: HashMap<&str, &str> = optimal
            .iter()
            .map(|e| (e.driver_id.as_str(), e.request_id.as_str()))
            .collect();
        assert_eq!(opt_pairs.get("drv_a"), Some(&"req_cold"));
        assert_eq!(opt_pairs.get("drv_b"), Some(&"req_standard"));
    }

    #[test]
    fn optimal_matching_respects_fema_cold_chain_and_capacity_constraints() {
        let origin = Coordinate::new(29.9511, -90.0715);
        let dropoff = Coordinate::new(29.9700, -90.0500);
        let far_away = Coordinate::new(30.5000, -90.0715); // > 60 km away (> 40 km cutoff)

        let input = MatchInput {
            drivers: vec![
                // Offline driver: must never be matched.
                make_driver("drv_offline", origin.lat, origin.lng, 1000.0, 60.0, true, false),
                // Small non-cold-chain driver: only 200 lbs, 10 cu ft.
                make_driver("drv_small", origin.lat, origin.lng, 200.0, 10.0, false, true),
                // Heavy cold-chain driver: 800 lbs, 45 cu ft, cold-chain capable.
                make_driver("drv_cold", origin.lat, origin.lng, 800.0, 45.0, true, true),
            ],
            requests: vec![
                // Exceeds drv_small weight (500 > 200), requires cold-chain -> only drv_cold.
                make_request(
                    "req_heavy_cold_fema",
                    origin,
                    dropoff,
                    500.0,
                    20.0,
                    true,
                    PriorityLevel::DisasterTriageFema,
                    80.0,
                ),
                // Exceeds drv_small volume (15 > 10), no cold-chain, lower welfare than FEMA.
                make_request(
                    "req_bulky_std",
                    origin,
                    dropoff,
                    100.0,
                    15.0,
                    false,
                    PriorityLevel::Standard,
                    150.0,
                ),
                // Beyond 40km deadhead cutoff: must never be matched.
                make_request(
                    "req_far",
                    far_away,
                    dropoff,
                    50.0,
                    5.0,
                    false,
                    PriorityLevel::DisasterTriageFema,
                    500.0,
                ),
                // Fits drv_small (150 lbs <= 200, 8 cu ft <= 10, no cold-chain).
                make_request(
                    "req_small_std",
                    origin,
                    dropoff,
                    150.0,
                    8.0,
                    false,
                    PriorityLevel::Standard,
                    60.0,
                ),
            ],
        };

        let output = run_matching(input);
        let pairs: HashMap<&str, &str> = output
            .matches
            .iter()
            .map(|e| (e.driver_id.as_str(), e.request_id.as_str()))
            .collect();

        assert_eq!(output.matches.len(), 2);
        assert!(!pairs.contains_key("drv_offline"));
        assert_eq!(pairs.get("drv_cold"), Some(&"req_heavy_cold_fema"));
        assert_eq!(pairs.get("drv_small"), Some(&"req_small_std"));
        assert!(output.matches.iter().all(|e| e.request_id != "req_far"));
        assert!(output.matches.iter().all(|e| e.deadhead_distance_km <= DEADHEAD_CUTOFF_KM));
    }

    #[test]
    fn optimal_matching_handles_rectangular_empty_and_negative_welfare_graphs() {
        // 1. Empty graph
        let empty = run_matching(MatchInput {
            drivers: vec![],
            requests: vec![],
        });
        assert!(empty.matches.is_empty());

        // 2. Negative welfare edge (low payout, long deadhead) should remain unmatched
        let neg = run_matching(MatchInput {
            drivers: vec![make_driver("drv_0", 29.95, -90.07, 800.0, 45.0, false, true)],
            requests: vec![make_request(
                "req_neg",
                Coordinate::new(30.25, -90.07), // ~33.3 km deadhead -> -25 penalty
                Coordinate::new(30.251, -90.07),
                50.0,
                5.0,
                false,
                PriorityLevel::Standard,
                5.0, // payout $5 - $25 deadhead < 0
            )],
        });
        assert!(neg.matches.is_empty());

        // 3. More drivers than requests (transposed = true)
        let origin = Coordinate::new(29.95, -90.07);
        let dropoff = Coordinate::new(29.97, -90.05);
        let more_drivers = run_matching(MatchInput {
            drivers: (0..5)
                .map(|i| {
                    make_driver(
                        &format!("drv_{i}"),
                        origin.lat + (i as f64) * 0.01,
                        origin.lng,
                        800.0,
                        45.0,
                        false,
                        true,
                    )
                })
                .collect(),
            requests: (0..2)
                .map(|j| {
                    make_request(
                        &format!("req_{j}"),
                        origin,
                        dropoff,
                        100.0,
                        10.0,
                        false,
                        PriorityLevel::Standard,
                        100.0,
                    )
                })
                .collect(),
        });
        assert_eq!(more_drivers.matches.len(), 2);

        // 4. More requests than drivers (transposed = false)
        let more_requests = run_matching(MatchInput {
            drivers: (0..2)
                .map(|i| {
                    make_driver(
                        &format!("drv_{i}"),
                        origin.lat,
                        origin.lng,
                        800.0,
                        45.0,
                        false,
                        true,
                    )
                })
                .collect(),
            requests: (0..5)
                .map(|j| {
                    make_request(
                        &format!("req_{j}"),
                        origin,
                        dropoff,
                        100.0,
                        10.0,
                        false,
                        PriorityLevel::Standard,
                        50.0 + (j as f64) * 20.0,
                    )
                })
                .collect(),
        });
        assert_eq!(more_requests.matches.len(), 2);
        // Should pick the two highest-payout requests: req_4 ($130) and req_3 ($110).
        let matched_reqs: std::collections::HashSet<&str> = more_requests
            .matches
            .iter()
            .map(|e| e.request_id.as_str())
            .collect();
        assert!(matched_reqs.contains("req_4"));
        assert!(matched_reqs.contains("req_3"));
    }

    #[test]
    fn optimal_matching_latency_under_sla_120x80() {
        let mut drivers = Vec::with_capacity(120);
        for i in 0..120 {
            let lat = 29.88 + ((i % 12) as f64) * 0.015;
            let lng = -90.15 + ((i / 12) as f64) * 0.015;
            drivers.push(make_driver(
                &format!("drv_{i:03}"),
                lat,
                lng,
                500.0 + ((i % 6) as f64) * 100.0,
                20.0 + ((i % 5) as f64) * 10.0,
                i % 3 == 0,
                true,
            ));
        }

        let mut requests = Vec::with_capacity(80);
        for j in 0..80 {
            let pickup = Coordinate::new(
                29.89 + ((j % 10) as f64) * 0.016,
                -90.14 + ((j / 10) as f64) * 0.016,
            );
            let dropoff = Coordinate::new(pickup.lat + 0.02, pickup.lng + 0.02);
            let priority = match j % 10 {
                0 => PriorityLevel::DisasterTriageFema,
                1 | 2 => PriorityLevel::MedicalCritical,
                3 | 4 => PriorityLevel::Expedited,
                _ => PriorityLevel::Standard,
            };
            requests.push(make_request(
                &format!("req_{j:03}"),
                pickup,
                dropoff,
                100.0 + ((j % 5) as f64) * 100.0,
                10.0 + ((j % 4) as f64) * 8.0,
                j % 4 == 0,
                priority,
                40.0 + ((j % 9) as f64) * 15.0,
            ));
        }

        let mut graph = BipartiteGraph::new();
        for d in &drivers {
            graph.add_driver(d.clone());
        }
        for r in &requests {
            graph.add_request(r.clone());
        }
        graph.compute_candidate_edges();
        let greedy = graph.solve_greedy_welfare_max();

        let start = std::time::Instant::now();
        let output = run_matching(MatchInput {
            drivers: drivers.clone(),
            requests: requests.clone(),
        });
        let elapsed = start.elapsed();

        // Verify uniqueness of assigned drivers & requests and hard constraints.
        let driver_map: HashMap<&str, &DriverCapacityMatrix> =
            drivers.iter().map(|d| (d.driver_id.as_str(), d)).collect();
        let req_map: HashMap<&str, &DeliveryRequest> =
            requests.iter().map(|r| (r.request_id.as_str(), r)).collect();
        let mut seen_drivers = std::collections::HashSet::new();
        let mut seen_requests = std::collections::HashSet::new();

        for edge in &output.matches {
            assert!(seen_drivers.insert(edge.driver_id.as_str()));
            assert!(seen_requests.insert(edge.request_id.as_str()));
            let d = driver_map[edge.driver_id.as_str()];
            let r = req_map[edge.request_id.as_str()];
            assert!(d.can_accommodate(r));
            assert!(edge.deadhead_distance_km <= DEADHEAD_CUTOFF_KM);
        }

        let opt_welfare = total_welfare(&output.matches);
        let greedy_welfare = total_welfare(&greedy);
        assert!(
            opt_welfare + 1e-6 >= greedy_welfare,
            "optimal welfare ({opt_welfare:.4}) must be >= greedy welfare ({greedy_welfare:.4})"
        );
        assert!(
            elapsed.as_millis() < 2000,
            "120x80 optimal matching took {}ms, exceeding 2000ms SLA",
            elapsed.as_millis()
        );
        eprintln!(
            "120x80 benchmark: elapsed={:.2}ms, matches={}, optimal_welfare={:.2}, greedy_welfare={:.2}",
            elapsed.as_secs_f64() * 1000.0,
            output.matches.len(),
            opt_welfare,
            greedy_welfare
        );
    }
}
