(() => {
    const mainContent = document.querySelector('.main-content');
    const panel = document.getElementById('developer-console');
    const openButton = document.getElementById('developer-console-open');
    const closeButton = document.getElementById('developer-console-close');
    const resizer = panel && panel.querySelector('.developer-console-resizer');

    if (!mainContent || !panel || !openButton || !closeButton || !resizer) return;

    const MIN_PANEL_WIDTH = 300;
    const DEFAULT_PANEL_WIDTH = 420;
    let panelWidth = DEFAULT_PANEL_WIDTH;

    function setOpen(isOpen) {
        panel.hidden = !isOpen;
        mainContent.classList.toggle('developer-console-open', isOpen);
        openButton.setAttribute('aria-expanded', String(isOpen));
    }

    function setPanelWidth(width) {
        const styles = window.getComputedStyle(mainContent);
        const gap = parseFloat(styles.columnGap) || 24;
        const padding = (parseFloat(styles.paddingLeft) || 0) +
            (parseFloat(styles.paddingRight) || 0);
        const available = mainContent.clientWidth - padding - 340 - 320 - gap * 2;
        const maxWidth = Math.max(MIN_PANEL_WIDTH, Math.min(window.innerWidth * 0.6, available));
        panelWidth = Math.max(MIN_PANEL_WIDTH, Math.min(width, maxWidth));
        mainContent.style.setProperty('--developer-console-width', `${panelWidth}px`);
    }

    openButton.addEventListener('click', () => setOpen(true));
    closeButton.addEventListener('click', () => setOpen(false));

    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !panel.hidden) setOpen(false);
    });

    resizer.addEventListener('pointerdown', event => {
        if (event.button !== 0) return;
        event.preventDefault();
        const startX = event.clientX;
        const startWidth = panel.getBoundingClientRect().width;

        function resize(moveEvent) {
            setPanelWidth(startWidth + startX - moveEvent.clientX);
        }

        function stopResize() {
            document.removeEventListener('pointermove', resize);
            document.removeEventListener('pointerup', stopResize);
            document.removeEventListener('pointercancel', stopResize);
        }

        document.addEventListener('pointermove', resize);
        document.addEventListener('pointerup', stopResize);
        document.addEventListener('pointercancel', stopResize);
    });

    resizer.addEventListener('keydown', event => {
        if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
        event.preventDefault();
        setPanelWidth(panelWidth + (event.key === 'ArrowLeft' ? 16 : -16));
    });

    panel.querySelectorAll('[data-developer-tab]').forEach(tab => {
        tab.addEventListener('click', () => {
            const selectedTab = tab.dataset.developerTab;
            panel.querySelectorAll('[data-developer-tab]').forEach(item => {
                const selected = item === tab;
                item.classList.toggle('active', selected);
                item.setAttribute('aria-selected', String(selected));
                item.tabIndex = selected ? 0 : -1;
            });
            panel.querySelectorAll('[data-developer-panel]').forEach(section => {
                section.hidden = section.dataset.developerPanel !== selectedTab;
            });
        });
    });

    setPanelWidth(DEFAULT_PANEL_WIDTH);
})();
