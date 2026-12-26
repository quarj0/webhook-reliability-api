"""Owner route observations: synthetic Docker and database output only."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from production_fresh_owner_route import OwnerRouteObserver, inventory_hash, validate_inventory
from test_production_fresh_cutover import plan


class OwnerRouteTests(TestCase):
    def setUp(self):
        self.plan=plan()
        self.inventory={
            "old_active":{"api":"a"*64,"worker":"b"*64,"beat":"c"*64,"delivery-recovery":"d"*64},
            "old_other":["e"*64],"quiescence_receipt_sha256":"f"*64,
            "provider_receipt_sha256":"1"*64,"postgres_container_id":"2"*64,
            "database_cluster_pin_sha256":"3"*64,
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
                 "server":self.plan["database_server_pin"],"paused":True,"legacy":False,"billing_count":0,"target":self.plan["new_target"]}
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

    def test_early_worker_or_restartable_seed_refuses_precommit(self):
        observer=OwnerRouteObserver(self.plan,self.inventory)
        observer.app=Mock()
        observer.go=Mock()
        observer.app.containers.return_value=[]
        observer.go.containers.return_value=[]
        with patch.object(observer,"_lookup",return_value=None):
            self.assertTrue(observer.new_background_fenced())
            observer.go.containers.return_value=[{"Id":"1"*64}]
            self.assertFalse(observer.new_background_fenced())
            observer.go.containers.side_effect=lambda role,**kw: (
                [{"Id":"1"*64}] if kw.get("running") is False else []
            )
            observer.go.find_exact.return_value={
                "State":{"Running":False,"Restarting":False,"Dead":False,"Status":"created"},
                "HostConfig":{"RestartPolicy":{"Name":"unless-stopped"}},
            }
            self.assertFalse(observer.new_background_fenced())
            observer.go.find_exact.return_value["HostConfig"]["RestartPolicy"]["Name"]="no"
            self.assertTrue(observer.new_background_fenced())

    def test_cluster_pin_is_separate_from_database_oid(self):
        observer=OwnerRouteObserver(self.plan,self.inventory)
        value=str(self.plan["old_database_oid"])+":"+self.inventory["database_cluster_pin_sha256"]
        with patch("production_fresh_owner_route._docker",return_value=value.encode()) as call:
            self.assertTrue(observer.cluster_matches())
            self.assertEqual(call.call_args.args[0][2],self.inventory["postgres_container_id"])
            call.return_value=(str(self.plan["old_database_oid"])+":"+"4"*64).encode()
            self.assertFalse(observer.cluster_matches())
