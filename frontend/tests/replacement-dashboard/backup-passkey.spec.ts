import { test, expect } from "@playwright/test";
import { createCipheriv, createHash, randomBytes } from "node:crypto";

const keyId="11111111-1111-1111-1111-111111111111";
const browserOrigin="http://localhost:3213";
const user={id:12,email:"fixture@example.invalid",first_name:"Fixture",last_name:"User"};

function cookie(){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const encrypted=Buffer.concat([cipher.update(JSON.stringify({
    version:1,token:"whrctl_fixture_not_a_real_token",expiresAt:Date.now()+600000,
  })),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString("base64url");
}

test("native backup passkey enrolls then verifies a replacement authenticator without retaining proof",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:browserOrigin,httpOnly:true}]);
  const cdp=await context.newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  await cdp.send("WebAuthn.addVirtualAuthenticator",{options:{
    protocol:"ctap2",transport:"internal",hasResidentKey:true,hasUserVerification:true,
    automaticPresenceSimulation:true,isUserVerified:true,
  }});
  const challenge=randomBytes(32).toString("base64url");
  const authChallenge=randomBytes(32).toString("base64url");
  const handle=randomBytes(16).toString("base64url");
  let credentialId="";
  let registered=false;
  let signed=false;
  let recoveryComplete=false;
  const recoveryCodes=Array.from({length:10},(_,i)=>i.toString(16).padStart(16,"0"));
  const seed="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP";
  await page.route("**/api/dashboard/live**",route=>route.fulfill({json:{user,memberships:[],projects:[],capabilities:{}}}));
  await page.route("**/api/dashboard/account**",route=>route.fulfill({json:{user,capabilities:{},session_page:{sessions:[],has_more:false,next_page:null}}}));
  await page.route("**/api/account/authenticator",route=>route.fulfill({json:{enabled:true,can_disable:false,can_rotate:false}}));
  await page.route("**/api/account/authenticator/backup-passkeys",route=>{
    if(route.request().method()==="GET")return route.fulfill({json:{
      available:true,passkeys:registered?[{id:keyId,created_at:"2026-12-21",last_used_at:null}]:[],
    }});
    const body=route.request().postDataJSON();
    if(body.action==="start"){
      expect(body.code).toBe("123456");
      return route.fulfill({json:{proof_id:keyId,publicKey:{
        challenge,rp:{id:"localhost",name:"Hookstride Fixture"},
        user:{id:handle,name:"fixture@example.invalid",displayName:"Fixture User"},
        pubKeyCredParams:[{type:"public-key",alg:-7}],timeout:60000,
        authenticatorSelection:{residentKey:"preferred",userVerification:"required"},
        attestation:"none",
      }}});
    }
    expect(body.action).toBe("complete");
    credentialId=body.credential.id;
    expect(credentialId).toBeTruthy();
    expect(body.credential.response.attestationObject).toBeTruthy();
    registered=true;
    return route.fulfill({json:{id:keyId}});
  });
  await page.goto(browserOrigin+"/dashboard?section=account");
  await page.getByRole("button",{name:"Add backup passkey"}).click();
  await page.getByLabel("Current authenticator or recovery code").fill("123456");
  await page.getByRole("button",{name:"Register backup passkey"}).click();
  await expect(page.getByText("Backup passkey added 21 Dec 2026")).toBeVisible();
  expect(registered).toBe(true);

  await page.route("**/api/auth/mfa/status",route=>route.fulfill({json:{pending:true,enrollment_required:false}}));
  await page.route("**/api/auth/mfa/recovery",route=>{
    const body=route.request().postDataJSON();
    if(body.action==="status")return route.fulfill({json:{available:true}});
    if(body.action==="start")return route.fulfill({json:{proof_id:keyId,publicKey:{
      challenge:authChallenge,rpId:"localhost",userVerification:"required",
      allowCredentials:[{type:"public-key",id:credentialId}],timeout:60000,
    }}});
    if(body.action==="verify"){
      expect(body.credential.id).toBe(credentialId);
      expect(body.credential.response.signature).toBeTruthy();
      signed=true;
      return route.fulfill({json:{proof_id:keyId,secret:seed,uri:"otpauth://totp/Fixture?secret="+seed}});
    }
    expect(body).toEqual({action:"reenroll",proof_id:keyId,code:"654321"});
    recoveryComplete=true;
    return route.fulfill({json:{sign_in_again:true,recovery_codes:recoveryCodes}});
  });
  await page.goto(browserOrigin+"/mfa");
  await page.getByRole("button",{name:"Use backup passkey to recover"}).click();
  await expect(page.getByAltText("Replacement authenticator QR code")).toBeVisible();
  expect(signed).toBe(true);
  await page.getByLabel("New authenticator code").fill("654321");
  await page.getByRole("button",{name:"Verify replacement authenticator"}).click();
  const dialog=page.getByRole("dialog",{name:"Save your replacement recovery codes"});
  await expect(dialog).toBeVisible();
  expect(recoveryComplete).toBe(true);
  const stored=await page.evaluate(()=>JSON.stringify(localStorage)+JSON.stringify(sessionStorage));
  expect(stored).not.toContain(seed);
  expect(stored).not.toContain(recoveryCodes[0]);
  expect(stored).not.toContain(credentialId);
  await dialog.getByRole("button",{name:"Done"}).click();
  await expect(page).toHaveURL(/\/login$/);
});
