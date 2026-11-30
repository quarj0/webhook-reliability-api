import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const m={exports:{}};
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../../src/lib/delivery-preview.ts",import.meta.url),"utf8"),{
 compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS},
}).outputText,{exports:m.exports,module:m,TextEncoder});
const {parseDeliveryPreview,previewRequest,hasPreviewCapability}=m.exports;
test("preview uses sample data only, not credentials",()=>{
 const input=JSON.parse(previewRequest("mapped",'{"status":"payload.status"}',"order.paid",'{"status":"paid"}'));
 assert.deepEqual(Object.keys(input).sort(),["event_type","field_map","payload","payload_format"]);
 assert.equal(previewRequest("raw","","order.paid","x".repeat(17000)),null);
 assert.equal(previewRequest("mapped","not json","order.paid","{}"),null);
 assert.match(previewRequest("raw","","order.paid",'{"amount":9007199254740993}'),/9007199254740993/);
});
test("preview validates byte length and fixed synthetic metadata",()=>{
 const body='{"value":"é"}';
 const result={body,bytes:new TextEncoder().encode(body).length,payload_format:"raw",sample_event_id:"00000000-0000-4000-8000-000000000001",sample_created_at:"2026-01-01T00:00:00+00:00"};
 assert.equal(parseDeliveryPreview(result).body,body);
 assert.equal(parseDeliveryPreview({...result,bytes:body.length}),null);
 assert.equal(parseDeliveryPreview({...result,sample_event_id:"real"}),null);
 assert.equal(parseDeliveryPreview({...result,payload_format:["raw"]}),null);
});

test("stress printable event types and reject controls, unicode and oversized input",()=>{
 for(let i=0;i<10000;i++){
   const type="order.completed."+i;
   const request=previewRequest("raw","",type,'{"status":"paid"}');
   assert.equal(JSON.parse(request).event_type,type);
 }
 for(let i=0;i<32;i++)assert.equal(previewRequest("raw","","order."+String.fromCharCode(i),"{}"),null);
 for(const type of ["","order."+String.fromCharCode(127),"order.é","x".repeat(161)])assert.equal(previewRequest("raw","",type,"{}"),null);
 assert.ok(previewRequest("raw","","x".repeat(160),"{}"));
});

test("preview remains hidden unless the backend explicitly confirms support",()=>{
 assert.equal(hasPreviewCapability({available:true}),true);
 for(const input of [null,undefined,{},false,true,{available:false},{available:1},{available:"true"},[true],Object.create({available:true})])
   assert.equal(hasPreviewCapability(input),false);
 const component=readFileSync(new URL("../../src/components/delivery-payload-preview.tsx",import.meta.url),"utf8");
 assert.match(component,/if\(availableFor!==projectId\)return null/);
 assert.match(component,/result\?\.ok&&hasPreviewCapability\(result\.data\)/);
 const proxy=readFileSync(new URL("../../src/app/api/projects/[projectId]/delivery-preview/route.ts",import.meta.url),"utf8");
 assert.match(proxy,/export async function GET/);
 assert.match(proxy,/!result\?\.ok\|\|!hasPreviewCapability\(result\.data\)/);
});
