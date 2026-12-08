// A persisted guide over the real kiosk controls. Story actions never simulate moves.
(function (global) {
    'use strict';
    if (global.CamTour) return;
    var KEY = 'cam_normal_day_tour_v1';
    var state = null, layer = null, timer = null, generation = 0, restoring = false;
    var missingSince = 0, warned = false, pulsed = false, currentTarget = null;
    var chapters = ['Start of shift', 'The Entry screen', 'Checking the hot list',
        'Swapping dull tooling', 'Sharpening done', 'Analytics in depth', 'Admin in depth'];
    var nav = function (page) { return '.nav a[href="/static/' + (page === 'entry' ? 'index' : page) + '.html"]'; };
    function info(page, target, title, text, extra) {
        return Object.assign({type:'info', page:page, target:target, title:title, text:text}, extra || {});
    }
    function action(page, target, title, text, event, extra) {
        return Object.assign({type:'action', page:page, target:target, title:title, text:text, event:event}, extra || {});
    }
    var entryInfo = [
        info('entry', '#lookupForm', 'Find a tool', 'Scan the label or type job-set-cam, then Look up. The format hints show other ways to enter the same ID.'),
        info('entry', '#stationTiles', 'Station counts', 'These counts show tools in Active, Sharpen, Cabinet and Refill. Use them to check the shop’s workload.'),
        info('entry', '#attentionList .attention-item:first-child', 'Needs attention', 'Jobs short of ready tooling appear here. Start with these when deciding what to sharpen next.'),
        info('entry', '#activityList .activity-item:nth-child(-n+2)', 'Recent activity', 'Every move records who moved the tooling and where it went. This live feed helps the next shift pick up the work.'),
        info('entry', '.nav', 'Top navigation', 'Entry records moves; Hot List prioritizes work; Search finds tooling; Analytics explains trends. Supervisors also see Admin.'),
        info('entry', '#userArea', 'Who is signed in', 'Luis’s name identifies the operator recorded on each move. Sign out here when another person takes over.')
    ];
    var rankingCopy = 'Score combines Priority Level, the admin’s Top 5 Modifier and automatic boosts from the current tooling state. Emergency conditions rank first.';
    function rankingText() { return rankingCopy; }
    async function loadRankingText() {
        try {
            var rules = await global.API.priorityRules();
            var levels = rules.levels.slice().sort(function (a, b) { return a.points - b.points; });
            var low = levels[0], high = levels[levels.length - 1];
            var small = rules.boosts.filter(function (boost) { return rules.emergency_keys.indexOf(boost.key) < 0; });
            rankingCopy = 'Score = Priority Level (' + low.label + ' ' + low.points + ' to ' + high.label + ' ' + high.points +
                ') + Top 5 Modifier (set by an admin) + automatic boosts. Each emergency condition adds +' + rules.emergency_points +
                '. Smaller boosts: ' + small.map(function (boost) { return boost.label + ' (+' + boost.points + ')'; }).join('; ') + '.';
        } catch (e) { /* Keep the description without numbers when rules are unavailable. */ }
    }
    var hotInfo = [
        info('hot-list', '#summary', 'The hot list at a glance', 'The Hot List shows tools waiting in Sharpen plus every stopped line, even with nothing in Sharpen; stopped lines come first.'),
        info('hot-list', '#hotList thead', 'Read the ranked columns', 'Score and flags such as BLOCKED explain urgency; sets ready shows available replacements. Tools by station shows where the work is waiting.'),
        info('hot-list', '#hotList + details', 'How ranking works', rankingText, {ranking:true})
    ];
    var jobInfo = [
        info('job', '#stationTiles', 'This job’s station totals', 'These totals cover every set of the job. Check whether enough sharpened tooling is available before planning a swap.'),
        info('job', '#toolsTable tbody tr:first-child', 'Read a cam row', 'Each cam row shows a drawing thumbnail, station, sharpenings and material left. Compare copies to choose ready tooling and plan refills.')
    ];
    var moveInfo = [
        info('entry', '#moveCard .tool-header > div:first-child', 'Confirm the tool', 'The title identifies job, set and cam. The cam position chip says upper or lower and identifies enter or exit steel.', {view:'replacement'}),
        info('entry', '#toolProfile', 'Cam drawing', 'The customer drawing is shared by this cam position in every set. Tap it to open the drawing full screen.', {view:'replacement'}),
        info('entry', '#lifeInfo', 'Material left', 'This meter estimates usable steel remaining after sharpening. Low material means the tool is approaching Refill.', {view:'replacement'}),
        info('entry', '#moveCard [aria-label="What to move"]', 'One cam or a whole set', 'This cam records one tool; Whole set applies a move to every cam in the set. Leave This cam selected for this replacement.', {view:'replacement'}),
        info('entry', '#stationGrid', 'Four stations', 'Active is in use on the floor; Sharpen is sharpening and shimming. Cabinet is sharp and ready; Refill replaces end-of-life steels and re-burns the profile.', {view:'replacement'}),
        info('entry', '#moveCard .row-between:has(#undoBtn)', 'Undo and Cancel', 'Undo last move reverses the complete operation, including auto-bumps; the move toast also offers Undo. Cancel closes this lookup without moving tooling.', {view:'replacement'})
    ];
    var analyticsInfo = [
        info('analytics', '#periodPicker', 'Choose a time range', 'Use 7, 30 or 90 days to compare a recent shift pattern with a longer trend. Current inventory and all-time sections keep their own scope.'),
        info('analytics', '#kpis .stat:nth-child(1)', 'Tools tracked', 'This is the total number of cams in the shop. Use it to check the size of the tooling inventory.'),
        info('analytics', '#kpis .stat:nth-child(2)', 'Moves', 'This counts moves in the selected period. Compare ranges to see whether shop throughput is changing.'),
        info('analytics', '#kpis .stat:nth-child(3)', 'Sharpen backlog', 'This shows how many cams await sharpening and their average wait. Use it to plan tool-room staffing.'),
        info('analytics', '#kpis .stat:nth-child(4)', 'Average life used', 'This summarizes material used across current tool lifespans. A rising value suggests more replacement steel will be needed.'),
        info('analytics', '#stationDist', 'Where the tools are', 'Station counts and average time at each station reveal where tools accumulate. Use this to spot a sharpening bottleneck or thin cabinet stock.'),
        info('analytics', '#movesChart', 'Moves per day', 'Daily moves show busy days and quiet days. Plan coverage around repeat peaks.'),
        info('analytics', '#materialChart', 'Material removed per day', 'Daily steel removal shows sharpening consumption. Compare it with throughput when planning steel supply.'),
        info('analytics', '#transitions', 'Station transitions', 'This shows how tooling flows between stations. Unusual routes help you investigate repeated returns or refill demand.'),
        info('analytics', '#operators', 'Operator activity', 'Moves by operator show who recorded the work. Use this to coordinate coverage and follow up on a recorded move.'),
        info('analytics', '#forecast', 'Refill forecast', 'Tools nearest the end of their material life appear here. Schedule replacement steels before they hold up production.'),
        info('analytics', '#lifespans', 'Tool lifespans', 'Current and completed lifespans summarize wear and sharpening life. Use the comparison to improve replacement planning.'),
        info('analytics', '#materialStats', 'Most sharpened tools', 'These all-time leaders identify tooling that repeatedly needs sharpening. Review their wear and maintenance frequency.'),
        info('analytics', '#cycles', 'Most cycled tools', 'These tools have the most moves into Active, across all time. Use this to prioritize spare stock for heavily used tooling.')
    ];
    var adminInfo = [
        info('admin', '#jobFilter', 'Find a job', 'Filter by S-number or title to locate a job quickly.', {tab:'jobs'}),
        info('admin', '#newJobBtn', 'Create a job', 'New job adds an S-number, title and initial Priority Level. Sample job changes are allowed in the demo.', {tab:'jobs'}),
        info('admin', '#jobsTable thead', 'Manage job records', 'The table opens jobs and provides edit and delete controls. Changes here affect sample shop records until Reset demo.', {tab:'jobs'}),
        info('admin', '#bulkForm .grid', 'Choose a job and sets', 'Select the job and number of sets to create. Existing tools are preserved.', {tab:'tools'}),
        info('admin', '#camRows', 'Define the cams', 'Each row defines a cam number, upper or lower cam position, and steel side. Every new set gets this layout.', {tab:'tools'}),
        info('admin', '#bulkForm .row-between', 'Preview and create tools', 'Check the preview before Create tools adds the sets and cams. These controls work on sample data in the demo.', {tab:'tools'}),
        info('admin', '#editJob', 'Edit existing tools', 'Choose a job to edit its cam records below. Tool edits save automatically, so check the selected job first.', {tab:'tools'}),
        info('admin', '#top5Table', 'Read the Top 5', 'The Top 5 is the admin’s list for the day, in the admin’s order. Scores and stopped lines do not change it. The Top 5 Modifier feeds each job’s Hot List score, and the breakdown shows how that score adds up: Priority Level + Top 5 Modifier + automatic boosts.', {tab:'top5'}),
        info('admin', '#setTop5Btn', 'Set the Top 5', 'Swap jobs by typing a job number. Row 1 is #1; the order you set is the Top 5 order. The new job takes the row’s Top 5 Modifier and the old one goes to 0. You can edit each Top 5 Modifier, and one reason covers the save.', {tab:'top5'}),
        info('admin', '#auditLog', 'Priority change history', 'The history records who changed a Priority Level or Top 5 Modifier and why. Use it to trace scheduling decisions.', {tab:'top5'}),
        info('admin', '#escalationPeriod', 'Escalation period', 'Choose 7, 30 or 90 days for escalation analytics. Compare periods when reviewing repeated priority changes.', {tab:'top5'}),
        info('admin', '#escalation', 'Escalation analytics', 'Changes, frequently escalated jobs and transitions show where scheduling is unstable. Use them to review recurring urgency.', {tab:'top5'}),
        info('admin', '#newUserBtn', 'User creation is disabled here', 'In the real shop this adds an operator with a unique PIN. The public demo disables account creation to preserve shared access.', {tab:'users'}),
        info('admin', '#usersTable tbody tr:first-child', 'Users and access', 'The table manages names, roles, PINs and activation. PIN, role and deactivation changes are disabled in the demo to preserve the shared accounts.', {tab:'users'}),
        info('admin', '#autoBump', 'Auto-bump on Active', 'This setting sends a matching Active cam from another set to Sharpen when its replacement goes Active. It is enabled for this story and can be changed in the demo.', {tab:'settings'}),
        info('admin', '#defaultLife', 'Default material life', 'This sets the starting steel allowance for new tools. It is disabled in the demo to keep sample life estimates consistent.', {tab:'settings'}),
        info('admin', '#configForm button[type="submit"]', 'Save settings', 'Save applies the auto-bump setting in the demo. Production also allows saving default material life.', {tab:'settings'}),
        info('admin', '#exports', 'Export shop records', 'CSV exports let you review sample records in a spreadsheet. Full database backup is disabled in the public demo to protect shared account data.', {tab:'settings'}),
        info('admin', '#dbFile', 'Restore database', 'Production can replace shop data from a backup, saving a server copy first. File selection and restore are disabled here to protect the shared demo.', {tab:'settings'})
    ];
    var groups = [
        [info('demo', '.demo-landing h1', 'A normal day', 'Follow Luis, a tool-room operator, through a normal day. You’ll do each step yourself.'),
            action('entry', '.login-card', 'Sign in as Luis', 'Luis signs in with his PIN: 6101. Tap or type 6101, then press Sign in.', 'login', {allow:'.keypad button, #loginBtn', noBack:true})],
        entryInfo,
        [action('entry', nav('hot-list'), 'Check what needs work', 'Luis starts by checking what needs work. Tap Hot List.', 'navigate')].concat(hotInfo,
            [action('hot-list', '#hotList tbody tr:first-child', 'Open the top job', 'Tap the first row to inspect the highest-ranked job.', 'job')], jobInfo),
        [action('job', nav('entry'), 'A worker brings dull tooling', 'A worker needs a sharp replacement for dull tooling from the floor. Go to Entry.', 'navigate'),
            action('entry', '#lookupForm', 'Pull a sharp replacement', function () { return 'Luis pulls the sharp replacement from the cabinet. Type its ID: ' + scenario().replacement.display_id + ', then press Look up or Enter.'; }, 'lookup', {lookup:'replacement'})].concat(moveInfo, [
            action('entry', '#stationGrid [data-station="active"]', 'Check it out to the floor', 'Tap Active to record the sharp replacement going to the floor.', 'move', {view:'replacement', noBack:true}),
            info('entry', '#bumpBanner', 'The dull cam was bumped', 'The dull cam it replaced was bumped to Sharpen automatically. Recent activity records both moves.', {bump:true}),
            info('entry', '#activityList .activity-item:nth-child(-n+2)', 'Both moves are recorded', 'The replacement went to Active and the dull cam went to Sharpen. Both entries are recorded under Luis’s name.')]),
        [info('entry', '#lookupForm', 'End of shift', 'By the end of the day Luis has sharpened a full set. Back to the cabinet it goes.'),
            action('entry', '#lookupForm', 'Look up the sharpened set', function () { return 'Type ' + scenario().sharpening_set.display_id + ' and press Look up or Enter. This cam opens the full set that is waiting in Sharpen.'; }, 'lookup', {lookup:'sharpening_set'}),
            action('entry', '#setScopeBtn', 'Move the whole set', 'Tap Whole set so every cam in this sharpened set moves together.', 'scope', {view:'sharpening_set'}),
            action('entry', '#stationGrid [data-station="cabinet"]', 'Return it to ready stock', 'Tap Cabinet. One material-removed dialog covers the whole set.', 'dialog', {view:'sharpening_set', scope:'set', noBack:true}),
            action('entry', '#sharedValue', 'Record material removed', 'Enter 0.015 in Same value for all, then confirm. Optional per-cam overrides below can record different readings.', 'setMove', {view:'sharpening_set', scope:'set', material:true, allow:'#sharedValue, .dialog-actions [data-action="confirm"]', noBack:true}),
            info('entry', '#stationTiles', 'Luis’s day is recorded', 'The sharpened set is now ready in Cabinet. The station counts have updated.'),
            info('entry', '#activityList .activity-item:nth-child(-n+2)', 'A record for the next shift', 'Recent activity records every cam’s return to Cabinet. The next shift can see what Luis finished.')],
        [action('entry', nav('analytics'), 'Review the day', 'Tap Analytics to see how the shop is doing.', 'navigate')].concat(analyticsInfo),
        [info('analytics', '#userArea', 'Meet the demo supervisor', 'Admin is for supervisors. Luis can’t see it, so the tour signs you in as the demo supervisor.'),
            action('analytics', nav('admin'), 'Open Admin', 'You are now the demo supervisor. Tap Admin to inspect the management controls.', 'navigate', {supervisor:true})]
    ];
    ['jobs','tools','top5','users','settings'].forEach(function (tab) {
        groups[6].push(action('admin', '[data-tab="' + tab + '"]', 'Open ' + ({top5:'Top 5',settings:'Settings & data'}[tab] || tab.charAt(0).toUpperCase()+tab.slice(1)),
            'Tap this tab to see its management controls.', 'tab', {openTab:tab}));
        groups[6] = groups[6].concat(adminInfo.filter(function (s) { return s.tab === tab; }));
    });
    groups[6].push(info('admin', '#demoReset, #tourStart', 'That’s a normal day', 'Explore freely. Reset demo puts the shop back; the ? button replays the tour.', {finish:true}));
    var story = [];
    groups.forEach(function (items, chapter) { items.forEach(function (s, index) { story.push(Object.assign({}, s, {chapter:chapter, ordinal:index, total:items.length})); }); });
    function scenario() { return state.scenario; }
    function read() { try { return JSON.parse(localStorage.getItem(KEY)); } catch (e) { return null; } }
    function save() {
        if (state) {
            var s = steps()[state.index];
            state.chapter = s ? s.chapter + 1 : 1;
            state.step = s ? s.ordinal + 1 : 1;
        }
        try { if (state) localStorage.setItem(KEY, JSON.stringify(state)); else localStorage.removeItem(KEY); } catch (e) { /* session remains usable */ }
    }
    function steps() { return state && state.mode === 'orientation' ? orientation : story; }
    function current() { return state && steps()[state.index]; }
    var orientation = [];
    function orientationForPage() {
        var page = document.body.dataset.page, result;
        if (page === 'entry') {
            result = entryInfo.map(function (s) { return Object.assign({}, s); });
            result[5].text = 'Your name identifies the operator recorded on each move. Sign out here when another person takes over.';
            if (document.querySelector('#moveCard:not(.hidden)')) result = result.concat(moveInfo.map(function (s) { return Object.assign({}, s, {view:null}); }));
        } else if (page === 'hot-list') result = hotInfo;
        else if (page === 'job') result = jobInfo;
        else if (page === 'analytics') result = analyticsInfo;
        else if (page === 'admin') {
            var selected = document.querySelector('.tab[aria-selected="true"]');
            result = adminInfo.filter(function (s) { return s.tab === (selected ? selected.dataset.tab : 'jobs'); }).map(function (s) {
                return Object.assign({}, s, {text:s.text.replace(/Sample job changes are allowed in the demo\./, 'Changes update shop records.')
                    .replace(/Changes here affect sample shop records until Reset demo\./, 'Changes update the shop records.')
                    .replace(/ These controls work on sample data in the demo\./, '')});
            });
            // Production orientation describes the actual controls without demo restrictions.
            var productionCopy = {
                '#newUserBtn':'Add an operator with a unique PIN and choose their role.',
                '#usersTable tbody tr:first-child':'Manage names, roles, PINs and activation. Deactivating a user signs them out immediately.',
                '#autoBump':'When enabled, a replacement moving to Active sends the matching Active cam from another set to Sharpen.',
                '#defaultLife':'Set the starting steel allowance for new tools to improve life estimates.',
                '#configForm button[type="submit"]':'Save applies auto-bump and default material life settings.',
                '#exports':'Export records as CSV for a spreadsheet, or download a full database backup.',
                '#dbFile':'Restore replaces shop data from a backup and saves a server copy first.'
            };
            result.forEach(function (s) { if (productionCopy[s.target]) { s.text = productionCopy[s.target]; s.title = s.title.replace(' is disabled here',''); } });
        } else result = [info(page, 'main', 'Screen orientation', 'Use this page’s controls to find tooling. The top navigation returns you to Entry or opens other shop views.')];
        return result.map(function (s, i) { return Object.assign({}, s, {chapter:0, ordinal:i, total:result.length, tab:null, view:null}); });
    }
    function clearLayer() {
        if (timer) clearInterval(timer); timer = null;
        if (layer) layer.remove(); layer = null;
        document.querySelectorAll('.tour-constrained').forEach(function (el) {
            el.classList.remove('tour-constrained'); el.style.removeProperty('--tour-target-height');
        });
    }
    function end() { generation++; clearLayer(); document.body.classList.remove('tour-running'); state = null; save(); }
    async function resetShop() {
        await API.demoLogin(); await API.resetDemo(); Session.clear();
    }
    async function start() {
        await global.AppConfigReady;
        if (!AppConfig.demo_mode) {
            end(); orientation = orientationForPage(); state = {mode:'orientation', index:0, page:document.body.dataset.page}; save(); go(0); return;
        }
        clearLayer();
        var choice = await UI.openDialog({title:'Start the tour with a fresh demo shop?',
            text:'This resets the sample data for everyone using the demo.', confirmLabel:'Reset and start', cancelLabel:'Start without reset'});
        try {
            if (choice) { UI.toast('Resetting the demo shop…'); await resetShop(); }
            var data = await API.request('/demo/tour-scenario');
            while (!data.available) {
                var reset = await UI.confirmDialog('Reset the demo shop to start the tour', 'The sample tooling needed for the story is no longer available.', {confirmLabel:'Reset and retry'});
                if (!reset) { end(); return; }
                UI.toast('Resetting the demo shop…'); await resetShop(); data = await API.request('/demo/tour-scenario');
            }
            await API.logout();
            state = {mode:'story', index:0, scenario:data, completed:{}, job:null}; save(); go(0);
        } catch (e) { end(); UI.toast(e.message, {type:'error'}); }
    }
    function pageUrl(page) {
        if (page === 'demo') return '/static/demo.html';
        if (page === 'job') return '/static/job-detail.html?id=' + encodeURIComponent(state.job || state.scenario.replacement.job_id);
        return '/static/' + (page === 'entry' ? 'index' : page) + '.html';
    }
    async function identity(supervisor) {
        var user = Session.user();
        if (user && user.username === (supervisor ? 'demo' : 'luis')) return;
        await API.logout();
        if (supervisor) await API.demoLogin(); else await API.login('6101');
        if (global.Auth) Auth.refresh();
        UI.toast(supervisor ? 'Tour: signed in as the demo supervisor' : 'Tour: signed in as Luis', {type:'info', duration:5000});
    }
    async function jump(chapter) {
        if (!state || state.mode !== 'story') return;
        clearLayer();
        try {
            var pending = document.querySelector('dialog #sharedValue');
            if (pending) pending.closest('dialog').querySelector('[data-action="cancel"]').click();
            if (chapter === 3 || chapter === 4) {
                var data = await API.request('/demo/tour-scenario');
                if (!data.available) {
                    var reset = await UI.confirmDialog('Reset the demo shop to start the tour', 'The sample tooling needed for this chapter is no longer available.', {confirmLabel:'Reset and retry'});
                    if (!reset) { render(); return; }
                    await resetShop(); data = await API.request('/demo/tour-scenario');
                    if (!data.available) throw new Error('Tour tooling is unavailable. Please try starting the tour again.');
                }
                state.scenario = data;
            }
            if (chapter > 0) await identity(chapter === 6);
            else await API.logout();
            state.completed = {};
            go(story.findIndex(function (s) { return s.chapter === chapter; }));
        } catch (e) { UI.toast(e.message,{type:'error'}); render(); }
    }
    function back() {
        var n = state.index - 1;
        // Completed actions are never replayed by Back (particularly completed shop moves).
        while (n >= 0 && steps()[n].type === 'action' && state.completed && state.completed[n]) n--;
        if (n >= 0) go(n);
    }
    async function go(index) {
        if (!state) return;
        if (index >= steps().length) { end(); return; }
        clearLayer(); state.index = Math.max(0,index); save();
        var s = current(), gen = ++generation;
        try {
            if (state.mode === 'story' && s.supervisor) await identity(true);
            if (gen !== generation) return;
            if (document.body.dataset.page !== s.page) { location.href = pageUrl(s.page); return; }
            restoring = true;
            if (state.mode === 'story' && s.tab && location.hash !== '#' + s.tab) {
                document.querySelector('[data-tab="'+s.tab+'"]').click();
            }
            if (state.mode === 'story' && s.view && global.EntryTourView) {
                var item = scenario()[s.view];
                var id = item.id || item.cam_ids[0];
                if (EntryTourView.current() !== id) await global.EntryLookup(item.display_id);
                if (s.scope) EntryTourView.scope(s.scope);
                if (s.material && !document.querySelector('dialog[open]')) document.querySelector('#stationGrid [data-station="cabinet"]').click();
            }
            if (state.mode === 'story' && (s.lookup || s.title === 'End of shift') && global.EntryTourView) EntryTourView.reset();
            if (s.ranking) { await loadRankingText(); var details = document.querySelector('#hotList + details'); if (details) details.open = true; }
            if (s.bump && document.querySelector('#bumpBanner.hidden') && state.bumpText) {
                var banner = document.querySelector('#bumpBanner'); banner.textContent = state.bumpText; banner.classList.remove('hidden');
            }
        } catch (e) { console.warn('Tour view could not be restored:', e); }
        finally { restoring = false; }
        if (gen === generation) render();
    }
    function next() {
        if (!state) return;
        var n = state.index + 1;
        while (n < steps().length && steps()[n].type === 'action' && state.completed && state.completed[n]) n++;
        go(n);
    }
    function done() {
        if (!state) return;
        state.completed[state.index] = true; save(); next();
    }
    function hint(message) {
        if (layer) { var el = layer.querySelector('.tour-hint'); el.textContent = message; }
    }
    function targetElements() {
        var s = current();
        var selector = s && s.material && document.querySelector('#sharedValue') && Number(document.querySelector('#sharedValue').value) === .015 ? 'dialog .dialog-actions [data-action="confirm"]' : s && s.target;
        return s ? Array.from(document.querySelectorAll(selector)).filter(function (el) { return el.getClientRects().length && !el.closest('.hidden') && (s.type !== 'action' || !el.disabled); }) : [];
    }
    function render() {
        if (!state || !current()) return;
        clearLayer(); document.body.classList.add('tour-running'); missingSince = Date.now(); warned = false; pulsed = false; currentTarget = null;
        var s = current();
        layer = document.createElement('div'); layer.className = 'tour-layer';
        layer.dataset.chapter = s.chapter + 1; layer.dataset.step = s.ordinal + 1; layer.dataset.type = s.type;
        layer.dataset.target = s.target;
        layer.innerHTML = '<div class="tour-shade"></div><div class="tour-shade"></div><div class="tour-shade"></div><div class="tour-shade"></div><div class="tour-spot"></div>' +
            '<svg class="tour-arrow" aria-hidden="true"><defs><marker id="tourArrowHead" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M1 1 L8 5 L1 9" /></marker></defs><path class="tour-arrow-line" marker-end="url(#tourArrowHead)" /></svg>' +
            '<section class="tour-callout" role="dialog" aria-label="Guided tour" tabindex="-1"><small class="tour-counter">' +
            UI.esc(state.mode === 'orientation' ? 'Screen orientation · step '+(s.ordinal+1)+' of '+s.total : chapters[s.chapter]+' · Chapter '+(s.chapter+1)+' of 7 · step '+(s.ordinal+1)+' of '+s.total) + '</small>' +
            '<h2>'+UI.esc(s.title)+'</h2><p>'+UI.esc(typeof s.text === 'function' ? s.text() : s.text)+'</p><p class="tour-hint" role="status"></p>' +
            '<div class="tour-controls">' + (state.index > 0 && (s.type === 'info' || !s.noBack) ? '<button type="button" class="btn" data-tour="back">Back</button>' : '') +
            (s.type === 'info' ? '<button type="button" class="btn btn-primary" data-tour="next">'+(s.finish || state.index === steps().length-1 ? 'Finish' : 'Next')+'</button>' : '') +
            '<button type="button" class="btn btn-ghost" data-tour="exit">Exit tour</button></div>' +
            (state.mode === 'story' ? '<details class="tour-chapters"><summary>Chapters</summary><div>'+chapters.map(function (name,i) { return '<button type="button" class="btn" data-chapter="'+i+'">'+(i+1)+'. '+UI.esc(name)+'</button>'; }).join('')+'</div></details>' : '') +
            '<button type="button" class="tour-skip btn btn-ghost" data-tour="skip" hidden>Skip this step</button></section>';
        // Native material dialogs are in the top layer; put the guide in that dialog too.
        (document.querySelector('dialog.dialog[open]') || document.body).appendChild(layer);
        layer.querySelectorAll('[data-tour]').forEach(function (button) {
            button.onclick = async function () {
                if (button.dataset.tour === 'next' || button.dataset.tour === 'skip') next();
                else if (button.dataset.tour === 'back') back();
                else if (button.dataset.tour === 'exit') {
                    // Use an in-callout confirmation, including while a native modal is open.
                    var box = layer.querySelector('.tour-callout');
                    if (box.querySelector('.tour-exit-confirm')) return;
                    var confirm = document.createElement('div'); confirm.className = 'tour-exit-confirm';
                    confirm.innerHTML = '<p>Exit the guided tour?</p><button type="button" class="btn btn-primary" data-exit-yes>Exit tour</button> <button type="button" class="btn" data-exit-no>Keep going</button>';
                    box.appendChild(confirm); confirm.querySelector('[data-exit-yes]').onclick = end;
                    confirm.querySelector('[data-exit-no]').onclick = function () { confirm.remove(); };
                    position();
                }
            };
        });
        layer.querySelectorAll('[data-chapter]').forEach(function (button) { button.onclick = function () { jump(Number(button.dataset.chapter)); }; });
        position(); timer = setInterval(position,250);
        if (s.event === 'lookup') document.querySelector('#entryInput').focus({preventScroll:true});
        else if (s.material && document.querySelector('#sharedValue')) document.querySelector('#sharedValue').focus({preventScroll:true});
        else layer.querySelector('.tour-callout').focus({preventScroll:true});
    }
    function position() {
        if (!layer || !state) return;
        var targets = targetElements(), w = innerWidth, h = innerHeight;
        if (current().material && targets.length) layer.dataset.target = targets[0].id === 'sharedValue' ? '#sharedValue' : 'dialog .dialog-actions [data-action="confirm"]';
        var box = layer.querySelector('.tour-callout'), spot = layer.querySelector('.tour-spot'), shades = layer.querySelectorAll('.tour-shade');
        var svg = layer.querySelector('.tour-arrow'), r = null;
        function rect(el,x,y,width,height) { Object.assign(el.style,{left:x+'px',top:y+'px',width:Math.max(0,width)+'px',height:Math.max(0,height)+'px'}); }
        if (targets.length) {
            missingSince = Date.now();
            if (warned) { warned = false; hint(''); layer.querySelector('[data-tour="skip"]').hidden = true; }
            var first = targets[0], fr = first.getBoundingClientRect();
            var availableHeight = Math.max(120,h-box.offsetHeight-48);
            if (fr.height > availableHeight && fr.width > w-box.offsetWidth-48) {
                first.style.setProperty('--tour-target-height',availableHeight+'px');
                first.classList.add('tour-constrained');
            }
            if (currentTarget !== first || fr.bottom < 40 || fr.top > h-80) {
                first.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'}); currentTarget = first;
            }
            var rects = targets.map(function (el) { return el.getBoundingClientRect(); });
            r = {left:Math.max(0,Math.min.apply(null,rects.map(function (a) { return a.left; })) - 4),
                right:Math.min(w,Math.max.apply(null,rects.map(function (a) { return a.right; })) + 4),
                top:Math.max(0,Math.min.apply(null,rects.map(function (a) { return a.top; })) - 4),
                bottom:Math.min(h,Math.max.apply(null,rects.map(function (a) { return a.bottom; })) + 4)};
            if (!pulsed) { spot.classList.add('tour-pulse'); pulsed = true; }
        }
        if (!r) {
            rect(shades[0],0,0,w,h); for (var i=1;i<4;i++) rect(shades[i],0,0,0,0);
            spot.hidden = true; svg.style.display = 'none';
            Object.assign(box.style,{left:Math.max(8,(w-box.offsetWidth)/2)+'px',top:Math.max(8,(h-box.offsetHeight)/2)+'px'});
            if (Date.now()-missingSince >= 5000 && !warned) {
                console.warn('Tour target missing after 5 seconds:',current().target); warned = true;
                hint('This part of the screen is unavailable. You can skip this step.');
                layer.querySelector('[data-tour="skip"]').hidden = false;
            }
            return;
        }
        spot.hidden = false; svg.style.display = 'block';
        rect(shades[0],0,0,w,r.top); rect(shades[1],0,r.bottom,w,h-r.bottom);
        rect(shades[2],0,r.top,r.left,r.bottom-r.top); rect(shades[3],r.right,r.top,w-r.right,r.bottom-r.top);
        rect(spot,r.left,r.top,r.right-r.left,r.bottom-r.top);
        var bw = box.offsetWidth, bh = box.offsetHeight, gap = 18;
        // Rank the four free regions by area; prefer one that fits the complete callout.
        var regions = [
            {x:8,y:8,width:w-16,height:r.top-gap-8},
            {x:8,y:r.bottom+gap,width:w-16,height:h-r.bottom-gap-8},
            {x:8,y:8,width:r.left-gap-8,height:h-16},
            {x:r.right+gap,y:8,width:w-r.right-gap-8,height:h-16}
        ].filter(function (a) { return a.width >= bw && a.height >= bh; }).sort(function (a,b) { return b.width*b.height-a.width*a.height; });
        var bx, by;
        if (regions.length) {
            var region = regions[0]; bx = region.x+region.width-bw; by = region.y+Math.min((region.height-bh)/2,Math.max(0,r.top-region.y));
        } else {
            // Large charts/tables can fill the viewport: dock and constrain their highlighted
            // portion above the callout so the explanatory card never hides the target.
            bx = Math.max(8,w-bw-8); by = Math.max(8,h-bh-8);
            if (r.left < bx+bw && r.right > bx && r.top < by+bh && r.bottom > by) {
                if (r.top > 24 && !document.querySelector('dialog[open]')) {
                    global.scrollBy(0,r.top-16); return;
                }
                var available = Math.max(24,by-gap);
                r.bottom = Math.min(r.bottom,available); r.top = Math.min(r.top,r.bottom-24);
                rect(spot,r.left,r.top,r.right-r.left,r.bottom-r.top);
                rect(shades[0],0,0,w,r.top); rect(shades[1],0,r.bottom,w,h-r.bottom);
                rect(shades[2],0,r.top,r.left,r.bottom-r.top); rect(shades[3],r.right,r.top,w-r.right,r.bottom-r.top);
            }
        }
        Object.assign(box.style,{left:bx+'px',top:by+'px'});
        var tx = Math.max(r.left+8,Math.min(r.right-8,bx+bw/2));
        var ty = Math.max(r.top+8,Math.min(r.bottom-8,by+bh/2));
        var sx = Math.max(bx,Math.min(bx+bw,tx)), sy = Math.max(by,Math.min(by+bh,ty));
        layer.querySelector('.tour-arrow-line').setAttribute('d','M '+sx+' '+sy+' L '+tx+' '+ty);
        svg.setAttribute('viewBox','0 0 '+w+' '+h);
    }
    function allowed(target) {
        if (!layer || !current()) return true;
        if (layer.contains(target)) return true;
        var s = current();
        // Info targets are for inspection. Only the guide controls accept interaction.
        if (s.type !== 'action') return false;
        return targetElements().some(function (el) { return (el === target || el.contains(target)) && (!s.allow || target.closest(s.allow)); });
    }
    function guard(e) {
        if (restoring || !state || !layer) return;
        if (!allowed(e.target)) { e.preventDefault(); e.stopImmediatePropagation(); return; }
        if (e.type !== 'click' || layer.contains(e.target)) return;
        var s = current();
        if (s.type !== 'action') return;
        if (s.event === 'navigate' || s.event === 'job') {
            if (s.event === 'job') {
                var row = e.target.closest('tr[data-job]');
                if (row) state.job = row.dataset.job;
            }
            // Save before ordinary navigation; let the application's own click handler run.
            state.completed[state.index] = true; state.index++; save();
        } else if (s.event === 'tab') {
            setTimeout(function () { if (current() === s && document.querySelector('[data-tab="'+s.openTab+'"]').getAttribute('aria-selected') === 'true') done(); },0);
        } else if (s.event === 'dialog') {
            var captured = s, attempts = 0;
            var check = setInterval(function () {
                if (current() !== captured || ++attempts > 50) { clearInterval(check); return; }
                if (document.querySelector('dialog #sharedValue')) { clearInterval(check); done(); }
            },100);
        }
    }
    ['pointerdown','mousedown','click','dblclick','touchstart'].forEach(function (name) { document.addEventListener(name,guard,true); });
    document.addEventListener('submit',function (e) {
        if (restoring || !state || !current() || !layer) return;
        var s = current();
        if (s.event === 'lookup' && e.target.id === 'lookupForm') {
            var expected = scenario()[s.lookup].display_id;
            if (document.querySelector('#entryInput').value.trim() !== expected) {
                e.preventDefault(); e.stopImmediatePropagation(); hint('Type the requested ID exactly: '+expected); document.querySelector('#entryInput').focus();
            }
        } else if (s.material && e.target.closest('dialog')) {
            if (Number(document.querySelector('#sharedValue').value) !== .015) {
                e.preventDefault(); e.stopImmediatePropagation(); hint('Enter 0.015 in Same value for all, then confirm.');
            }
        } else if (s.event !== 'login') { e.preventDefault(); e.stopImmediatePropagation(); }
    },true);
    document.addEventListener('keydown',function (e) {
        if (!state || !layer) return;
        if (e.key === 'Escape') {
            e.preventDefault(); e.stopImmediatePropagation(); layer.querySelector('[data-tour="exit"]').click(); return;
        }
        if (current().material && e.target.id === 'sharedValue' && e.key !== 'Tab') return;
        if (current().event === 'login' && /^[0-9]$|^Backspace$|^Enter$|^Delete$/.test(e.key)) return;
        if (e.key === 'Tab') {
            var focusable = Array.from(document.querySelectorAll('button, a[href], input, select, summary, [tabindex="0"]')).filter(function (el) {
                return !el.disabled && el.getClientRects().length && allowed(el);
            });
            if (focusable.length) { e.preventDefault(); e.stopImmediatePropagation(); var n = focusable.indexOf(document.activeElement); focusable[(n+(e.shiftKey ? -1 : 1)+focusable.length)%focusable.length].focus(); }
        } else if (!allowed(e.target)) { e.preventDefault(); e.stopImmediatePropagation(); }
    },true);
    global.addEventListener('userLoggedIn',function (e) { if (current() && current().event === 'login' && e.detail.username === 'luis') done(); });
    global.addEventListener('loginFailed',function () { if (current() && current().event === 'login') hint('Luis’s PIN is 6101. Please try again.'); });
    global.addEventListener('toolLookedUp',function (e) {
        var s = current();
        if (!restoring && s && s.event === 'lookup') {
            var item = scenario()[s.lookup], cam = e.detail.cam_item;
            if (cam.job_id === item.job_id && cam.set_no === item.set_no && cam.cam_no === item.cam_no) done();
        }
    });
    global.addEventListener('toolScopeChanged',function (e) { if (!restoring && current() && current().event === 'scope' && e.detail.scope === 'set') done(); });
    global.addEventListener('camMoved',function (e) {
        var s = current(), result = e.detail;
        if (!s || state.mode !== 'story') return;
        if (s.event === 'move' && result.cam_item_id === scenario().replacement.id && result.to_station === 'active' && result.auto_bumped) {
            state.bumpText = document.querySelector('#bumpBanner').textContent.replace(/Dismiss$/, ''); done();
        } else if (s.event === 'setMove' && result.job_id === scenario().sharpening_set.job_id && result.set_no === scenario().sharpening_set.set_no && result.to_station === 'cabinet') done();
    });
    global.addEventListener('resize',position); global.addEventListener('scroll',position,true);
    global.CamTour = {start:start, active:function () { return !!state; }};
    // Resume even before authentication: chapter 1 deliberately targets the real PIN screen.
    global.AppConfigReady.then(function () {
        var saved = read();
        if (!saved || !Number.isInteger(saved.index) || saved.index < 0) return;
        if (!AppConfig.demo_mode && saved.mode !== 'orientation') { end(); return; }
        if (saved.mode === 'orientation') {
            if (saved.page !== document.body.dataset.page) { end(); return; }
            orientation = orientationForPage();
        } else if (saved.mode !== 'story' || !saved.scenario || !saved.scenario.available) { end(); return; }
        state = saved;
        if (state.index >= steps().length) { end(); return; }
        var s = current();
        if (s.event === 'login' || s.page === 'demo') go(state.index);
        else if (global.Auth) Auth.onReady(function () { if (state && !layer) go(state.index); });
        else go(state.index);
    });
})(window);
