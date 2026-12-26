"""Only disposable route files, writer locks and a local HTTP responder."""
import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase

from production_fresh_cutover import Journal
from production_fresh_maintenance import MaintenanceServer
from production_fresh_routes import CALLBACK, FreshRoutes, models, route_plan_hash
from production_route_transaction import encode, encode_runtime, writer_lease
from test_production_fresh_cutover import plan


class Observer:
    def __init__(self):
        self.callback_ok=True
        self.maintenance_ok=True
        self.singleton_ok=True
        self.new_fenced=True
        self.checked=[]

    def maintenance_identity(self, _):
        return True

    def maintenance_observed(self, _, callback, delay):
        self.checked.append((callback,delay))
        return self.maintenance_ok

    def private_ready(self, _, side):
        return side in ("old","new")

    def singleton_writer(self, _, side):
        return side in ("old","new") and self.singleton_ok

    def callback_isolated(self, _, callback):
        self.checked.append(callback)
        return callback==CALLBACK and self.callback_ok

    def new_writers_fenced(self, _):
        return self.new_fenced

    def public_healthy(self, _, side):
        return side in ("old","new")


class FreshRouteTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.route=root/"route.json"
        self.lock=root/"writer.lock"
        self.plan=plan()
        self.plan["route_plan_sha256"]=route_plan_hash(self.plan)
        self.route.write_bytes(encode(self.plan["old_slot"]))
        self.journal=Journal(root/"fresh.json")
        self.journal.begin(self.plan)
        self.observer=Observer()

    def routes(self, lease):
        return FreshRoutes(self.route,lease,self.plan,self.journal,self.observer)

    def authority(self, state):
        for before,after in (("prepared","maintenance"),("maintenance","old-drained"),
                             ("old-drained","reset-authorized"),("reset-authorized","schema-reset"),
                             ("schema-reset","new-route-fenced")):
            self.journal.advance(self.plan,before,after)
        self.journal.advance(self.plan,"new-route-fenced",state)

    def test_exact_overlay_covers_all_paths_and_final_is_stock_runtime(self):
        with writer_lease(self.route,self.lock) as lease:
            routes=self.routes(lease)
            self.assertTrue(routes.enter_retryable_maintenance())
            model=json.loads(self.route.read_bytes())
            router=model["http"]["routers"]["hsprod-fresh-maintenance"]
            self.assertEqual(router["rule"],'Host("api.hookstride.com") && PathPrefix("/")')
            self.assertGreater(router["priority"],10001)
            self.assertEqual(router["service"],"hsprod-fresh-maintenance")
            self.assertTrue(routes.switch_new_route_while_fenced())
            self.assertEqual(self.route.read_bytes(),models(self.plan)["new-fenced"])
            with self.assertRaisesRegex(ValueError,"authority changed"):
                routes.open_new_route()
            self.authority("committed")
            self.observer.callback_ok=False
            with self.assertRaisesRegex(ValueError,"callback isolation"):
                routes.open_new_route()
            self.assertEqual(routes.current(),"new-fenced")
            self.observer.callback_ok=True
            self.assertTrue(routes.open_new_route())
            self.assertEqual(self.route.read_bytes(),encode_runtime(self.plan["new_slot"]))
            self.assertNotIn(b"hsprod-fresh-maintenance",self.route.read_bytes())
            self.assertIn(CALLBACK,self.observer.checked)
            self.assertIn((CALLBACK,"30"),self.observer.checked)
            with self.assertRaisesRegex(ValueError,"Unexpected fresh route phase"):
                routes.restore_old_route_while_fenced()
            self.assertTrue(routes.fence_new_writes_for_forward_recovery())
            self.assertEqual(routes.current(),"new-fenced")
            self.assertTrue(routes.open_new_route())

    def test_precommit_restore_keeps_old_fenced_until_durable_authority(self):
        with writer_lease(self.route,self.lock) as lease:
            routes=self.routes(lease)
            routes.enter_retryable_maintenance()
            routes.switch_new_route_while_fenced()
            self.assertTrue(routes.restore_old_route_while_fenced())
            self.assertEqual(routes.current(),"old-fenced")
            with self.assertRaises(ValueError):
                routes.open_old_route()
            self.authority("rollback-authorized")
            self.observer.singleton_ok=False
            with self.assertRaisesRegex(ValueError,"singleton"):
                routes.open_old_route()
            self.observer.singleton_ok=True
            self.assertTrue(routes.open_old_route())
            self.assertEqual(routes.current(),"old")
            self.assertTrue(routes.verify_old_rollback_route())
            self.assertTrue(routes.open_old_route())

    def test_unverified_maintenance_and_unknown_route_refuse(self):
        with writer_lease(self.route,self.lock) as lease:
            routes=self.routes(lease)
            self.observer.maintenance_ok=False
            with self.assertRaisesRegex(ValueError,"not proven"):
                routes.enter_retryable_maintenance()
            self.assertEqual(routes.current(),"old-fenced")
            with self.assertRaisesRegex(ValueError,"not proven"):
                routes.switch_new_route_while_fenced()
            self.route.write_bytes(b"unexpected")
            with self.assertRaisesRegex(ValueError,"Unknown fresh route"):
                routes.restore_old_route_while_fenced()
            self.assertEqual(self.route.read_bytes(),b"unexpected")

    def test_exact_plan_hash_and_lease_required(self):
        with writer_lease(self.route,self.lock) as lease:
            bad={**self.plan,"route_plan_sha256":"0"*64}
            with self.assertRaisesRegex(ValueError,"hash mismatch"):
                FreshRoutes(self.route,lease,bad,self.journal,self.observer)
        with self.assertRaisesRegex(RuntimeError,"writer lease"):
            self.routes(lease)


class MaintenanceResponderTests(TestCase):
    def test_every_valid_method_and_callback_is_retryable_no_body_consumption(self):
        with MaintenanceServer(("127.0.0.1",0)) as server:
            thread=Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                for method,path in (
                    ("POST",CALLBACK),("GET","/api/v2/health/"),("HEAD",CALLBACK),
                    ("DELETE","/control/v2/account/"),("PATCH","/api/v2/events/"),
                    ("OPTIONS","/"),("TRACE","/"),("CUSTOM","/ingest/v2/fixture/"),
                ):
                    with self.subTest(method=method,path=path):
                        conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)
                        try:
                            conn.request(method,path,body=b"synthetic fixture only",
                                         headers={"Authorization":"Bearer synthetic"})
                            response=conn.getresponse()
                            self.assertEqual(response.status,503)
                            self.assertEqual(response.getheader("Retry-After"),"30")
                            self.assertEqual(response.getheader("Cache-Control"),"no-store")
                            self.assertNotIn(b"synthetic",response.read())
                        finally:
                            conn.close()
            finally:
                server.shutdown()
                thread.join(timeout=3)
