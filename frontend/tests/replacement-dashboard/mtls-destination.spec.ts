import { test, expect } from "@playwright/test";
import { createCipheriv, createHash, randomBytes,X509Certificate } from "node:crypto";
import {spawnSync} from "node:child_process";
import {mkdtempSync,readFileSync,rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";

const workspaceId="22222222-2222-2222-2222-222222222222";
const projectId="11111111-1111-1111-1111-111111111111";
const destinationId="55555555-5555-5555-5555-555555555555";
const path=`/api/projects/${projectId}/destinations/${destinationId}/mtls`;
function cookie() {
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12);
  const cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const encrypted=Buffer.concat([cipher.update(JSON.stringify({version:1,token:"whrctl_fixture_not_a_real_token",expiresAt:Date.now()+1800000}),"utf8"),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString("base64url");
}

test("client certificate relay rejects unauthenticated and cross-origin writes",async ({request})=>{
  const unauth=await request.get(path);
  expect(unauth.status()).toBe(401);
  expect(unauth.headers()["cache-control"]).toContain("no-store");
  const cross=await request.put(path,{headers:{Origin:"https://unrelated.example"},data:{certificate_pem:"fixture",private_key_pem:"fixture"}});
  expect(cross.status()).toBe(403);
});

test("Production destination certificate UI is capability gated, never persists keys or claims active mutual TLS",async ({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const receiver={id:destinationId,name:"Enterprise Receiver",transport:"http",url:"https://receiver.example.invalid/webhook",is_active:true,auto_replay_available:false,auto_replay_enabled:false};
  const polling={...receiver,id:"66666666-6666-6666-6666-666666666666",name:"Polling Receiver",transport:"polling",url:""};
  let capability=false;
  await page.route("**/api/dashboard/live**",async route=>{
    const url=new URL(route.request().url());
    if(url.searchParams.get("section")==="destinations")return route.fulfill({json:{results:[polling,receiver],count:2,page:1,hasNext:false,hasPrevious:false,capabilities:{edit:true,mtls:capability}}});
    if(url.searchParams.has("section"))return route.fulfill({json:{usage:{allowance:{effective_plan:"team",events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:"fixture@example.invalid"},capabilities:{},memberships:[{account_id:workspaceId,account_name:"Fixture Workspace",role:"owner"}],projects:[{id:projectId,account_id:workspaceId,account_name:"Fixture Workspace",name:"Backend Project",slug:"backend-project",environment:"production",role:"owner",is_active:true}]}});
  });
  await page.goto("/dashboard?mode=production&section=overview");
  const nav=page.locator("nav");
  await nav.getByRole("button",{name:/Destinations/}).click();
  const button=page.getByRole("button",{name:"Client certificate Enterprise Receiver"});
  await expect(page.getByRole("heading",{name:"Enterprise Receiver"})).toBeVisible();
  await expect(button).toHaveCount(0);
  capability=true;
  await page.reload();
  await expect(button).toBeVisible();
  await expect(page.getByRole("button",{name:"Client certificate Polling Receiver"})).toHaveCount(0);
  let state="not_configured";
  let entitled=false;
  const certificate="-----BEGIN CERTIFICATE-----\nPUBLIC-FIXTURE\n-----END CERTIFICATE-----";
  const privateKey="-----BEGIN PRIVATE KEY-----\nSYNTHETIC-FIXTURE-ONLY\n-----END PRIVATE KEY-----";
  const writes:unknown[]=[];
  await page.route("**"+path,async route=>{
    const req=route.request();
    if(req.method()==="PUT") {writes.push(req.postDataJSON());state="prepared";}
    if(req.method()==="DELETE") {writes.push("revoke");state="revoked";}
    return route.fulfill({json:{entitled,state,activation_available:false,delivery_authentication_enforced:false,
      fingerprint:state==="not_configured"?null:"a".repeat(64),valid_until:state==="not_configured"?null:"2030-01-01T00:00:00Z",updated_at:null}});
  });
  await button.click();
  const dialog=page.getByRole("dialog",{name:"Client certificate settings"});
  await expect(dialog).toContainText("An active Flex, Team or eligible Custom plan is required");
  await expect(dialog.getByRole("button",{name:"Prepare certificate",exact:true})).toHaveCount(0);
  await dialog.getByRole("button",{name:"Done"}).click();
  entitled=true;await button.click();
  await dialog.getByLabel("PEM certificate chain").fill(certificate);
  await dialog.getByLabel("Matching PEM private key").fill(privateKey);
  await dialog.getByRole("button",{name:"Prepare certificate",exact:true}).click();
  await expect(dialog.getByRole("status")).toContainText("Delivery authentication has not changed.");
  await expect(dialog.getByLabel("Matching PEM private key")).toHaveValue("");
  await expect(dialog.getByLabel("PEM certificate chain")).toHaveValue("");
  await dialog.getByRole("button",{name:"Revoke certificate"}).click();
  await dialog.getByRole("button",{name:"Confirm revocation"}).click();
  await expect(dialog.getByRole("status")).toContainText("Stored client identity revoked.");
  expect(writes).toEqual([{certificate_pem:certificate,private_key_pem:privateKey},"revoke"]);
  const storage=await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]));
  expect(storage).not.toContain("SYNTHETIC-FIXTURE-ONLY");
  await dialog.getByRole("button",{name:"Done"}).click();
  await page.locator("aside").getByRole("button",{name:"Testing",exact:true}).click();
  await expect(button).toHaveCount(0);
});

test("inbound mTLS credential relay rejects unauthenticated and cross-origin writes",async({request})=>{
  const inbound=`/api/projects/${projectId}/mtls/inbound`;
  const unauth=await request.get(inbound);
  expect(unauth.status()).toBe(401);
  expect(unauth.headers()["cache-control"]).toContain("no-store");
  const cross=await request.post(inbound,{headers:{Origin:"https://unrelated.example"},data:{name:"fixture",certificate_pem:"fixture",expires_days:90}});
  expect(cross.status()).toBe(403);
  expect((await request.delete(inbound+"/credentials/"+destinationId,{headers:{Origin:"https://unrelated.example"}})).status()).toBe(403);
});

test("inbound mTLS preparation stays scoped and reveals token once without activation",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const inbound=`/api/projects/${projectId}/mtls/inbound`;
  let capability=false;
  const cert="-----BEGIN CERTIFICATE-----\nSYNTHETIC-PUBLIC-FIXTURE\n-----END CERTIFICATE-----";
  const token="whmtls_"+"b".repeat(64);
  const credential={id:destinationId,name:"QA client",masked_key:token.slice(0,15)+"…"+token.slice(-4),certificate_fingerprint:"a".repeat(64),certificate_expires_at:"2030-01-01T00:00:00Z",expires_at:"2030-01-01T00:00:00Z",created_at:"2026-12-21T00:00:00Z",revoked_at:null as string|null};
  let credentials:typeof credential[]=[];
  let entitled=false;
  const writes:unknown[]=[];
  await page.route("**/api/dashboard/live**",async route=>{
    const url=new URL(route.request().url());
    if(url.searchParams.get("section")==="security")return route.fulfill({json:{keys:[],catalog:null,canManage:true,create:true,edit:false,remove:false,inboundMtls:capability}});
    if(url.searchParams.has("section"))return route.fulfill({json:{usage:{allowance:{effective_plan:"team",events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:"fixture@example.invalid"},capabilities:{},memberships:[{account_id:workspaceId,account_name:"Fixture Workspace",role:"owner"}],projects:[{id:projectId,account_id:workspaceId,account_name:"Fixture Workspace",name:"Backend Project",slug:"backend-project",environment:"production",role:"owner",is_active:true}]}});
  });
  await page.route("**"+inbound+"**",async route=>{
    const req=route.request();
    if(req.method()==="POST"){writes.push(req.postDataJSON());credentials=[credential];return route.fulfill({status:201,json:{credential,token,runtime_available:false}});}
    if(req.method()==="DELETE"){writes.push("revoke");credential.revoked_at="2026-12-21T01:00:00Z";return route.fulfill({json:credential});}
    return route.fulfill({json:{project_id:projectId,environment:"production",entitled,runtime_available:false,credentials}});
  });
  await page.goto("/dashboard?mode=production&section=overview");
  await page.locator("nav").getByRole("button",{name:/API Keys/}).click();
  const section=page.getByRole("region",{name:"Inbound mutual TLS"});
  await expect(section).toHaveCount(0);
  capability=true; await page.reload();await expect(section).toBeVisible();
  await expect(section).toContainText("An active Flex, Team or eligible Custom plan is required");
  await expect(section.getByRole("button",{name:"Prepare inbound credential"})).toHaveCount(0);
  entitled=true;await page.reload();
  await section.getByLabel("Credential name").fill("QA client");
  const leaf=section.getByLabel("Public client-authentication leaf certificate (PEM)");
  await leaf.fill(cert+"\n-----BEGIN PRIVATE KEY-----");
  await section.getByRole("button",{name:"Prepare inbound credential"}).click();
  await expect(section.getByRole("alert")).toContainText("only one public client certificate");
  await expect(leaf).toHaveValue("");
  expect(writes).toEqual([]);
  await leaf.fill(cert);
  await section.getByRole("button",{name:"Prepare inbound credential"}).click();
  const dialog=section.getByRole("dialog",{name:"One-time inbound credential"});
  await expect(dialog).toContainText(token);
  await expect(dialog).toContainText("not yet usable");
  await expect(section.getByLabel("Public client-authentication leaf certificate (PEM)")).toHaveValue("");
  await dialog.getByRole("button",{name:"Done"}).click();
  await expect(section).not.toContainText(token);
  await section.getByRole("button",{name:"Revoke credential"}).click();
  await section.getByRole("button",{name:"Confirm revocation"}).click();
  await expect(section).toContainText("QA client · Revoked");
  expect(writes).toEqual([{name:"QA client",certificate_pem:cert,expires_days:90},"revoke"]);
  expect(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]))).not.toContain(token);
  await page.locator("aside").getByRole("button",{name:"Testing",exact:true}).click();
  await expect(section).toHaveCount(0);
});

test("managed inbound CSR is public-only, bounded, scoped, and never promises runtime activation",async({page,context})=>{
  const temporary=mkdtempSync(join(tmpdir(),"hookstride-csr-browser-"));
  const key=join(temporary,"key.pem"),csrPath=join(temporary,"csr.pem"),leafPath=join(temporary,"leaf.pem");
  let csr:string,cert:string;
  try{
    expect(spawnSync("openssl",["req","-new","-newkey","rsa:2048","-nodes","-subj","/CN=QA CSR","-keyout",key,"-out",csrPath],{stdio:"ignore"}).status).toBe(0);
    expect(spawnSync("openssl",["x509","-req","-in",csrPath,"-signkey",key,"-days","30","-out",leafPath],{stdio:"ignore"}).status).toBe(0);
    csr=readFileSync(csrPath,"utf8");cert=readFileSync(leafPath,"utf8");
  }finally{rmSync(temporary,{recursive:true,force:true});}
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const inbound=`/api/projects/${projectId}/mtls/inbound`;
  const token="whmtls_"+"b".repeat(64);
  const credential={id:destinationId,name:"QA CSR",masked_key:token.slice(0,15)+"…"+token.slice(-4),
    certificate_fingerprint:new X509Certificate(cert).fingerprint256.replaceAll(":","").toLowerCase(),
    certificate_expires_at:"2027-01-20T00:00:00Z",expires_at:"2027-01-20T00:00:00Z",created_at:"2026-12-21T00:00:00Z",revoked_at:null};
  const writes:unknown[]=[];let available=false;
  await page.route("**/api/dashboard/live**",async route=>{
    const url=new URL(route.request().url());
    if(url.searchParams.get("section")==="security")return route.fulfill({json:{keys:[],catalog:null,canManage:true,create:true,edit:false,remove:false,inboundMtls:true}});
    if(url.searchParams.has("section"))return route.fulfill({json:{usage:{allowance:{effective_plan:"team",events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:"fixture@example.invalid"},capabilities:{},memberships:[{account_id:workspaceId,account_name:"Fixture Workspace",role:"owner"}],projects:[{id:projectId,account_id:workspaceId,account_name:"Fixture Workspace",name:"Backend Project",environment:"production",role:"owner",is_active:true}]}});
  });
  await page.route("**"+inbound,async route=>{
    if(route.request().method()==="POST"){
      writes.push(route.request().postDataJSON());
      return available?route.fulfill({status:201,json:{credential,token,certificate_pem:cert,runtime_available:false}}):route.fulfill({status:503,json:{detail:"Unavailable"}});
    }
    return route.fulfill({json:{project_id:projectId,environment:"production",entitled:true,runtime_available:false,credentials:[]}});
  });
  await page.goto("/dashboard?mode=production&section=overview");
  await page.locator("nav").getByRole("button",{name:/API Keys/}).click();
  const section=page.getByRole("region",{name:"Inbound mutual TLS"});
  await section.getByRole("radio",{name:/Request a Hookstride-signed/}).check();
  const input=section.getByLabel("Public certificate signing request (PEM)");
  await expect(section.getByLabel("Expires in days")).toHaveAttribute("max","30");
  await expect(section.getByLabel("Expires in days")).toHaveValue("30");
  await section.getByLabel("Credential name").fill("QA CSR");
  await input.fill(csr+"-----BEGIN PRIVATE KEY-----");
  await section.getByRole("button",{name:"Prepare inbound credential"}).click();
  await expect(section.getByRole("alert")).toContainText("Keep your private key on your device");
  expect(writes).toEqual([]);
  await input.fill(csr);
  await section.getByRole("button",{name:"Prepare inbound credential"}).click();
  await expect(section.getByRole("alert")).toContainText("Credential change could not be confirmed");
  await expect(section.getByRole("dialog")).toHaveCount(0);
  expect(writes).toEqual([{name:"QA CSR",csr_pem:csr,expires_days:30}]);
  available=true;
  await section.getByRole("button",{name:"Check again"}).click();
  await section.getByLabel("Credential name").fill("QA CSR");await input.fill(csr);
  await section.getByRole("button",{name:"Prepare inbound credential"}).click();
  const dialog=section.getByRole("dialog",{name:"One-time inbound credential"});
  await expect(dialog).toContainText(token);
  await expect(dialog).toContainText("not yet usable");
  await expect(dialog).toContainText("-----BEGIN CERTIFICATE-----");
  const downloaded=page.waitForEvent("download");
  await dialog.getByRole("button",{name:"Download public certificate"}).click();
  expect((await downloaded).suggestedFilename()).toBe("hookstride-client-certificate.pem");
  await dialog.getByRole("button",{name:"Done"}).click();
  await expect(section).not.toContainText(token);
  await expect(section).not.toContainText("-----BEGIN CERTIFICATE-----");
  const storage=await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]));
  expect(storage).not.toContain(token);expect(storage).not.toContain("BEGIN CERTIFICATE");
  expect(writes).toEqual([{name:"QA CSR",csr_pem:csr,expires_days:30},{name:"QA CSR",csr_pem:csr,expires_days:30}]);
  await page.locator("aside").getByRole("button",{name:"Testing",exact:true}).click();
  await expect(section).toHaveCount(0);
});
