"""Unit and integration tests for the Rust zk_custody_cli and h3_cell bridges."""

import dataclasses
import unittest

from python.chaos_sim.generator import SimulationScenario, TelemetryGenerator
from python.chaos_sim.runner import ChaosRunner
from python.graph_loop.custody import (
    RfidScanEvent,
    ZkCustodyBridge,
    derive_h3_cell,
    derive_h3_cells,
    resolve_h3_binary,
    resolve_zk_custody_binary,
)
from python.graph_loop.matcher import Coordinate


class TestH3DerivationBridge(unittest.TestCase):
    def test_known_coordinates_resolve_to_real_h3_cells(self):
        nola = derive_h3_cell(29.9511, -90.0715, resolution=8)
        sf = derive_h3_cell(37.7749, -122.4194, resolution=8)

        self.assertEqual(nola, "884446420bfffff")
        self.assertEqual(sf, "8828308281fffff")
        self.assertEqual(len(nola), 15)
        self.assertNotEqual(nola, sf)

    def test_batch_derivation_matches_single_derivation(self):
        coords = [
            Coordinate(lat=29.9511, lng=-90.0715),
            Coordinate(lat=30.0100, lng=-90.1200),
            Coordinate(lat=29.8900, lng=-89.9900),
        ]
        batch = derive_h3_cells(coords, resolution=8)
        self.assertEqual(len(batch), 3)
        for coord, cell in zip(coords, batch):
            self.assertEqual(cell, derive_h3_cell(coord.lat, coord.lng, resolution=8))

    def test_generator_uses_real_h3_cells_matching_coordinates(self):
        gen = TelemetryGenerator(seed=101)
        fleet = gen.generate_fleet(10)
        for driver in fleet:
            expected = derive_h3_cell(driver.current_location.lat, driver.current_location.lng)
            self.assertEqual(driver.current_h3_cell, expected)
            self.assertEqual(len(driver.current_h3_cell), 15)

        requests = gen.generate_requests(10, SimulationScenario.FEMA_DISASTER_SURGE)
        for req in requests:
            expected_pickup = derive_h3_cell(req.pickup_location.lat, req.pickup_location.lng)
            expected_dropoff = derive_h3_cell(req.dropoff_location.lat, req.dropoff_location.lng)
            self.assertEqual(req.pickup_h3_cell, expected_pickup)
            self.assertEqual(req.dropoff_h3_cell, expected_dropoff)

    def test_missing_h3_binary_fails_loudly(self):
        with self.assertRaises(RuntimeError) as ctx:
            resolve_h3_binary("/nonexistent/h3_cell")
        self.assertIn("cargo build --bin h3_cell", str(ctx.exception))


class TestZkCustodyRfidBridge(unittest.TestCase):
    def setUp(self):
        self.bridge = ZkCustodyBridge()
        self.nola_h3 = derive_h3_cell(29.9511, -90.0715)

    def test_sign_and_verify_rfid_valid(self):
        res = self.bridge.sign_and_verify_rfid(
            tag_id="RFID-TAG-1001",
            package_id="pkg_med_1001",
            driver_id="drv_0007",
            timestamp_epoch_s=1700000000,
            location_h3=self.nola_h3,
            tamper=False,
            seed=123,
        )
        self.assertTrue(res.signature_valid)
        self.assertFalse(res.tampered)
        self.assertEqual(len(res.commitment), 64)
        self.assertIsNotNone(res.event)
        self.assertEqual(len(res.event.reader_public_key), 64)
        self.assertEqual(len(res.event.signature_hex), 128)

        # Direct verify_rfid on the signed event succeeds with identical commitment
        direct = self.bridge.verify_rfid(res.event)
        self.assertTrue(direct.signature_valid)
        self.assertEqual(direct.commitment, res.commitment)

    def test_sign_and_verify_rfid_tamper_rejected(self):
        res = self.bridge.sign_and_verify_rfid(
            tag_id="RFID-TAG-1001",
            package_id="pkg_med_1001",
            driver_id="drv_0007",
            timestamp_epoch_s=1700000000,
            location_h3=self.nola_h3,
            tamper=True,
            seed=123,
        )
        self.assertFalse(res.signature_valid)
        self.assertTrue(res.tampered)

    def test_verify_rfid_rejects_mutated_payload_and_forged_signature(self):
        valid = self.bridge.sign_and_verify_rfid(
            tag_id="RFID-TAG-2002",
            package_id="pkg_legit",
            driver_id="drv_legit",
            timestamp_epoch_s=1700000500,
            location_h3=self.nola_h3,
            seed=456,
        )
        self.assertTrue(valid.signature_valid)

        # Replay signed payload onto a different driver
        replayed = dataclasses.replace(valid.event, driver_id="drv_attacker")
        replayed_res = self.bridge.verify_rfid(replayed)
        self.assertFalse(replayed_res.signature_valid)

        # Forged non-Ed25519 signature string
        forged = RfidScanEvent(
            tag_id="RFID-STOLEN",
            package_id="pkg_sec",
            driver_id="drv_evil",
            timestamp_epoch_s=1700000600,
            reader_public_key=valid.event.reader_public_key,
            signature_hex="REPLAY_ATTACK_INVALID_FORGED",
            location_h3=self.nola_h3,
        )
        forged_res = self.bridge.verify_rfid(forged)
        self.assertFalse(forged_res.signature_valid)

    def test_missing_zk_binary_fails_loudly(self):
        with self.assertRaises(RuntimeError) as ctx:
            resolve_zk_custody_binary("/nonexistent/zk_custody_cli")
        self.assertIn("cargo build --bin zk_custody_cli", str(ctx.exception))


class TestZkCustodyColdChainBridge(unittest.TestCase):
    def setUp(self):
        self.bridge = ZkCustodyBridge()

    def test_in_band_cold_chain_proof_verifies(self):
        readings = [2.0, 3.5, 4.5, 5.0, 6.2, 7.1, 7.9, 8.0]
        res = self.bridge.prove_and_verify_cold_chain(
            readings, min_celsius=2.0, max_celsius=8.0, seed=7
        )
        self.assertTrue(res.in_band)
        self.assertTrue(res.proof_verified)
        self.assertEqual(res.proof_bytes_len, 128)
        self.assertEqual(res.proof_type, "Groth16-BN254-Custody-Band-v2")
        self.assertTrue(len(res.commitment_hex) > 0)
        self.assertIsNone(res.error)

    def test_short_in_band_series_is_padded_and_verifies(self):
        res = self.bridge.prove_and_verify_cold_chain(
            [4.0, 5.0, 6.0], min_celsius=2.0, max_celsius=8.0, seed=7
        )
        self.assertTrue(res.in_band)
        self.assertTrue(res.proof_verified)
        self.assertGreater(res.proof_bytes_len, 0)

    def test_out_of_band_cold_chain_proof_rejected(self):
        # Above max bound (8.0 C)
        high_res = self.bridge.prove_and_verify_cold_chain(
            [4.0, 4.5, 5.0, 5.5, 11.2, 6.0, 5.0, 4.8],
            min_celsius=2.0,
            max_celsius=8.0,
            seed=7,
        )
        self.assertFalse(high_res.in_band)
        self.assertFalse(high_res.proof_verified)
        self.assertEqual(high_res.proof_bytes_len, 0)
        self.assertTrue(len(high_res.commitment_hex) > 0)
        self.assertIsNotNone(high_res.error)

        # Below min bound (2.0 C)
        low_res = self.bridge.prove_and_verify_cold_chain(
            [4.0, 4.5, 5.0, 1.5, 5.5, 6.0, 5.0, 4.8],
            min_celsius=2.0,
            max_celsius=8.0,
            seed=7,
        )
        self.assertFalse(low_res.in_band)
        self.assertFalse(low_res.proof_verified)
        self.assertEqual(low_res.proof_bytes_len, 0)

    def test_chaos_runner_defenses_use_real_crypto(self):
        runner = ChaosRunner(seed=1337)
        self.assertTrue(runner.verify_rfid_replay_defense())
        self.assertTrue(runner.verify_cold_chain_defense())


if __name__ == "__main__":
    unittest.main()
