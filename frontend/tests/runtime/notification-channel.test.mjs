import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const m={exports:{}};
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../../src/lib/notification-channel.ts",import.meta.url),"utf8"),{
  compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS},
}).outputText,{exports:m.exports,module:m,URL});
const {parseChannelState,parseChannelInput}=m.exports;
test("channel state is sanitized and fail-closed",()=>{
 const state={available:["email","slack"],selected:"slack",configured:true,active:true,url:"SECRET"};
 assert.equal(parseChannelState(state).selected,"slack");
 assert.equal(Object.hasOwn(parseChannelState(state),"url"),false);
 assert.equal(parseChannelState({...state,available:["email"]}),null);
 assert.equal(parseChannelState({...state,available:["email"],active:false}).active,false);
 assert.equal(parseChannelState({...state,configured:false}),null);
});
test("strict channel writes reject credentials in authority and invalid Slack hosts",()=>{
 assert.equal(parseChannelInput({kind:"slack",url:"https://hooks.slack.com/services/T/B/S"}).kind,"slack");
 for(const url of ["https://hooks.slack.com.evil.net/services/T/B/S","https://hooks.slack.com/services/T/B/S?x=1","https://user:pass@example.net/","http://example.net/","https://example.net:8080/"]) assert.equal(parseChannelInput({kind:"slack",url}),null);
 assert.equal(parseChannelInput({kind:"webhook",url:"https://example.net/alert",secret:"a".repeat(32)}).kind,"webhook");
 assert.equal(parseChannelInput({kind:"webhook",url:"https://example.net/alert",secret:"short"}),null);
 assert.equal(parseChannelInput({kind:"email",url:"https://example.net"}),null);
});
