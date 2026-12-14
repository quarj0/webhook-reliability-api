"use client";
import { useState, type FormEvent } from "react";
import { AcquisitionCode } from "@/components/acquisition-code";

export function DeveloperTool({kind}:{kind:string}){
 const [body,setBody]=useState('{"event_type":"order.paid","payload":{"order_id":"1042"}}');
 const [secret,setSecret]=useState("");
 const [timestamp,setTimestamp]=useState("");
 const [signature,setSignature]=useState("");
 const [base,setBase]=useState("5");
 const [cap,setCap]=useState("3600");
 const [attempts,setAttempts]=useState("8");
 const [result,setResult]=useState("");
 const [error,setError]=useState("");
 const [busy,setBusy]=useState(false);
 const signing=kind.includes("signature");
 const verifying=kind.endsWith("verifier");
 const json=kind.endsWith("validator");
 const retry=kind.endsWith("calculator");
 async function run(event:FormEvent<HTMLFormElement>){
  event.preventDefault();setError("");setResult("");setBusy(true);
  try{
   if(signing){
    if(!secret||!/^\d{1,12}$/.test(timestamp))throw Error("Enter a disposable secret and a Unix timestamp in seconds.");
    if(body.length>1000000||secret.length>4096)throw Error("Sample exceeds the local tool limit.");
    const encoder=new TextEncoder();
    const key=await crypto.subtle.importKey("raw",encoder.encode(secret),{name:"HMAC",hash:"SHA-256"},false,["sign","verify"]);
    const bytes=encoder.encode(timestamp+"."+body);
    if(verifying){
     if(!/^v1=[0-9a-f]{64}$/i.test(signature))throw Error("Enter v1= followed by 64 hexadecimal characters.");
     const supplied=Uint8Array.from(signature.slice(3).match(/.{2}/g)!,x=>parseInt(x,16));
     const matches=await crypto.subtle.verify("HMAC",key,supplied,bytes);
     setResult(matches?"Digest matches the supplied body, timestamp and secret. Freshness is not checked.":"Digest does not match.");
    }else{
     const digest=new Uint8Array(await crypto.subtle.sign("HMAC",key,bytes));
     setResult("v1="+Array.from(digest,x=>x.toString(16).padStart(2,"0")).join(""));
    }
   }else if(json){
    if(body.length>1000000)throw Error("Sample exceeds the local tool limit.");
    JSON.parse(body);setResult("Valid JSON. Exact input preserved below:\n"+body);
   }else if(retry){
    const b=Number(base),c=Number(cap),n=Number(attempts);
    if(!Number.isInteger(b)||b<1||b>86400||!Number.isInteger(c)||c<b||c>604800||!Number.isInteger(n)||n<1||n>30)throw Error("Use whole seconds: base 1–86400, cap at least base and at most 604800, attempts 1–30.");
    let total=0;setResult(Array.from({length:n},(_,i)=>{const delay=Math.min(c,b*2**i);total+=delay;return "Retry "+(i+1)+": wait "+delay+"s · elapsed "+total+"s";}).join("\n"));
   }else setResult(crypto.randomUUID());
  }catch(e){setError(e instanceof Error?e.message:"Unable to process the sample.");}finally{setBusy(false);}
 }
 function clear(){setResult("");setError("");}
 return <form className="acq-tool" onSubmit={run} autoComplete="off">
  {(signing||json)&&<label>{signing?"Exact raw body (UTF-8)":"JSON payload"}<textarea value={body} maxLength={1000000} onChange={e=>{setBody(e.target.value);clear();}} spellCheck={false}/></label>}
  {signing&&<><label>Disposable signing secret<input type="password" value={secret} maxLength={4096} onChange={e=>{setSecret(e.target.value);clear();}} required autoComplete="off"/></label><label>Unix timestamp in seconds<input inputMode="numeric" value={timestamp} onChange={e=>{setTimestamp(e.target.value);clear();}} required/></label><button className="button button-outline" type="button" onClick={()=>{setTimestamp(String(Math.floor(Date.now()/1000)));clear();}}>Use current timestamp</button></>}
  {verifying&&<label>Provided v1 signature<input value={signature} onChange={e=>{setSignature(e.target.value);clear();}} required spellCheck={false}/></label>}
  {retry&&<><label>Initial delay (seconds)<input type="number" min={1} max={86400} value={base} onChange={e=>{setBase(e.target.value);clear();}} required/></label><label>Maximum delay (seconds)<input type="number" min={1} max={604800} value={cap} onChange={e=>{setCap(e.target.value);clear();}} required/></label><label>Number of retries<input type="number" min={1} max={30} value={attempts} onChange={e=>{setAttempts(e.target.value);clear();}} required/></label></>}
  <button type="submit" className="button button-dark" disabled={busy}>{busy?"Processing…":verifying?"Verify digest":signing?"Generate signature":json?"Validate JSON":retry?"Calculate delays":"Generate key"}</button>
  {error&&<p role="alert">{error}</p>}
  <div aria-live="polite">{result&&<AcquisitionCode label="Result" code={result}/>}</div>
 </form>;
}
