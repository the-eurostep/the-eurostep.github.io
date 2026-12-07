(function () {
    var header = document.querySelector('header');
    var toggle = document.getElementById('menu-toggle');
    var panel = document.getElementById('nav-panel');
    if (!header || !toggle || !panel) { return; }

    var mobile = window.matchMedia('(max-width: 1024px)');

    function closeSubmenus() {
        var open = panel.querySelectorAll('.nav-item.open');
        for (var i = 0; i < open.length; i++) {
            open[i].classList.remove('open');
            var l = open[i].querySelector('.nav-link');
            if (l) { l.setAttribute('aria-expanded', 'false'); }
        }
    }

    function setOpen(isOpen) {
        header.classList.toggle('menu-open', isOpen);
        toggle.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
        toggle.setAttribute('aria-label', isOpen ? 'Close menu' : 'Open menu');
        if (!isOpen) { closeSubmenus(); }
    }

    toggle.addEventListener('click', function () {
        setOpen(!header.classList.contains('menu-open'));
    });

    // Voci con sottomenu: su telefono si aprono con un tocco, una alla volta
    var items = panel.querySelectorAll('.nav-item');
    Array.prototype.forEach.call(items, function (item) {
        var link = item.querySelector('.nav-link');
        var sub = item.querySelector('.dropdown-content');
        if (!link || !sub) { return; }
        item.classList.add('has-sub');
        link.setAttribute('aria-expanded', 'false');
        link.addEventListener('click', function (e) {
            if (link.getAttribute('href') === '#') { e.preventDefault(); }
            if (!mobile.matches) { return; }
            var willOpen = !item.classList.contains('open');
            closeSubmenus();
            if (willOpen) {
                item.classList.add('open');
                link.setAttribute('aria-expanded', 'true');
            }
        });
    });

    // Chiusura: tocco fuori dall'intestazione, tasto Esc, ritorno a schermo largo
    document.addEventListener('click', function (e) {
        if (!header.contains(e.target)) { setOpen(false); }
    });
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') { setOpen(false); }
    });
    function onBreakpoint(e) { if (!e.matches) { setOpen(false); } }
    if (mobile.addEventListener) { mobile.addEventListener('change', onBreakpoint); }
    else if (mobile.addListener) { mobile.addListener(onBreakpoint); }
})();
