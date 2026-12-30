import {test,expect} from "@playwright/test";
import {parseAdvancedAnalytics} from "../../src/lib/advanced-analytics";
import {analyticsSnapshot,analyticsProject,analyticsOtherProject} from "../replacement-dashboard/advanced-analytics-fixture.mjs";

test("main analytics uses exact scoped real histogram receipts and legacy percentile-only reports @device-independent",async({request})=>{
  const snapshot=analyticsSnapshot();
  expect(parseAdvancedAnalytics(snapshot,analyticsProject,"7d")).toEqual(snapshot);
  expect(parseAdvancedAnalytics(snapshot,analyticsOtherProject,"7d")).toBeNull();
  expect(parseAdvancedAnalytics({...snapshot,environment:"testing"},analyticsProject,"7d")).toBeNull();
  const legacy=structuredClone(snapshot);
  for(const row of [legacy.current,legacy.previous,...legacy.sources,...legacy.destinations].filter(Boolean))
    for(const stage of Object.values(row!.latency)) delete (stage as {histogram?:unknown}).histogram;
  expect(parseAdvancedAnalytics(legacy,analyticsProject,"7d")).toEqual(legacy);
  const path="/api/projects/"+analyticsProject+"/advanced-analytics";
  expect((await request.get(path+"?window=7d")).status()).toBe(401);
  expect((await request.get(path+"?window=7d&window=1h")).status()).toBe(400);
  expect((await request.get(path+"?window=360d")).status()).toBe(400);
});
