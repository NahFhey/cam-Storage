    (function () {
        'use strict';
        var U = UI;

        var state = { cam: null, job: null, scope: 'cam', setCams: [], moving: false };
        var lastBumpBatch = null;

        var form = document.getElementById('lookupForm');
        var entryInput = document.getElementById('entryInput');
        var lookupBtn = document.getElementById('lookupBtn');
        var pickerCard = document.getElementById('pickerCard');
        var moveCard = document.getElementById('moveCard');
        var undoBtn = document.getElementById('undoBtn');
        var idlePanel = document.getElementById('idlePanel');

        undoBtn.innerHTML = U.icon('undo') + 'Undo last move';
        document.querySelectorAll('[data-action="reset"]').forEach(function (btn) {
            if (!btn.textContent.trim()) btn.innerHTML = U.icon('x');
            btn.addEventListener('click', resetUI);
        });

        document.getElementById('stationGrid').innerHTML = U.STATIONS.map(function (s) {
            var meta = U.STATION_META[s];
            return '<button type="button" class="station-btn" data-station="' + s + '">' +
                '<span class="station-top">' + U.icon(meta.icon) + '<span class="current-tag hidden">Current</span></span>' +
                '<span><span class="station-name">' + meta.label + '</span><br><span class="station-hint">' + meta.hint + '</span></span>' +
                '</button>';
        }).join('');

        // ========== Lookup ==========

        form.addEventListener('submit', function (e) {
            e.preventDefault();
            lookup(entryInput.value.trim());
        });

        async function lookup(entry) {
            if (!entry) {
                U.toast('Scan or type a tool first', { type: 'warning' });
                entryInput.focus();
                return;
            }
            if (state.moving) return;
            cancelOpenTool();
            document.getElementById('bumpBanner').classList.add('hidden');
            U.setLoading(lookupBtn, true);
            try {
                var result = await API.resolveEntry(entry);
                if (result.status === 'exact') {
                    await showMove(result.cam_item, result.job);
                    window.dispatchEvent(new CustomEvent('toolLookedUp', {detail:result}));
                } else if (result.status === 'multiple') {
                    showPicker(result.candidates, result.job);
                } else if (result.status === 'job_not_found') {
                    U.toast('No job S' + result.s_number, { type: 'error', detail: 'Check the number or ask an admin to create the job.' });
                    entryInput.select();
                } else {
                    U.toast(result.message || 'Tool not found', { type: 'error' });
                    entryInput.select();
                }
            } catch (err) {
                U.toast(err.message, { type: 'error' });
            } finally {
                U.setLoading(lookupBtn, false);
            }
        }

        // ========== Picker ==========

        var pickerCams = {};

        function showPicker(cams, job) {
            state.job = job;
            pickerCams = {};
            var sets = {};
            cams.forEach(function (cam) {
                pickerCams[cam.id] = cam;
                (sets[cam.set_no] = sets[cam.set_no] || []).push(cam);
            });

            document.getElementById('pickerTitle').innerHTML = U.toolId(job.s_number) +
                (job.title ? ' <span class="muted" style="font-weight:500">' + U.esc(job.title) + '</span>' : '');

            document.getElementById('pickerList').innerHTML = Object.keys(sets).map(Number).sort(function (a, b) { return a - b; }).map(function (setNo) {
                var setCams = sets[setNo].sort(function (a, b) { return a.cam_no - b.cam_no; });
                var counts = {};
                setCams.forEach(function (c) { counts[c.status_station] = (counts[c.status_station] || 0) + 1; });
                return '<div class="set-row">' +
                    '<button type="button" class="set-btn" data-set-cam="' + setCams[0].id + '">' +
                    '<strong>Set ' + U.esc(setNo) + '</strong><small>' + U.icon('layers') + 'Whole set · ' + setCams.length + ' cams</small>' +
                    U.stackbar(counts) + '</button>' +
                    '<div class="cam-grid">' + setCams.map(function (cam) {
                        return '<button type="button" class="cam-btn" data-cam="' + cam.id + '">' +
                            '<strong>Cam ' + U.esc(cam.cam_no) + '</strong>' + '<small>' + camDescription(cam) + '</small>' + U.stationBadge(cam.status_station) + '</button>';
                    }).join('') + '</div></div>';
            }).join('');

            document.querySelectorAll('#pickerList [data-cam]').forEach(function (btn) {
                btn.addEventListener('click', function () { showMove(pickerCams[btn.dataset.cam], state.job, 'cam'); });
            });
            document.querySelectorAll('#pickerList [data-set-cam]').forEach(function (btn) {
                btn.addEventListener('click', function () { showMove(pickerCams[btn.dataset.setCam], state.job, 'set'); });
            });

            moveCard.classList.add('hidden');
            idlePanel.classList.add('hidden');
            pickerCard.classList.remove('hidden');
        }

        // ========== Move screen ==========

        async function showMove(cam, job, scope) {
            document.body.classList.add('has-tool');
            state.cam = cam;
            state.job = job;
            pickerCard.classList.add('hidden');
            idlePanel.classList.add('hidden');
            moveCard.classList.remove('hidden');
            moveCard.dataset.station = cam.status_station;

            document.getElementById('toolTitle').innerHTML = U.toolId(job.s_number, cam.set_no, cam.cam_no);
            var meta = [];
            if (job.title) meta.push('<span>' + U.esc(job.title) + '</span>');
            meta.push('<span class="chip" title="Cam position is upper or lower; enter/exit steel identifies the cutting side.">' + camDescription(cam) + '</span>');
            meta.push('<span>Updated ' + U.timeAgo(cam.status_updated_at) + '</span>');
            document.getElementById('toolMeta').innerHTML = meta.join('');
            document.getElementById('toolStation').innerHTML = U.stationBadge(cam.status_station, true);
            document.getElementById('lifeInfo').innerHTML = '';
            document.getElementById('historyBlock').classList.add('hidden');

            // Set members are needed for the scope toggle and set moves
            state.setCams = [];
            try {
                var data = await API.job(job.id);
                if (state.cam !== cam) return;
                state.setCams = data.cam_items.filter(function (c) { return c.set_no === cam.set_no; });
            } catch (e) { /* set scope unavailable */ }
            if (state.cam !== cam) return;
            document.getElementById('setScopeBtn').textContent = 'Whole set (' + (state.setCams.length || '?') + ' cams)';
            setScope(scope || 'cam');
            moveCard.focus({ preventScroll: true });
            moveCard.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

            loadLife(cam);
            loadHistory(cam);
        }

        function setScope(scope) {
            state.scope = scope === 'set' && state.setCams.length > 0 ? 'set' : 'cam';
            document.querySelectorAll('[data-scope]').forEach(function (b) {
                b.setAttribute('aria-pressed', String(b.dataset.scope === state.scope));
            });
            document.getElementById('setScopeBtn').disabled = state.setCams.length === 0;

            var counts = {};
            state.setCams.forEach(function (c) { counts[c.status_station] = (counts[c.status_station] || 0) + 1; });
            document.querySelectorAll('.station-btn').forEach(function (btn) {
                var s = btn.dataset.station;
                var isCurrent = state.scope === 'cam'
                    ? s === state.cam.status_station
                    : counts[s] === state.setCams.length;
                btn.classList.toggle('is-current', isCurrent);
                btn.disabled = isCurrent;
                btn.querySelector('.current-tag').classList.toggle('hidden', !isCurrent);
            });
            var whole = state.scope === 'set';
            document.getElementById('toolTitle').innerHTML = whole
                ? U.toolId(state.job.s_number) + ' · Set ' + state.cam.set_no + ' · all ' + state.setCams.length + ' cams'
                : U.toolId(state.job.s_number, state.cam.set_no, state.cam.cam_no);
            document.getElementById('toolStation').innerHTML = whole ? '<span class="chip">Whole set</span>' : U.stationBadge(state.cam.status_station, true);
            document.getElementById('scopeHint').textContent = whole ? 'Every cam in this set' : '';
            document.getElementById('setLocations').textContent = whole ? U.STATIONS.filter(function (s) { return counts[s]; }).map(function (s) {
                return 'Cam ' + state.setCams.filter(function (c) { return c.status_station === s; }).map(function (c) { return c.cam_no; }).join(', ') + ' in ' + U.stationLabel(s);
            }).join(' · ') : '';
            undoBtn.classList.toggle('hidden', whole);
            var profile = document.getElementById('toolProfile');
            profile.classList.toggle('hidden', whole);
            profile.innerHTML = CamProfile.svg(state.cam, {width:160,height:120});
            var row = document.getElementById('setProfiles');
            if (!row) { row = document.createElement('div'); row.id = 'setProfiles'; row.className = 'set-profiles'; document.getElementById('toolTitle').parentNode.appendChild(row); }
            row.classList.toggle('hidden', !whole);
            row.innerHTML = whole ? state.setCams.map(function (c) { return '<span>' + CamProfile.svg(c, {width:64,height:64}) + '<small>Cam ' + c.cam_no + '</small></span>'; }).join('') : '';
            document.getElementById('lifeInfo').classList.toggle('hidden', whole);
            document.getElementById('historyBlock').classList.toggle('hidden', whole);
            document.querySelectorAll('.station-btn').forEach(function (btn) {
                var n = state.setCams.length - (counts[btn.dataset.station] || 0);
                btn.title = whole ? 'Move ' + n + ' of ' + state.setCams.length + ' cams to ' + U.stationLabel(btn.dataset.station) : 'Move this cam to ' + U.stationLabel(btn.dataset.station);
            });
            window.dispatchEvent(new CustomEvent('toolScopeChanged', {detail:{scope:state.scope}}));
        }

        document.querySelectorAll('[data-scope]').forEach(function (b) {
            b.addEventListener('click', function () { setScope(b.dataset.scope); });
        });

        document.getElementById('toolProfile').addEventListener('click', function () {
            if (!state.cam) return;
            U.openDialog({title:'Placeholder profile', body:'<div class="profile-large">' + CamProfile.svg(state.cam, {width:480,height:360}) + '</div>', cancelLabel:false, confirmLabel:'Close',
                onOpen:function (dialog) { dialog.classList.add('profile-dialog'); }});
        });

        function camDescription(cam) {
            return U.esc(U.capitalize(cam.die_position || 'Unspecified')) + ' cam · ' + U.esc(U.capitalize(cam.enter_die_steel || cam.exit_die_steel || 'Unspecified')) + ' steel';
        }

        async function loadLife(cam) {
            try {
                var ls = await API.camLifespan(cam.id);
                if (state.cam !== cam) return;
                var cur = ls.current_lifespan;
                var est = ls.forecast.estimated_sharpenings_remaining;
                var pct = cur.percent_life_used;
                var html = '<div class="life-line"><span class="muted" style="font-weight:600">Material left</span>' + U.meter(100 - pct, true) +
                    '<span></span><span class="muted">' + U.inches(cur.material_remaining) + ' remaining' +
                    (est !== null ? ' · about ' + est + ' sharpening' + (est === 1 ? '' : 's') + ' left' : '') +
                    (cur.lifespan_number ? ' · lifespan #' + cur.lifespan_number : '') + '</span></div>';
                if (pct >= 90) html = U.inlineAlert('Near end of life: ' + U.inches(cur.material_remaining) + ' remaining. Plan a refill.', 'error') + html;
                else if (pct >= 70) html = U.inlineAlert(pct.toFixed(0) + '% of material life used.', 'warning') + html;
                document.getElementById('lifeInfo').innerHTML = '<div style="margin-top:1rem">' + html + '</div>';
            } catch (e) { /* lifespan is informational */ }
        }

        async function loadHistory(cam) {
            try {
                var data = await API.camItem(cam.id);
                if (state.cam !== cam) return;
                var moves = data.moves.filter(function (m) { return !m.undone; }).slice(0, 5);
                if (!moves.length) return;
                document.getElementById('historyList').innerHTML = moves.map(function (m) {
                    return '<div class="timeline-item"><div>' + U.stationBadge(m.from_station) + '<span class="arrow">→</span>' +
                        U.stationBadge(m.to_station) +
                        (m.material_removed !== null ? ' <span class="muted">' + U.inches(m.material_removed) + ' removed</span>' : '') +
                        '</div><div class="muted nowrap" title="' + U.esc(U.formatDateTime(m.moved_at)) + '">' +
                        U.esc(m.operator || '') + ' · ' + U.timeAgo(m.moved_at) + '</div></div>';
                }).join('');
                document.getElementById('historyBlock').classList.toggle('hidden', state.scope === 'set');
            } catch (e) { /* history is informational */ }
        }

        // ========== Moving ==========

        document.querySelectorAll('.station-btn').forEach(function (btn) {
            btn.addEventListener('click', function () {
                if (btn.disabled || state.moving) return;
                var station = btn.dataset.station;
                (state.scope === 'set' ? moveSet(station, btn) : moveOne(station, btn));
            });
        });

        function busy(on) {
            state.moving = on;
            entryInput.readOnly = on;
            lookupBtn.disabled = on;
            document.querySelectorAll('[data-scope], [data-action="reset"]').forEach(function (b) { b.disabled = on; });
            document.querySelectorAll('.station-btn').forEach(function (b) { b.style.pointerEvents = on ? 'none' : ''; });
        }

        async function earlyRefillDetails(cam, job) {
            var lifespan = await API.camLifespan(cam.id);
            var current = lifespan.current_lifespan;
            if (!current.early_refill_required) return {};
            return U.openDialog({
                title: 'Early refill: ' + U.toolIdText(job.s_number, cam.set_no, cam.cam_no),
                text: 'This tool has more than 10% of its life remaining. Enter a reason for refilling early.',
                confirmLabel: 'Confirm refill',
                danger: true,
                body: U.inlineAlert(U.inches(current.material_remaining) + ' remaining (' + current.percent_life_used + '% used)', 'warning') +
                    '<div class="field"><label class="field-label" for="earlyRefillNote">Reason for early refill</label>' +
                    '<textarea id="earlyRefillNote" class="textarea" rows="3" maxlength="486" placeholder="Reason for early refill" autofocus></textarea></div>' +
                    '<label class="switch field"><input id="earlyRefillExclude" type="checkbox" checked>' +
                    '<span class="switch-track"></span><span class="switch-text"><strong>Exclude this lifecycle from the normal average</strong>' +
                    '<span>Recommended if this was an abnormal lifecycle.</span></span></label>',
                onConfirm: function (dialog) {
                    var note = dialog.querySelector('#earlyRefillNote').value.trim();
                    if (!note) throw new Error('A reason is required for early refill');
                    return { notes: 'Early refill: ' + note, exclude_from_avg: dialog.querySelector('#earlyRefillExclude').checked };
                }
            });
        }

        function showBumps(bumps, job, batch) {
            if (!bumps.length) return;
            lastBumpBatch = batch;
            var banner = document.getElementById('bumpBanner');
            banner.innerHTML = '<span>' + bumps.map(function (b) {
                return U.esc(U.toolIdText(job.s_number, b.set_no, b.cam_no)) + ' was bumped to Sharpen';
            }).join('<br>') + '</span><button type="button" class="btn btn-lg btn-ghost" aria-label="Dismiss bump notice">Dismiss</button>';
            banner.classList.remove('hidden');
            banner.querySelector('button').onclick = function () { banner.classList.add('hidden'); };
        }

        async function moveOne(station, btn) {
            var cam = state.cam, job = state.job;
            var label = U.toolIdText(job.s_number, cam.set_no, cam.cam_no);
            busy(true);
            try {
                var material = null;
                if (cam.status_station === 'sharpen' && station === 'cabinet') {
                    material = await U.materialDialog(label);
                    if (material === null) return;
                }
                var refill = station === 'refill' ? await earlyRefillDetails(cam, job) : {};
                if (refill === null) return;
                var result = await API.moveCam(Object.assign({cam_item_id:cam.id, to_station:station, material_removed:material}, refill));
                U.toast(label + ' → ' + U.stationLabel(station), {type:'success', action:{label:'Undo', onClick:function () { undoOperation(result.batch_id, label); }}});
                showBumps(result.auto_bumped ? [result.auto_bumped] : [], job, result.batch_id);
                resetUI();
                window.dispatchEvent(new CustomEvent('camMoved', {detail:result}));
            } catch (err) { U.toast(err.message, {type:'error'}); }
            finally { busy(false); }
        }

        // One dialog for the entire operation. Blank overrides inherit the shared value.
        async function setMoveDetails(station, affected, total) {
            var readings = affected.filter(function (c) { return station === 'cabinet' && c.status_station === 'sharpen'; });
            var early = [];
            if (station === 'refill') {
                var life = await Promise.all(affected.map(function (c) { return API.camLifespan(c.id); }));
                early = affected.filter(function (c, i) { return life[i].current_lifespan.early_refill_required; });
            }
            var label = 'Move ' + affected.length + ' of ' + total + ' cams to ' + U.stationLabel(station);
            if (!readings.length && !early.length) {
                return await U.confirmDialog(label + '?', 'All changes apply together.', {confirmLabel:label}) ? {material_removed:{},notes:{},exclude_from_avg:{}} : null;
            }
            var material = readings.length > 0, required = material ? readings : early;
            return U.openDialog({title:label, confirmLabel:label, wide:true,
                text:material ? 'Enter material removed in inches. Blank overrides use the same value for all.' : 'Cams with more than 10% material left need a reason. Blank overrides use the same reason for all.',
                body:'<p>' + affected.map(function (c) { return 'Cam ' + c.cam_no + ' · ' + camDescription(c); }).join('<br>') + '</p>' +
                    '<div class="field"><label class="field-label" for="sharedValue">Same ' + (material ? 'value' : 'reason') + ' for all</label><input id="sharedValue" class="input" ' + (material ? 'type="number" inputmode="decimal" min="0" max="1" step="0.001" placeholder="0.015"' : 'type="text" maxlength="486"') + '></div>' +
                    required.map(function (c) { return '<div class="field"><label class="field-label" for="override'+c.id+'">Cam ' + c.cam_no + ' override (optional)</label><input class="input" id="override'+c.id+'" data-override="'+c.id+'" ' + (material ? 'type="number" inputmode="decimal" min="0" max="1" step="0.001"' : 'type="text" maxlength="486"') + '></div>'; }).join('') +
                    (material ? '' : '<label class="switch field"><input type="checkbox" id="excludeAll" checked><span class="switch-track"></span><span class="switch-text">Exclude these early-refill lifespans from the average</span></label>'),
                onConfirm:function (dialog) {
                    var data = {material_removed:{},notes:{},exclude_from_avg:{}};
                    required.forEach(function (c) {
                        var value = dialog.querySelector('#override'+c.id).value.trim() || dialog.querySelector('#sharedValue').value.trim();
                        if (material) {
                            var n = Number(value);
                            if (!value || !Number.isFinite(n) || n < 0 || n > 1) throw new Error('Cam '+c.cam_no+': enter inches between 0 and 1');
                            data.material_removed[c.id] = n;
                        } else {
                            if (!value) throw new Error('Cam '+c.cam_no+': a reason is required');
                            data.notes[c.id] = 'Early refill: '+value;
                            data.exclude_from_avg[c.id] = dialog.querySelector('#excludeAll').checked;
                        }
                    });
                    return data;
                }});
        }

        async function moveSet(station, btn) {
            var job = state.job, setNo = state.cam.set_no;
            var cams = state.setCams.slice(), affected = cams.filter(function (c) { return c.status_station !== station; });
            busy(true);
            try {
                var details = await setMoveDetails(station, affected, cams.length);
                if (details === null) return;
                var result = await API.moveSet(Object.assign({job_id:job.id,set_no:setNo,to_station:station}, details));
                var label = U.toolIdText(job.s_number, setNo);
                U.toast(label + ': moved ' + result.moved.length + ' of ' + cams.length + ' cams to ' + U.stationLabel(station), {type:'success',action:{label:'Undo',onClick:function () { undoOperation(result.batch_id,label); }}});
                showBumps(result.bumped, job, result.batch_id);
                resetUI();
                window.dispatchEvent(new CustomEvent('camMoved', {detail:result}));
            } catch (err) { U.toast(err.message, {type:'error'}); }
            finally { busy(false); }
        }

        async function undoOperation(batch, label) {
            try {
                var result = await API.undoBatch(batch);
                U.toast('Undid ' + result.undone_count + ' cam move(s): ' + label, {type:'info'});
                if (lastBumpBatch === batch) document.getElementById('bumpBanner').classList.add('hidden');
                loadActivity(); loadIdle();
            } catch (e) { U.toast(e.message, {type:'error'}); }
        }

        undoBtn.addEventListener('click', async function () {
            var cam = state.cam;
            if (!cam || state.moving) return;
            var label = U.toolIdText(state.job.s_number, cam.set_no, cam.cam_no);
            var data;
            try { data = await API.camItem(cam.id); } catch (e) { U.toast(e.message,{type:'error'}); return; }
            var last = data.moves.find(function (m) { return !m.undone; });
            if (!last) { U.toast('No move to undo', {type:'warning'}); return; }
            var ok = await U.confirmDialog('Undo last move?', 'Reverts the complete operation for ' + label + ', including every set member and auto-bumped cam it touched.', {confirmLabel:'Undo move'});
            if (!ok) return;
            busy(true);
            try {
                var result = last.batch_id ? await API.undoBatch(last.batch_id) : await API.undoMove(cam.id);
                U.toast('Undid ' + (result.undone_count || 1) + ' cam move(s)', {type:'success'});
                resetUI();
            } catch (e) { U.toast(e.message,{type:'error'}); }
            finally { busy(false); }
        });

        function cancelOpenTool() {
            if (state.cam) U.toast('Cancelled ' + U.toolIdText(state.job.s_number, state.cam.set_no, state.scope === 'cam' ? state.cam.cam_no : null), {duration:2500});
            if (state.cam || !pickerCard.classList.contains('hidden')) {
                document.body.classList.remove('has-tool');
                state.cam = null; state.setCams = [];
                pickerCard.classList.add('hidden'); moveCard.classList.add('hidden'); idlePanel.classList.remove('hidden');
            }
        }
        entryInput.addEventListener('input', function () { if (!state.moving) cancelOpenTool(); });

        function resetUI() {
            document.body.classList.remove('has-tool');
            state.cam = null;
            state.setCams = [];
            pickerCard.classList.add('hidden');
            moveCard.classList.add('hidden');
            entryInput.value = '';
            entryInput.focus();
            idlePanel.classList.remove('hidden');
            loadActivity();
            loadIdle();
        }

        // ========== Idle status ==========

        async function loadStationTiles() {
            var target = document.getElementById('stationTiles');
            try {
                var rows = await API.analytics('station-counts'), counts = {};
                rows.forEach(function (r) { counts[r.station] = r.count; });
                target.innerHTML = U.STATIONS.map(function (s) { return '<div class="stat" data-station="' + s + '"><div class="stat-label">' + U.stationLabel(s) + '</div><div class="stat-value">' + U.number(counts[s] || 0) + '</div></div>'; }).join('');
            } catch (e) { target.innerHTML = U.inlineAlert(e.message,'error'); }
        }

        async function loadIdle() {
            loadStationTiles();
            try {
                var hot = await API.hotList();
                if (!Array.isArray(hot)) throw new Error('Could not load jobs needing attention');
                hot = hot.slice(0, 3);
                var list = document.getElementById('attentionList');
                if (!hot.length) {
                    list.innerHTML = U.emptyState('checkCircle', 'All clear', 'No jobs are waiting on sharpening.');
                    return;
                }
                list.innerHTML = hot.map(function (j) {
                    var flags = (j.has_blocked_position ? '<span class="flag">' + U.icon('alert') + 'Blocked</span>' : '') +
                        (j.all_in_sharpen ? '<span class="flag flag-warning">All in sharpen</span>' : '');
                    return '<button type="button" class="attention-item" data-s="' + U.esc(j.s_number) + '">' +
                        '<div><div class="row">' + U.toolId(j.s_number) + U.priorityBadge(j.priority_level) + flags + '</div>' +
                        '<div class="muted" style="font-size:0.88rem">' + (j.title ? U.esc(j.title) + ' · ' : '') + j.sharpen_count + ' in sharpen · ' +
                        j.available_sets + ' set' + (j.available_sets === 1 ? '' : 's') + ' available</div></div>' +
                        U.stackbar({ active: j.active_count, sharpen: j.sharpen_count, cabinet: j.cabinet_count, refill: j.refill_count }) +
                        '</button>';
                }).join('');
                list.querySelectorAll('[data-s]').forEach(function (b) {
                    b.addEventListener('click', function () { entryInput.value = b.dataset.s; lookup(b.dataset.s); });
                });
            } catch (err) {
                document.getElementById('attentionList').innerHTML = U.inlineAlert(err.message, 'error');
            }
        }

        // ========== Recent activity ==========

        var activityMoves = {};

        async function loadActivity() {
            var list = document.getElementById('activityList');
            try {
                var moves = await API.moves({ limit: 12 });
                activityMoves = {};
                if (!moves.length) {
                    list.innerHTML = U.emptyState('clock', 'No moves yet', 'Moves recorded on any kiosk show up here.');
                    return;
                }
                list.innerHTML = moves.map(function (m) {
                    activityMoves[m.id] = m;
                    return '<div class="activity-item' + (m.undone ? ' is-undone' : '') + '">' +
                        U.stationBadge(m.to_station) +
                        '<div class="what"><a href="#" data-move="' + m.id + '">' + U.toolId(m.s_number, m.set_no, m.cam_no) + '</a>' +
                        '<div class="muted">' + (m.undone ? 'Undone · ' : m.from_station === 'new' ? 'Created · ' : 'from ' + U.esc(U.stationLabel(m.from_station)) + ' · ') + U.esc(m.operator || '') + '</div></div>' +
                        '<span class="when" title="' + U.esc(U.formatDateTime(m.moved_at)) + '">' + U.timeAgo(m.moved_at) + '</span></div>';
                }).join('');
                list.querySelectorAll('[data-move]').forEach(function (a) {
                    a.addEventListener('click', function (e) {
                        e.preventDefault();
                        var m = activityMoves[a.dataset.move];
                        entryInput.value = m.s_number + '-' + m.set_no + '-' + m.cam_no;
                        lookup(entryInput.value);
                    });
                });
            } catch (err) {
                list.innerHTML = U.inlineAlert(err.message, 'error');
            }
        }

        // ========== Keyboard ==========

        document.addEventListener('keydown', function (e) {
            if (document.querySelector('dialog[open]') || document.querySelector('.login-overlay:not(.hidden)')) return;
            if (state.moving || (window.CamTour && CamTour.active())) return;
            if (e.key === 'Escape' && (state.cam || !pickerCard.classList.contains('hidden'))) {
                resetUI();
                return;
            }
            // Scan anytime: printable keys typed outside a field start a new lookup
            var t = e.target;
            var inField = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT');
            if (!inField && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey && e.key !== ' ') {
                if (state.moving) return;
                cancelOpenTool();
                e.preventDefault();
                entryInput.value = e.key;
                entryInput.focus();
            }
        });

        window.EntryLookup = function (entry) { entryInput.value = entry; return lookup(entry); };
        window.EntryTourView = {
            scope: setScope,
            reset: resetUI,
            current: function () { return state.cam && state.cam.id; }
        };

        Auth.onReady(function () {
            loadActivity();
            loadIdle();
            var q = new URLSearchParams(location.search).get('q');
            if (q) {
                history.replaceState(null, '', location.pathname);
                entryInput.value = q;
                lookup(q);
            } else {
                entryInput.focus();
            }
        });
        setInterval(function () { if (document.visibilityState === 'visible' && Session.isLoggedIn()) {
            loadActivity();
            if (!idlePanel.classList.contains('hidden')) loadIdle();
        } }, 30000);
    })();
