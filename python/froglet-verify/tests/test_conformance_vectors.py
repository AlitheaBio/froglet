"""Fixture-driven conformance tests against conformance/kernel_v1.json.

Mirrors the assertions in ``tests/kernel_conformance_vectors.rs``'s
``kernel_conformance_artifact_verification_cases_match_expectations`` and
``kernel_conformance_invoice_bundle_validation_cases_match_expectations``:
every ``artifact_verification_cases`` entry's envelope-only outcome must
match ``expected_valid``, and every ``invoice_bundle_validation_cases``
entry's validity *and issue-code set* must match exactly.

This exercises the same code paths as
``python -m froglet_verify.conformance``, just as ``unittest`` assertions
instead of a CLI run, so ``python3 -m unittest discover`` alone is enough to
catch a regression without needing to separately invoke the conformance
runner.
"""

from __future__ import annotations

import hashlib
import json
import unittest

from froglet_verify.envelope import verify_signed_artifact
from froglet_verify import validate_full_chain, validate_quote_deal_receipt, verify_completed_chain
from froglet_verify.conformance import _validate_lightning_invoice_bundle_case, run_fixture_file

from _helpers import CONFORMANCE_DIR, load_fixture


class ArtifactVerificationCaseTests(unittest.TestCase):
    def test_every_case_matches_expected_valid(self) -> None:
        fixture = load_fixture()
        cases = fixture["artifact_verification_cases"]
        self.assertGreater(
            len(cases), 0, "fixture must actually contain verification cases"
        )
        for case in cases:
            with self.subTest(name=case["name"]):
                ok, _reason = verify_signed_artifact(case["artifact"])
                self.assertEqual(ok, case["expected_valid"], case["name"])


class OperatorLedgerTests(unittest.TestCase):
    def test_pinned_chain_and_reservation_binding(self) -> None:
        path = CONFORMANCE_DIR / "operator_ledger_v1.json"
        raw = path.read_bytes()
        self.assertEqual(
            hashlib.sha256(raw).hexdigest(),
            "b432c847dfaef753e765d42ca2f7f084789c5b6e1289361ff5f5c2cb65afce2c",
            "v2-operator-ledger.1 fixture changed",
        )
        tally = run_fixture_file(path)
        self.assertEqual(tally.failed, 0, tally.failures)
        self.assertEqual(tally.warnings, [])
        fixture = json.loads(raw)
        self.assertEqual(len(fixture["artifact_verification_cases"]), 7)
        descriptor, offer, quote, deal, receipt = (
            fixture["artifacts"][name]["artifact"]
            for name in fixture["conformance_path"]["artifact_order"]
        )
        reservation = fixture["reservation"]["reservation_id"].encode("utf-8")
        commitment = hashlib.sha256(reservation).hexdigest()
        self.assertEqual(deal["payload"]["success_payment_hash"], commitment)
        success = receipt["payload"]["settlement_refs"]["success_fee"]
        self.assertEqual(success["payment_hash"], commitment)
        report = verify_completed_chain(descriptor, offer, quote, deal, receipt)
        self.assertTrue(report["valid"], report)
        success["payment_hash"] = "ff" * 32
        mismatch = validate_quote_deal_receipt(quote, deal, receipt)
        self.assertIn(
            "invoice_success_payment_hash_mismatch",
            {issue["code"] for issue in mismatch["issues"]},
        )

    def test_completed_chain_timing_is_distinct_from_collection_time(self) -> None:
        fixture = json.loads((CONFORMANCE_DIR / "operator_ledger_v1.json").read_bytes())
        descriptor, offer, quote, deal, receipt = (
            fixture["artifacts"][name]["artifact"]
            for name in fixture["conformance_path"]["artifact_order"]
        )
        expires = quote["payload"]["expires_at"]
        core = descriptor, offer, quote, deal
        self.assertFalse(validate_full_chain(*core, receipt=receipt, now=expires + 1)["valid"])
        self.assertTrue(verify_completed_chain(*core, receipt)["valid"])
        self.assertFalse(verify_completed_chain(*core, None)["valid"])

        receipt["payload"]["started_at"] = expires + 1
        late = verify_completed_chain(*core, receipt)
        self.assertIn("after the quote expired", late["structure_errors"][0])
        receipt["created_at"] = deal["created_at"] - 1
        early = verify_completed_chain(*core, receipt)
        self.assertIn("before the deal", early["structure_errors"][0])


class InvoiceBundleValidationCaseTests(unittest.TestCase):
    def test_every_case_matches_expected_valid_and_issue_codes(self) -> None:
        fixture = load_fixture()
        cases = fixture["invoice_bundle_validation_cases"]
        self.assertGreater(
            len(cases),
            0,
            "fixture must actually contain invoice_bundle validation cases",
        )

        quote = fixture["artifacts"]["quote"]["artifact"]
        deal = fixture["artifacts"]["deal"]["artifact"]

        for case in cases:
            with self.subTest(name=case["name"]):
                report = _validate_lightning_invoice_bundle_case(
                    case["bundle"], quote, deal, case.get("expected_requester_id")
                )
                self.assertEqual(report["valid"], case["expected_valid"], case["name"])
                actual_codes = {issue["code"] for issue in report["issues"]}
                expected_codes = set(case["expected_issue_codes"])
                self.assertEqual(actual_codes, expected_codes, case["name"])
                self.assertEqual(report["quote_hash"], quote["hash"])
                self.assertEqual(report["deal_hash"], deal["hash"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
