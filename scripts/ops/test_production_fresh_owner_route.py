"""Owner route observations: synthetic Docker and database output only."""
import json
from unittest import TestCase
from unittest.mock import patch

from production_fresh_owner_route import OwnerRouteObserver, inventory_hash, validate_inventory
from test_production_fresh_cutover import plan


class OwnerRouteTests(TestCase):
    def setUp(self):
        self.plan=plan()
        self.inventory={
            "old_active":{"api":"a"*64,"worker":"b"*64,"beat":"c"*64,"delivery-recovery":"d"*64},
            "old_other":["e"*64],"quiescence_receipt_sha256":"f"*64,
            "provider_receipt_sha256":"1"*64,
        }
        self.plan["legacy_quiescence_proof_sha256"]=inventory_hash(self.inventory)

    def test_exact_distinct_old_scope_bound_to_plan(self):
        self.assertEqual(validate_inventory(self.plan,self.inventory),self.inventory)
        self.inventory["old_other"]=["a"*64]
        self.plan["legacy_quiescence_proof_sha256"]=inventory_hash(self.inventory)
        with self.assertRaisesRegex(ValueError,"Duplicate"):
            validate_inventory(self.plan,self.inventory)

    def test_callback_requires_empty_new_ledger_and_paid_pause(self):
        observer=OwnerRouteObserver(self.plan,self.inventory)
        fixture={"database":self.plan["new_database"],"oid":self.plan["new_database_oid"],
                 "paused":True,"legacy":False,"billing_count":0,"target":self.plan["new_target"]}
        with patch("production_fresh_owner_route._docker",
                   return_value=json.dumps(fixture).encode()):
            self.assertTrue(observer.callback_isolated(self.plan,"/billing/webhooks/paystack/"))
        fixture["billing_count"]=1
        with patch("production_fresh_owner_route._docker",
                   return_value=json.dumps(fixture).encode()):
            self.assertFalse(observer.callback_isolated(self.plan,"/billing/webhooks/paystack/"))
        fixture["oid"]+=1
        with (patch("production_fresh_owner_route._docker",
                    return_value=json.dumps(fixture).encode()),
              self.assertRaisesRegex(ValueError,"identity drift")):
            observer.callback_isolated(self.plan,"/billing/webhooks/paystack/")
