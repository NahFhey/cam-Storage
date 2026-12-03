// Page navigation is ordinary navigation; only tour progress and tool ID persist.
(function (global) {
    'use strict';
    if (global.CamTour) return;
    var key = 'cam_tour_step', layer, step = null, generation = 0, watcher = null;
    var pages = ['hot-list', 'job', 'entry', 'entry', 'entry', 'analytics', 'analytics'];
    var steps = [
        ['#hotList', 'What needs attention', 'Jobs rise when tools need sharpening, a cam position is blocked, or every cam is in Sharpen. The priority setting also contributes. Open the top job with Next.'],
        ['#toolsTable', 'One job, several sets', 'Each set has individual cams. The station totals and cam rows show where every tool is now.'],
        ['#lookupForm', 'Find a tool', 'Scan the label or type a job, set and cam number. In the demo we have looked up a real sample tool for you.'],
        ['#moveCard', 'Move a cam', 'The placeholder profile identifies orientation. Material left shows the usable steel remaining. Tap the orange Sharpen station to record a move.'],
        ['.toast-action', 'Undo a move', 'Tap Undo within 15 seconds. It reverses the complete operation, including set members and any auto-bumped tools. Later, open a cam and use Undo last move.'],
        ['#stationDist', 'Where the tools are', 'See the shop distribution, sharpening activity, material removed and tools approaching refill.'],
        ['#demoReset', 'Ready to explore', 'Explore freely; Reset demo puts everything back.']
    ];
    function read(name) { try { return localStorage.getItem(name); } catch (e) { return null; } }
    function write(name, value) { try { if (value === null) localStorage.removeItem(name); else localStorage.setItem(name, value); } catch (e) { /* navigation still works without persistence */ } }
    function end() { step = null; generation++; write(key,null); if (watcher) { clearInterval(watcher); watcher = null; } if (layer) layer.remove(); layer = null; }
    async function go(n) {
        if (n < 0 || n >= steps.length) { end(); return; }
        step = n; write(key,String(n));
        var page = document.body.dataset.page;
        if (pages[n] !== page) {
            if (pages[n] === 'job') {
                var id = read('cam_tour_job');
                if (!id) { try { var hot = await API.hotList(); id = hot.length ? hot[0].job_id : ''; write('cam_tour_job',String(id)); } catch (e) { id = ''; } }
                location.href = '/static/job-detail.html?id=' + encodeURIComponent(id || '');
            } else location.href = '/static/' + (pages[n] === 'entry' ? 'index' : pages[n]) + '.html';
            return;
        }
        var gen = ++generation;
        if (n === 2 && global.AppConfig.demo_mode && global.EntryLookup) {
            try {
                var tool = read('cam_tour_tool');
                if (!tool) {
                    var data = await API.request('/cam-items?station=cabinet&limit=1');
                    if (data.items.length) {
                        var cam = data.items[0], info = await API.camItem(cam.id);
                        tool = info.job.s_number + '-' + cam.set_no + '-' + cam.cam_no;
                        write('cam_tour_tool',tool);
                    }
                }
                if (tool) await global.EntryLookup(tool);
            } catch (e) { /* a centred callout still explains lookup */ }
        }
        if (gen !== generation) return;
        if (layer) layer.remove();
        layer = document.createElement('div'); layer.className = 'tour-layer';
        layer.innerHTML = '<div class="tour-shade"></div><div class="tour-shade"></div><div class="tour-shade"></div><div class="tour-shade"></div><div class="tour-spot"></div>' +
            '<section class="tour-callout" role="dialog" aria-label="Guided tour" tabindex="-1"><small class="tour-counter">Step ' + (n+1) + ' of ' + steps.length + '</small><h2>' + UI.esc(steps[n][1]) + '</h2><p>' + UI.esc(n === 2 && !global.AppConfig.demo_mode ? 'Scan or type a tool ID, then choose Look up. The tour leaves your tools unchanged.' : n === 6 && !global.AppConfig.demo_mode ? 'Explore freely. Use ? in the header to replay the tour.' : steps[n][2]) + '</p><div class="row"><button type="button" class="btn btn-lg" data-tour="back"' + (n === 0 ? ' disabled' : '') + '>Back</button><button type="button" class="btn btn-lg btn-ghost" data-tour="skip">Skip</button><button type="button" class="btn btn-primary btn-lg" data-tour="next">' + (n === 6 ? 'Finish' : 'Next') + '</button></div></section>';
        document.body.appendChild(layer);
        layer.querySelector('[data-tour="back"]').onclick = function () { go(step-1); };
        layer.querySelector('[data-tour="next"]').onclick = function () { go(step+1); };
        layer.querySelector('[data-tour="skip"]').onclick = end;
        layer.querySelector('.tour-callout').focus({preventScroll:true});
        var tries = 0;
        function place() {
            if (gen !== generation || !layer) return;
            var target = document.querySelector(steps[n][0]);
            if ((!target || !target.getClientRects().length) && tries++ < 30) { setTimeout(place,100); return; }
            if (target && target.getClientRects().length) target.scrollIntoView({block:'nearest'});
            position();
            // Targets often render a loading placeholder first and content loads in above them;
            // neither a size observer nor scroll/resize events see a pure position shift, so re-measure.
            if (watcher) clearInterval(watcher);
            watcher = setInterval(position, 250);
        }
        place();
    }
    function position() {
        if (!layer || step === null) return;
        var target = document.querySelector(steps[step][0]);
        var r = target && target.getClientRects().length ? target.getBoundingClientRect() : null;
        var w = innerWidth, h = innerHeight, shades = layer.querySelectorAll('.tour-shade'), spot = layer.querySelector('.tour-spot'), box = layer.querySelector('.tour-callout');
        function rect(el, x, y, width, height) { Object.assign(el.style, {left:x+'px',top:y+'px',width:Math.max(0,width)+'px',height:Math.max(0,height)+'px'}); }
        if (r) {
            var x = Math.max(0,r.left-4), y = Math.max(0,r.top-4), right = Math.min(w,r.right+4), bottom = Math.min(h,r.bottom+4);
            rect(shades[0],0,0,w,y); rect(shades[1],0,bottom,w,h-bottom);
            rect(shades[2],0,y,x,bottom-y); rect(shades[3],right,y,w-right,bottom-y);
            rect(spot,x,y,right-x,bottom-y); spot.hidden = false;
            // Prefer the free right-hand side, then below/above the target.
            var bw = box.offsetWidth, bh = box.offsetHeight;
            var bx = right+bw+24 < w ? right+16 : Math.max(16,Math.min(x,w-bw-16));
            var by = right+bw+24 < w ? Math.min(y,h-bh-16) : bottom+bh+24 < h ? bottom+16 : Math.max(16,y-bh-16);
            // A target filling most of the screen leaves no free side: dock the callout bottom-right over it.
            if (bx < right && bx+bw > x && by < bottom && by+bh > y) { bx = w-bw-16; by = h-bh-16; }
            Object.assign(box.style,{left:bx+'px',top:by+'px'});
        } else {
            rect(shades[0],0,0,w,h); for (var i=1;i<4;i++) rect(shades[i],0,0,0,0);
            spot.hidden = true; Object.assign(box.style,{left:Math.max(16,(w-box.offsetWidth)/2)+'px',top:Math.max(16,(h-box.offsetHeight)/2)+'px'});
        }
    }
    global.addEventListener('resize',position);
    global.addEventListener('scroll',position,true);
    document.addEventListener('keydown',function (e) {
        if (step === null || document.querySelector('dialog[open]')) return;
        if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); end(); }
        else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { e.preventDefault(); e.stopImmediatePropagation(); go(step+(e.key === 'ArrowRight' ? 1 : -1)); }
    },true);
    global.addEventListener('camMoved',function (e) { if (step === 3 && e.detail.to_station === 'sharpen') go(4); });
    global.CamTour = {start:function () { write('cam_tour_job',null); write('cam_tour_tool',null); go(0); }, active:function () { return step !== null; }};
    // The landing page's ? also signs into the demo before starting.
    if (document.body.dataset.page === 'demo') {
        global.CamTour.start = async function () { try { await API.demoLogin(); write(key,'0'); location.href='/static/hot-list.html'; } catch(e) { UI.toast(e.message,{type:'error'}); } };
    } else if (global.Auth) global.Auth.onReady(function () {
        var saved = read(key);
        if (saved !== null && /^\d$/.test(saved) && Number(saved) < steps.length) go(Number(saved));
    });
})(window);
