import { defineConfig } from '@playwright/test';
export default defineConfig({
  testDir:'./tests',testMatch:'*.spec.mjs',workers:1,timeout:30_000,
  use:{headless:true,baseURL:'http://127.0.0.1:39487',launchOptions:{executablePath:process.env.HOOKSTRIDE_OPERATOR_CHROMIUM_PATH||undefined}},
  projects:[{name:'desktop',use:{viewport:{width:1366,height:768}}},{name:'mobile',use:{viewport:{width:390,height:844},isMobile:true,hasTouch:true}}],
  webServer:{command:'node --experimental-strip-types tests/worker-fixture.mjs',url:'http://127.0.0.1:39487/__fixture__/ready',reuseExistingServer:false,timeout:20_000},
});
