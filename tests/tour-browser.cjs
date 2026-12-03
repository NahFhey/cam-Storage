// Run against an isolated demo server. All artifacts and dependencies live in /tmp.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require(process.env.PLAYWRIGHT_CORE_PATH || '/tmp/cam-tour-browser/node_modules/playwright-core');
const base = process.env.TOUR_BASE_URL || 'http://127.0.0.1:18764';
const key = 'cam_normal_day_tour_v1';
(async () => {
    const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH || '/usr/bin/google-chrome',headless:true,args:['--no-sandbox']});
    const page = await browser.newPage({viewport:{width:1280,height:800}});
    page.setDefaultTimeout(12000);
    const errors = [], warnings = [], log = [];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('console',m=>{if(m.type()==='warning') warnings.push(m.text());});
    try {
        await page.goto(base+'/');
        await page.waitForFunction(()=>window.CamTour);
        await page.locator('#takeTour').click();
        await page.getByRole('button',{name:'Reset and start',exact:true}).click();
        await page.locator('.tour-layer').waitFor();
        const initial = await (await page.request.get(base+'/api/analytics/station-counts')).json();
        let scenario, finished = false;
        for(let turns=0;turns<120;turns++) {
            await page.locator('.tour-layer').waitFor();
            await page.waitForTimeout(300);
            const step = await page.locator('.tour-layer').evaluate(el=>({chapter:Number(el.dataset.chapter),step:Number(el.dataset.step),type:el.dataset.type,target:el.dataset.target,title:el.querySelector('h2').textContent}));
            const token = `${step.chapter}.${step.step}`;
            const visible = await page.locator(step.target).first().isVisible();
            log.push(`${token} ${new URL(page.url()).pathname} ${step.target} found=${visible?'yes':'no'}`);
            console.log(log.at(-1));
            assert(visible,`missing ${token}: ${step.target}`);
            assert.equal(await page.locator('[data-tour="skip"]').isVisible(),false,`${token} prematurely offers Skip`);
            if(token==='7.3') await page.screenshot({path:'/tmp/cam-tour-chapter-7.png'});
            scenario = await page.evaluate(k=>JSON.parse(localStorage.getItem(k)).scenario,key);
            const oldIndex = await page.evaluate(k=>JSON.parse(localStorage.getItem(k)).index,key);
            if(step.type==='action') {
                assert.equal(await page.locator('[data-tour="next"]').count(),0,`${token} has Next`);
                const brand = await page.locator('.brand').boundingBox();
                const oldUrl = page.url();
                await page.mouse.click(brand.x+brand.width/2,brand.y+brand.height/2);
                await page.waitForTimeout(100);
                assert.equal(page.url(),oldUrl,`${token} outside click navigated`);
                assert.equal(await page.evaluate(k=>JSON.parse(localStorage.getItem(k)).index,key),oldIndex,`${token} outside click advanced`);
                if(token==='1.2') {
                    await page.screenshot({path:'/tmp/cam-tour-chapter-1.png'});
                    await page.locator('#demoLoginBtn').click();
                    assert.equal(await page.evaluate(()=>Session.isLoggedIn()),false,'PIN step allowed demo-login');
                    await page.keyboard.type('9999'); await page.locator('#loginBtn').click();
                    await page.locator('#loginError').filter({hasText:'Invalid PIN'}).waitFor();
                    assert.match(await page.locator('.tour-hint').textContent(),/6101/);
                    await page.keyboard.type('6101');
                    await page.locator('#loginBtn').click();
                } else if(step.target==='#lookupForm') {
                    const id = step.chapter===4 ? scenario.replacement.display_id : scenario.sharpening_set.display_id;
                    await page.locator('#entryInput').fill('wrong-id'); await page.locator('#lookupBtn').click();
                    assert.equal(await page.evaluate(k=>JSON.parse(localStorage.getItem(k)).index,key),oldIndex);
                    assert.match(await page.locator('.tour-hint').textContent(),/requested ID/);
                    await page.locator('#entryInput').fill(id); await page.locator('#lookupBtn').click();
                } else if(step.target==='#sharedValue') {
                    await page.reload();
                    await page.locator('dialog #sharedValue').waitFor();
                    await page.locator('.tour-layer').waitFor();
                    assert.equal(await page.evaluate(k=>JSON.parse(localStorage.getItem(k)).index,key),oldIndex,'material-dialog reload changed progress');
                    await page.locator('#sharedValue').fill('0.015');
                    await page.locator('dialog .dialog-actions [data-action="confirm"]').click();
                } else await page.locator(step.target).first().click();
            } else {
                // A callout and its highlighted target must have disjoint visible rectangles.
                const geometry = await page.evaluate(selector=>{
                    const a=document.querySelector(selector).getBoundingClientRect(),b=document.querySelector('.tour-callout').getBoundingClientRect();
                    return {overlap:a.left<b.right&&a.right>b.left&&Math.max(0,a.top)<b.bottom&&Math.min(innerHeight,a.bottom)>b.top,target:{x:a.x,y:a.y,w:a.width,h:a.height},box:{x:b.x,y:b.y,w:b.width,h:b.height}};
                },step.target);
                assert(!geometry.overlap,`${token} callout covers target: ${JSON.stringify(geometry)}`);
                if(token==='4.10') await page.screenshot({path:'/tmp/cam-tour-chapter-4.png'});
                if(step.title==='That’s a normal day') {finished=true; break;}
                if(token==='4.3') {
                    await page.reload(); await page.locator('.tour-layer').waitFor();
                    assert.equal(await page.evaluate(k=>JSON.parse(localStorage.getItem(k)).index,key),oldIndex,'reload changed progress');
                }
                await page.locator('[data-tour="next"]').click();
            }
            await page.waitForFunction(([k,n])=>{const v=JSON.parse(localStorage.getItem(k));return v&&v.index!==n;},[key,oldIndex]);
        }
        assert(finished,'did not reach end card');
        const final = await (await page.request.get(base+'/api/analytics/station-counts')).json();
        const counts = rows=>Object.fromEntries(rows.map(r=>[r.station,r.count]));
        const before=counts(initial),after=counts(final),size=scenario.sharpening_set.cam_ids.length;
        assert.equal(after.active,before.active);
        assert.equal(after.cabinet,before.cabinet-1+size);
        assert.equal(after.sharpen,before.sharpen+1-size);
        assert.equal(after.refill,before.refill);
        const token=await page.evaluate(()=>Session.token());
        const headers={Authorization:'Bearer '+token};
        const paired=await (await page.request.get(base+'/api/cam-items/'+scenario.replacement.paired_cam_id,{headers})).json();
        assert.equal(paired.cam_item.status_station,'sharpen');
        assert.equal(errors.length,0,errors.join('\n'));
        assert.equal(warnings.filter(w=>w.includes('Tour target missing')).length,0,warnings.join('\n'));
        console.log('COUNTS initial='+JSON.stringify(before)+' final='+JSON.stringify(after)+' sharpened_set_size='+size);
        console.log('END CARD reached; every action has no Next and blocks outside clicks; reload and wrong-input checks passed.');
        fs.writeFileSync('/tmp/cam-tour-browser-log.txt',log.join('\n')+'\nCOUNTS '+JSON.stringify({before,after,size})+'\n');
        await page.locator('[data-tour="next"]').click();
        await page.locator('.tour-layer').waitFor({state:'detached'});
        // Replaying without reset and jumping chapters must preserve the completed shop work.
        let resets=0;
        page.on('request',r=>{if(r.url().endsWith('/api/demo/reset')) resets++;});
        await page.locator('#themeToggle').click();
        await page.locator('#tourStart').click();
        await page.getByRole('button',{name:'Start without reset',exact:true}).click();
        await page.locator('.tour-layer').waitFor();
        assert.equal(resets,0,'Start without reset reset the shop');
        async function chapter(n) {
            await page.locator('.tour-chapters summary').click();
            await page.locator(`button[data-chapter="${n-1}"]`).click();
            await page.waitForFunction(ch=>document.querySelector('.tour-layer')?.dataset.chapter===String(ch),n);
        }
        await chapter(6);
        assert.equal(await page.evaluate(()=>Session.user().username),'luis');
        await page.locator('.tour-layer').waitFor();
        const rangeRequest=await page.evaluate(()=>JSON.parse(localStorage.getItem('cam_normal_day_tour_v1')).index);
        // Remove the action target: the guide must offer a centred escape after five seconds.
        await page.evaluate(()=>document.querySelector('.nav a[href="/static/analytics.html"]').remove());
        await page.locator('[data-tour="skip"]').waitFor({state:'visible',timeout:7000});
        assert.equal(await page.locator('[data-tour="next"]').count(),0);
        await page.locator('[data-tour="skip"]').click();
        await page.waitForURL('**/analytics.html');
        assert.equal(await page.evaluate(()=>JSON.parse(localStorage.getItem('cam_normal_day_tour_v1')).index),rangeRequest+1);
        await page.locator('.tour-layer').waitFor();
        await page.reload();
        await page.locator('.tour-layer').waitFor();
        for(let i=0;i<10;i++) await page.locator('[data-tour="next"]').click();
        await page.waitForFunction(()=>document.querySelector('.tour-layer')?.dataset.step==='12');
        await page.waitForTimeout(300);
        await page.screenshot({path:'/tmp/cam-tour-forecast-dark.png'});
        const overlap=await page.evaluate(()=>{
            const a=document.querySelector('#forecast').getBoundingClientRect(),b=document.querySelector('.tour-callout').getBoundingClientRect();
            return a.left<b.right&&a.right>b.left&&a.top<b.bottom&&a.bottom>b.top;
        });
        assert.equal(overlap,false,'dark forecast callout overlaps target');
        await chapter(7);
        await page.locator('.tour-layer').waitFor();
        assert.equal(await page.evaluate(()=>Session.user().username),'demo');
        // Jump to chapter 4 after the original swap resolves a new, still-ready scenario.
        await chapter(4);
        assert.equal(await page.evaluate(()=>Session.user().username),'luis');
        const fresh=await page.evaluate(()=>JSON.parse(localStorage.getItem('cam_normal_day_tour_v1')).scenario);
        const ready=await (await page.request.get(base+'/api/cam-items/'+fresh.replacement.id)).json();
        assert.equal(ready.cam_item.status_station,'cabinet');
        await page.locator('[data-tour="exit"]').click();
        await page.locator('[data-exit-no]').click();
        assert(await page.locator('.tour-layer').isVisible());
        await page.locator('[data-tour="exit"]').click();
        await page.locator('[data-exit-yes]').click();
        assert.equal(await page.locator('.tour-layer').count(),0);
        assert.equal(errors.length,0,errors.join('\n'));
        console.log('CONTROLS passed: no-reset replay, fresh chapter scenarios, Luis/supervisor jumps, info/dialog reload, missing-target skip, exit confirmation, dark forecast.');
    } catch(e) {
        await page.screenshot({path:'/tmp/cam-tour-failure.png'});
        console.error('PAGE ERRORS',errors,'WARNINGS',warnings);
        throw e;
    } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
