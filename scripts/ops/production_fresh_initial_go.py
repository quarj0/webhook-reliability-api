"""Owner-only initial generation preparation; no starts or routes.

The private Compose template is used to create never-started seed services.
Reuse the existing Docker lifecycle clone code to construct their exact
generation aliases before the ordinary dual-runtime rollout controller adopts
them. Only the separately approved same-DB launch journal can call this.
"""
import argparse
import json
import os
import re
import stat
from pathlib import Path

from production_fresh_cutover import Journal, fingerprint, unique, validate
from production_full_stack_docker import DockerEngine
from production_full_stack_drain import GO_PROJECT, require_cleanly_stopped
from production_full_stack_go import ingress_profile, worker_profile
from production_route_transaction import PRODUCTION_LOCK, PRODUCTION_ROUTE, writer_lease

ROLES=("go-api","go-destination-probe","go-worker")
ID=re.compile(r"[0-9a-f]{64}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_private_json(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        info=os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid()
                and info.st_nlink==1 and not info.st_mode&0o077,"Untrusted owner plan file")
        raw=stream.read(32769)
    require(0<len(raw)<=32768,"Invalid owner plan size")
    return json.loads(raw,object_pairs_hook=unique)


def stage_initial_go(engine, lease, route, journal, plan, seeds):
    lease.require(route)
    validate(plan)
    journal.ensure_durable(plan,"schema-reset")
    require(engine.project==GO_PROJECT and type(seeds) is dict and set(seeds)==set(ROLES)
            and all(type(v) is str and ID.fullmatch(v) for v in seeds.values())
            and len(set(seeds.values()))==3,"Exact Go template IDs required")
    image_ref=plan["images"]["go"]
    revision=plan["candidate_revision"]
    image=engine.image(image_ref)
    require(image_ref in image.get("RepoDigests",[])
            and image["Config"]["Labels"].get("org.opencontainers.image.revision")==revision
            and isinstance(image.get("Id"),str),"Verified Go image not present")
    prepared={}
    shared=set()
    for role in ROLES:
        seed=engine.inspect(seeds[role])
        labels=seed["Config"]["Labels"]
        expected="hookstride-prod-managed-"+role+"-"+revision[:7]
        require(seed["Id"]==seeds[role] and seed["Name"]!="/"+expected
                and labels.get("com.docker.compose.project")==GO_PROJECT
                and labels.get("com.docker.compose.service")==role
                and seed["Config"]["Image"]==image_ref and seed["Image"]==image["Id"]
                and seed["State"]["Status"]=="created" and not seed["State"]["Running"],
                "Seed is not a never-started exact image template")
        require(all(item["Id"]==seed["Id"] or "/"+expected in item["Names"]
                    for item in engine.containers(role,running=False)),
                "Unknown Go generation in initial scope")
        engine.set_restart_policy(seed["Id"],"no")
        seed=engine.inspect(seed["Id"])
        require_cleanly_stopped(seed)
        if role=="go-worker":
            peer=engine.create_peer(role,seed,image_ref,image["Id"],revision)
        else:
            peer=engine.create_ingress_peer(role,seed,image_ref,image["Id"],revision)
        obj=engine.inspect(peer)
        require(obj["Id"]==peer and obj["Name"]=="/"+expected
                and obj["Image"]==image["Id"],"Managed initial peer identity drift")
        require_cleanly_stopped(obj)
        if role=="go-worker":
            worker_profile(engine,obj,revision)
        else:
            shared.add(ingress_profile(engine,role,obj,revision))
        prepared[role]=peer
    require(len(shared)==1,"Initial ingress bridges differ")
    # Never automatically delete templates, start an API/worker, or change
    # credentials/route. Owner may remove only these exact fenced seed IDs
    # after all managed peers have been verified and the manifest retained.
    return {"revision":revision,"managed":prepared,"never_started_seeds":seeds}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan",required=True)
    parser.add_argument("--journal",required=True)
    parser.add_argument("--seeds",required=True)
    parser.add_argument("--confirm-plan-sha256",required=True)
    args=parser.parse_args()
    require(os.geteuid()==0,"Owner root launch context required")
    plan=validate(read_private_json(args.plan))
    require(fingerprint(plan)==args.confirm_plan_sha256,"Exact owner launch approval required")
    seeds=read_private_json(args.seeds)
    with writer_lease(PRODUCTION_ROUTE,PRODUCTION_LOCK) as lease:
        result=stage_initial_go(DockerEngine(GO_PROJECT),lease,PRODUCTION_ROUTE,
                                Journal(Path(args.journal)),plan,seeds)
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":
    main()
