"""Synthetic Docker objects only; no actual host or container changes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from production_fresh_cutover import Journal
from production_fresh_initial_go import ROLES, stage_initial_go
from production_full_stack_drain import GO_PROJECT
from production_route_transaction import writer_lease
from test_production_fresh_cutover import plan


class Engine:
    project=GO_PROJECT

    def __init__(self, value):
        self.events=[]
        self.objects={}
        self.plan=value
        self.ref=value["images"]["go"]
        self.image_id="sha256:"+"9"*64
        self.seeds=dict(zip(ROLES,("1"*64,"2"*64,"3"*64),strict=True))
        for role,identity in self.seeds.items():
            self.objects[identity]=self.obj(role,identity,"/seed-"+role,"unless-stopped")

    def obj(self, role, identity, name, restart):
        return {"Id":identity,"Name":name,"Image":self.image_id,
                "Config":{"Image":self.ref,"Labels":{"com.docker.compose.project":GO_PROJECT,
                    "com.docker.compose.service":role}},
                "HostConfig":{"RestartPolicy":{"Name":restart,"MaximumRetryCount":0}},
                "State":{"Status":"created","Running":False}}

    def image(self, ref):
        assert ref==self.ref
        return {"Id":self.image_id,"RepoDigests":[ref],
                "Config":{"Labels":{"org.opencontainers.image.revision":self.plan["candidate_revision"]}}}

    def inspect(self, identity):
        return self.objects[identity]

    def containers(self, role, *, running=True):
        assert running is False
        return [{"Id":v["Id"],"Names":[v["Name"]]} for v in self.objects.values()
                if v["Config"]["Labels"]["com.docker.compose.service"]==role]

    def set_restart_policy(self, identity, policy):
        assert policy=="no"
        self.events.append(("fence",identity))
        self.objects[identity]["HostConfig"]["RestartPolicy"]["Name"]="no"

    def _clone(self, role, seed, image, image_id, revision):
        assert seed["HostConfig"]["RestartPolicy"]["Name"]=="no"
        assert image==self.ref and image_id==self.image_id
        identity=chr(ord("a")+ROLES.index(role))*64
        name="/hookstride-prod-managed-"+role+"-"+revision[:7]
        self.objects[identity]=self.obj(role,identity,name,"no")
        self.events.append(("clone",identity))
        return identity

    def create_peer(self,*args):
        assert args[0]=="go-worker"
        return self._clone(*args)

    def create_ingress_peer(self,*args):
        assert args[0] in ROLES[:2]
        return self._clone(*args)


class InitialGoTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.route=root/"route"
        self.route.write_text("synthetic")
        self.lock=root/"lease"
        self.plan=plan()
        self.journal=Journal(root/"journal")
        self.journal.begin(self.plan)
        for before,after in (("prepared","maintenance"),("maintenance","old-drained"),
                             ("old-drained","reset-authorized"),("reset-authorized","schema-reset")):
            self.journal.advance(self.plan,before,after)

    def test_exact_seed_clones_only_no_start_or_delete(self):
        engine=Engine(self.plan)
        with (
            writer_lease(self.route,self.lock) as lease,
            patch("production_fresh_initial_go.ingress_profile",return_value="private") as ingress,
            patch("production_fresh_initial_go.worker_profile") as worker,
        ):
            result=stage_initial_go(engine,lease,self.route,self.journal,self.plan,engine.seeds)
        self.assertEqual(set(result["managed"]),set(ROLES))
        self.assertEqual(result["never_started_seeds"],engine.seeds)
        self.assertEqual(len(engine.events),6)
        self.assertEqual(ingress.call_count,2)
        worker.assert_called_once()
        self.assertTrue(all(obj["State"]["Status"]=="created" for obj in engine.objects.values()))

    def test_unknown_or_running_template_refused_before_mutation(self):
        engine=Engine(self.plan)
        first=engine.objects[engine.seeds[ROLES[0]]]
        first["State"]["Running"]=True
        with writer_lease(self.route,self.lock) as lease, self.assertRaisesRegex(ValueError,"Seed"):
            stage_initial_go(engine,lease,self.route,self.journal,self.plan,engine.seeds)
        self.assertFalse(engine.events)
