// Exercise the actual IP helper in the pinned Cloudflare Worker runtime, with
// DEV date and latest date supported by the locked local binary. Production
// uses a later date than this binary supports; do not imply it was emulated.
// No provider calls or credentials.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createRequire,stripTypeScriptTypes} from 'node:module';
import {pathToFileURL} from 'node:url';
const require=createRequire(import.meta.url);
const cfRequire=createRequire(require.resolve('cf/package.json'));
const {Miniflare,convertV4MiniflareOptions}=await import(pathToFileURL(cfRequire.resolve('miniflare')).href);
const values=stripTypeScriptTypes(await readFile(new URL('../../src/lib/login-metadata-values.ts',import.meta.url),'utf8'));
const cases=[
  ['1.1.1.1','frontend_edge','1.1.1.1'],
  ['2606:4700:4700::1111','frontend_edge','2606:4700:4700::1111'],
  ['8.8.8.8','api_peer',null], ['192.0.2.1','frontend_edge',null],
  ['10.0.8.7','frontend_edge',null], ['224.0.0.1','frontend_edge',null],
  ['100.64.0.1','frontend_edge',null], ['2a06:98c0:3600::103','frontend_edge',null],
  ['2001:db8::1','frontend_edge',null], ['fc00::1','frontend_edge',null],
  ['::ffff:8.8.8.8','frontend_edge',null], ['1.1.1.1,8.8.8.8','frontend_edge',null],
  ['fe80::1%eth0','frontend_edge',null], ['01.1.1.1','frontend_edge',null],
];
const script=values+`
export default {fetch(){
  const origin='https://hookstride.com';
  const edge=(patch={},url=origin+'/api/auth/verify')=>({url,headers:new Headers({host:'hookstride.com','cf-connecting-ip':'1.1.1.1',...patch})});
  return Response.json({
    ips:${JSON.stringify(cases)}.map(([ip,source])=>publicSessionIp(ip,source)),
    edge:[
      cloudflareVisitorIp(edge(),'cloudflare',origin),
      cloudflareVisitorIp(edge({'cf-worker':'other.example'}),'cloudflare',origin),
      cloudflareVisitorIp(edge({host:'other.example'}),'cloudflare',origin),
      cloudflareVisitorIp(edge({},'https://other.example/api/auth/verify'),'cloudflare',origin),
      cloudflareVisitorIp(edge({'cf-connecting-ip':'','x-forwarded-for':'8.8.8.8'}),'cloudflare',origin),
      cloudflareVisitorIp(edge(),undefined,origin),
    ]
  });
}};
`;
for(const compatibilityDate of ['2026-10-23','2026-10-26']){
  const runtime=new Miniflare(convertV4MiniflareOptions({
    name:'login-metadata-runtime-fixture',modules:true,script,compatibilityDate,
    compatibilityFlags:['nodejs_compat'],
  }));
  try{
    const response=await runtime.dispatchFetch('http://fixture.invalid/');
    assert.equal(response.status,200);
    assert.deepEqual(await response.json(),{
      ips:cases.map(item=>item[2]),edge:['1.1.1.1',null,null,null,null,null],
    });
    console.log('Pinned workerd IP provenance fixture passed: '+compatibilityDate);
  }finally{await runtime.dispose();}
}
