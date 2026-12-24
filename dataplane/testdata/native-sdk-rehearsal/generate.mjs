import Stripe from 'stripe';
import { Webhook } from 'standardwebhooks';
import { sign, verify } from '@octokit/webhooks-methods';
import fs from 'node:fs';
import {createHmac} from 'node:crypto';
const now = new Date();
const ts = Math.floor(now.getTime()/1000);
const body = '{\n  "id": "sdk_fixture_01", "type": "invoice.paid", "data": {"reference":"fixture-314","opaque":"not-forwarded","amount":42}}\n';
const altered = body.replace('42','43');
const standardSecret = 'whsec_'+Buffer.alloc(32,15).toString('base64');
const wh = new Webhook(standardSecret);
function swHeaders(payload,id='msg_sdk_fixture_01',date=now) {
  const headers={'Webhook-Id':id, 'Webhook-Timestamp':String(Math.floor(date.getTime()/1000)), 'Webhook-Signature':wh.sign(id,date,payload)};
  return headers;
}
const sw=swHeaders(body); wh.verify(body,sw);
const stripeSecret='whsec_fictional_local_fixture_23';
const stripe=Stripe;
const stripeHeaders=(payload,stamp=ts)=> ({'Stripe-Signature':stripe.webhooks.generateTestHeaderString({payload,secret:stripeSecret,timestamp:stamp})});
const sh=stripeHeaders(body); stripe.webhooks.constructEvent(body,sh['Stripe-Signature'],stripeSecret);
const githubSecret='fictional_github_local_fixture';
const gh=await sign(githubSecret,body); if(!(await verify(githubSecret,body,gh)))throw Error('Octokit verification failed');
const stale=new Date(now.getTime()-900000);
const paystackBody=body.replace('"type": "invoice.paid"','"event": "charge.success"');
const paystackChanged=paystackBody.replace('42','43');
const paystackLegacy='fixture-paystack-legacy-signing-secret';
const paystackV2='whsec_fixture-paystack-v2-signing-secret';
const paystackLegacyHeaders=(payload)=>({'X-Paystack-Signature':createHmac('sha512',paystackLegacy).update(payload).digest('hex')});
const paystackV2Headers=(payload,stamp=ts)=>({'Paystack-Signature':'t='+stamp+',v1=whk_fixture:'+createHmac('sha512',paystackV2).update(stamp+'.'+payload).digest('hex')});
const cases=[
 {provider:'standard_webhooks',generator:'standardwebhooks@1.4.2',secret:standardSecret,eventType:'invoice.paid',body,headers:sw,changedBody:altered,changedHeaders:swHeaders(altered),staleHeaders:swHeaders(body,'msg_sdk_fixture_01',stale),newIdentityHeaders:swHeaders(body,'msg_sdk_fixture_02')},
 {provider:'stripe',generator:'stripe@23.4.0', secret:stripeSecret,eventType:'invoice.paid',body,headers:sh,changedBody:altered,changedHeaders:stripeHeaders(altered),staleHeaders:stripeHeaders(body,ts-900)},
 {provider:'github',generator:'@octokit/webhooks-methods@6.0.0',secret:githubSecret,eventType:'github.event',body,headers:{'X-Hub-Signature-256':gh,'X-Github-Event':'push','X-Github-Delivery':'foreign-untrusted-id'},changedBody:altered,changedHeaders:{'X-Hub-Signature-256':await sign(githubSecret,altered),'X-Github-Event':'push','X-Github-Delivery':'foreign-untrusted-id'}},
 {provider:'paystack',generator:'Paystack legacy documented HMAC wire fixture',secret:paystackLegacy,eventType:'charge.success',body:paystackBody,headers:paystackLegacyHeaders(paystackBody),changedBody:paystackChanged,changedHeaders:paystackLegacyHeaders(paystackChanged)},
 {provider:'paystack',generator:'Paystack v2 HMAC wire fixture',secret:paystackV2,eventType:'charge.success',body:paystackBody,headers:paystackV2Headers(paystackBody),changedBody:paystackChanged,changedHeaders:paystackV2Headers(paystackChanged),staleHeaders:paystackV2Headers(paystackBody,ts-900)}
];
fs.writeFileSync(process.argv[2],JSON.stringify(cases),{mode:0o600});
console.log(cases.map(x=>x.generator).join(', '));
