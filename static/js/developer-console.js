(() => {
    const mainContent = document.querySelector('.main-content');
    const panel = document.getElementById('developer-console');
    const openButton = document.getElementById('developer-console-open');
    const closeButton = document.getElementById('developer-console-close');
    const resizer = panel && panel.querySelector('.developer-console-resizer');
    const consolePanel = panel && panel.querySelector('[data-developer-panel="console"]');
    const emptyState = consolePanel && consolePanel.querySelector('.developer-console-empty');

    if (!mainContent || !panel || !openButton || !closeButton || !resizer ||
        !consolePanel || !emptyState) return;

    const MIN_PANEL_WIDTH = 300;
    const DEFAULT_PANEL_WIDTH = 420;
    const MAX_LOGS = 2000;
    const LEVEL_CLASSES = {
        INFO: 'info',
        DEBUG: 'debug',
        WARNING: 'warning',
        SEVERE: 'severe'
    };
    let panelWidth = DEFAULT_PANEL_WIDTH;
    let shouldFollowLogs = true;
    let activeSessionId = null;
    const seenLogKeys = new Set();
    const seenLogOrder = [];

    const logList = document.createElement('div');
    logList.className = 'developer-console-logs';
    logList.setAttribute('role', 'log');
    logList.setAttribute('aria-label', 'Registros de consola del navegador');
    logList.setAttribute('aria-live', 'polite');
    logList.hidden = true;
    consolePanel.appendChild(logList);

    function isAtLogEnd() {
        return logList.scrollHeight - logList.scrollTop - logList.clientHeight <= 24;
    }

    function scrollToLogEnd() {
        logList.scrollTop = logList.scrollHeight;
    }

    function clearConsole() {
        while (logList.firstChild) logList.removeChild(logList.firstChild);
        emptyState.hidden = false;
        logList.hidden = true;
        activeSessionId = null;
        seenLogKeys.clear();
        seenLogOrder.length = 0;
        shouldFollowLogs = true;
        logList.scrollTop = 0;
    }

    function asText(value) {
        return value == null ? '' : String(value);
    }

    function formatTimestamp(value) {
        const raw = asText(value);
        const milliseconds = Number(value);
        if (!raw || !Number.isFinite(milliseconds)) {
            return { text: raw, iso: '' };
        }

        const date = new Date(milliseconds);
        if (Number.isNaN(date.getTime())) {
            return { text: raw, iso: '' };
        }
        const time = date.toLocaleTimeString('es-ES', {
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
            hour12: false
        });
        return {
            text: `${time}.${String(date.getMilliseconds()).padStart(3, '0')}`,
            iso: date.toISOString()
        };
    }

    function rememberLog(key) {
        if (seenLogKeys.has(key)) return false;
        seenLogKeys.add(key);
        seenLogOrder.push(key);
        if (seenLogOrder.length > MAX_LOGS) {
            seenLogKeys.delete(seenLogOrder.shift());
        }
        return true;
    }

    function addConsoleLog(event) {
        const log = event.detail;
        if (!log || typeof log !== 'object') return;

        const sessionId = asText(log.session_id);
        if (sessionId && activeSessionId && sessionId !== activeSessionId) {
            clearConsole();
        }
        if (sessionId) activeSessionId = sessionId;

        const level = asText(log.level || 'INFO').toUpperCase();
        const message = asText(log.message);
        const source = asText(log.source);
        const timestamp = asText(log.timestamp);
        const key = JSON.stringify([sessionId, timestamp, level, message, source]);
        if (!rememberLog(key)) return;

        const followLogs = panel.hidden ? shouldFollowLogs : isAtLogEnd();
        const row = document.createElement('div');
        row.className = `developer-console-entry developer-console-entry-${LEVEL_CLASSES[level] || 'unknown'}`;

        const time = document.createElement('time');
        const formattedTime = formatTimestamp(log.timestamp);
        time.className = 'developer-console-entry-time';
        time.textContent = formattedTime.text;
        time.title = formattedTime.iso || timestamp;
        if (formattedTime.iso) time.dateTime = formattedTime.iso;

        const levelLabel = document.createElement('span');
        levelLabel.className = 'developer-console-entry-level';
        levelLabel.textContent = level;

        const messageText = document.createElement('span');
        messageText.className = 'developer-console-entry-message';
        messageText.textContent = message;

        const sourceText = document.createElement('span');
        sourceText.className = 'developer-console-entry-source';
        sourceText.textContent = source || '—';

        row.append(time, levelLabel, messageText, sourceText);
        emptyState.hidden = true;
        logList.hidden = false;
        logList.appendChild(row);

        while (logList.childElementCount > MAX_LOGS) {
            logList.removeChild(logList.firstChild);
        }
        if (followLogs) {
            shouldFollowLogs = true;
            scrollToLogEnd();
        } else {
            shouldFollowLogs = false;
        }
    }

    document.addEventListener('developer-console:log', addConsoleLog);
    document.addEventListener('developer-console:clear', clearConsole);
    logList.addEventListener('scroll', () => {
        shouldFollowLogs = isAtLogEnd();
    });

    function setOpen(isOpen) {
        if (!isOpen && !panel.hidden) {
            shouldFollowLogs = isAtLogEnd();
        }
        panel.hidden = !isOpen;
        mainContent.classList.toggle('developer-console-open', isOpen);
        openButton.setAttribute('aria-expanded', String(isOpen));
        if (isOpen && shouldFollowLogs) {
            window.requestAnimationFrame(scrollToLogEnd);
        }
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
