// Production-mode evidence against a temporary, isolated shop database.
if (!process.env.CAM_ADMIN_PIN) throw new Error('Set CAM_ADMIN_PIN to the isolated shop admin PIN before running this tour.');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require(process.env.PLAYWRIGHT_CORE_PATH || '/tmp/cam-tour-browser/node_modules/playwright-core');
const base = process.env.TOUR_PRODUCTION_URL || 'http://127.0.0.1:18765';
(async () => {
    const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH || '/usr/bin/google-chrome',headless:true,args:['--no-sandbox']});
    const page = await browser.newPage({viewport:{width:1280,height:800}});
    page.setDefaultTimeout(10000);
    const evidence=[],errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    try {
        await page.goto(base+'/static/index.html');
        await page.locator('.login-card').waitFor();
        await page.keyboard.type(process.env.CAM_ADMIN_PIN);
        await page.locator('#loginBtn').click();
        await page.locator('.login-overlay').waitFor({state:'hidden'});
        const before=await (await page.request.get(base+'/health')).json();
        const identity=await page.evaluate(()=>Session.token());
        const writes=[];
        page.on('request',r=>{if(!['GET','HEAD'].includes(r.method()))writes.push(r.method()+' '+new URL(r.url()).pathname);});
        await page.locator('#tourStart').click();
        for(let i=1;i<=6;i++) {
            await page.locator('.tour-layer').waitFor();
            const info=await page.locator('.tour-layer').evaluate(el=>({type:el.dataset.type,target:el.dataset.target,counter:el.querySelector('.tour-counter').textContent}));
            assert.equal(info.type,'info');
            assert.match(info.counter,/Screen orientation/);
            assert.equal(await page.locator('.tour-chapters').count(),0);
            assert.equal(new URL(page.url()).pathname,'/static/index.html');
            assert.equal(await page.evaluate(()=>Session.token()),identity);
            evidence.push(`orientation ${i}/6 type=info page=entry target=${info.target}`);
            await page.locator('[data-tour="next"]').click();
        }
        assert.equal(await page.locator('.tour-layer').count(),0);
        assert.deepEqual(writes,[],'production replay made a write or changed sign-in');
        const after=await (await page.request.get(base+'/health')).json();
        assert.deepEqual(after.database,before.database);
        for(const [method,path] of [['get','/api/demo/tour-scenario'],['post','/api/auth/demo-login'],['post','/api/demo/reset']]) {
            const result=await page.request[method](base+path);
            assert.equal(result.status(),404);
            evidence.push(`${method.toUpperCase()} ${path} -> 404`);
        }
        assert.equal(errors.length,0,errors.join('\n'));
        evidence.push('Production replay: 6 info steps, no navigation, no sign-in change, no API writes, database counts unchanged.');
        console.log(evidence.join('\n'));
        fs.writeFileSync('/tmp/cam-tour-production-log.txt',evidence.join('\n')+'\n');
    } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
