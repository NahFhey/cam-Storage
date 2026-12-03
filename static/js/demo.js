(function () {
    'use strict';
    async function enter(tour) {
        try {
            await API.demoLogin();
            if (tour) { localStorage.setItem('cam_tour_step', '0'); localStorage.removeItem('cam_tour_tool'); }
            location.href = tour ? '/static/hot-list.html' : '/static/index.html';
        } catch (e) { document.getElementById('landingError').innerHTML = UI.inlineAlert(e.message, 'error'); }
    }
    document.getElementById('tryDemo').onclick = function () { enter(false); };
    document.getElementById('takeTour').onclick = function () { enter(true); };
})();
