// Hermetic browser integration harness for the actual compiled Worker and real static export.
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname,resolve,sep } from 'node:path';
import worker from '../../worker.mjs';
import { sampleLegacyDelivery, sampleReport } from './sample-report.mjs';
const root=resolve('out');
let denied=false,legacyOnly=false,requests=[];
const types={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.mjs':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8'};
const ASSETS={async fetch(request){
  const path=resolve(root,'.'+new URL(request.url).pathname);
  if(!path.startsWith(root+sep)) return new Response(null,{status:404});
  try{return new Response(await readFile(path),{headers:{'Content-Type':types[extname(path)]||'application/octet-stream'}})}catch{return new Response(null,{status:404})}
}};
const BACKUPS={async get(){return null}};
globalThis.fetch=async (target,init)=>{
  const url=new URL(target);
  if(url.origin!=='https://api.hookstride.com')throw Error('External network forbidden in fixture');
  requests.push({path:url.pathname,method:init?.method||'GET'});
  if(url.pathname==='/status/')return Response.json({checks:{database:true,cache:true,delivery_pipeline:true}});
  if(init?.headers?.['X-Hookstride-Operator-Assertion']!=='fixture-operator-assertion')throw Error('Missing fixture assertion');
  if(denied)return new Response(null,{status:403});
  if(url.pathname==='/internal/operator/overview/'){if(url.searchParams.get('scope')==='health')return Response.json({authorized:true}); return Response.json(sampleReport(Number(url.searchParams.get('days')||7)))};
  if(url.pathname==='/internal/operator/delivery/')return legacyOnly?new Response(null,{status:404}):Response.json(sampleLegacyDelivery(Number(url.searchParams.get('days')||7)));
  if(url.pathname==='/internal/operator/tickets/')return Response.json({tickets:[],next_page:null});
  return Response.json({});
};
createServer(async(req,res)=>{
  const url=new URL(req.url,'http://127.0.0.1:39487');
  if(url.pathname==='/__fixture__/ready'){res.end('ok');return}
  if(url.pathname==='/__fixture__/reset'){denied=false;legacyOnly=false;requests=[];res.end('ok');return}
  if(url.pathname==='/__fixture__/legacy-backend'){legacyOnly=true;res.end('ok');return}
  if(url.pathname==='/__fixture__/deny'){denied=true;res.end('ok');return}
  if(url.pathname==='/__fixture__/requests'){res.setHeader('Content-Type','application/json');res.end(JSON.stringify(requests));return}
  const headers=new Headers();
  if(!url.searchParams.has('unsigned'))headers.set('Cf-Access-Jwt-Assertion','fixture-operator-assertion');
  // Never contact production, the Worker receives only a synthetic signed header.
  const response=await worker.fetch(new Request('https://ops.hookstride.com'+url.pathname+url.search,{method:req.method,headers}),{ASSETS,BACKUPS});
  res.writeHead(response.status,Object.fromEntries(response.headers));res.end(Buffer.from(await response.arrayBuffer()));
}).listen(39487,'127.0.0.1');
