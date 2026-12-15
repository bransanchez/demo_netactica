/**
 * Netactica Monitor - Frontend Vue 3 Application
 * Maneja eventos Server-Sent Events (SSE), estado de pasos, tabla de peticiones,
 * reproductor de video del proceso y lightbox de screenshots.
 */

const { createApp, ref, computed, nextTick, onMounted, onUnmounted } = Vue;
const isCancellationPage = window.location.pathname === '/cancelar';
const networkTabs = [
    { id: 'headers', label: 'Headers' },
    { id: 'response', label: 'Response' },
    { id: 'timing', label: 'Timing' }
];
const timingLabels = {
    queued: 'En cola',
    proxy: 'Proxy',
    dns: 'Resolución DNS',
    connect: 'Conexión inicial',
    tls: 'Negociación TLS',
    send: 'Envío de la petición',
    wait: 'Espera del primer byte (TTFB)',
    response: 'Espera y recepción de cabeceras',
    headers: 'Recepción de cabeceras',
    download: 'Descarga del contenido',
    unmeasured: 'Tiempo sin desglose'
};
const durationFormat = new Intl.NumberFormat('es', { maximumFractionDigits: 2 });

function formatDuration(ms) {
    if (ms > 0 && ms < 0.01) return '< 0,01 ms';
    return `${durationFormat.format(ms)} ms`;
}

function timingSegments(req) {
    if (req.time_ms == null) return [];
    const segments = req.timing_segments || [{ phase: 'unmeasured', ms: req.time_ms }];
    const total = segments.reduce((sum, segment) => sum + segment.ms, 0);
    return segments.map(segment => ({
        ...segment,
        width: total > 0 ? `${(segment.ms / total) * 100}%` : '0%'
    }));
}

const NetworkTiming = {
    template: '#network-timing-template',
    props: ['request'],
    setup(props) {
        const totals = computed(() => {
            const phases = {};
            for (const { phase, ms } of timingSegments(props.request)) {
                phases[phase] = (phases[phase] || 0) + ms;
            }
            return phases;
        });
        return { totals, timingLabels, formatDuration, timingSegments };
    }
};

const app = createApp({
    components: { NetworkTiming },
    setup() {
        // --- Estado reactivo ---
        const connected = ref(false);
        const isRunning = ref(false);
        const runningFlow = ref(null);
        const steps = ref([]);
        const requests = ref([]);
        const requestMap = ref({});
        const infoLines = ref([]);
        const expandedReq = ref(null);
        const activeNetworkTab = ref('headers');
        const networkQuery = ref('');
        const networkType = ref('');
        const networkErrorsOnly = ref(false);
        const timingTooltipId = ref(null);
        const timingTooltipRef = ref(null);
        const timingTooltipPosition = ref(null);
        const recording = ref(false);
        const videoUrl = ref(null);
        const infoLogRef = ref(null);
        const canCancel = ref(false);

        // Modal Lightbox
        const lightbox = ref({
            open: false,
            src: '',
            title: '',
            stepIndex: 0
        });

        const MAX_INFO = 300;

        // --- Computed ---
        const completedSteps = computed(() =>
            steps.value.filter(s => s.status === 'ok').length
        );

        const requestTypes = computed(() =>
            [...new Set(requests.value.map(req => req.rtype).filter(Boolean))].sort()
        );
        const filteredRequests = computed(() => {
            const query = networkQuery.value.trim().toLowerCase();
            return requests.value.filter(req =>
                (!networkType.value || req.rtype === networkType.value) &&
                (!networkErrorsOnly.value || req.state === 'failed' || req.status >= 400) &&
                (!query || [req.url, req.method, req.status, req.rtype]
                    .some(value => String(value ?? '').toLowerCase().includes(query)))
            ).reverse();
        });
        const timingTooltipRequest = computed(() => requestMap.value[timingTooltipId.value]);

        // --- Métodos de utilidad y etiquetas ---
        function statusLabel(status) {
            const labels = {
                pending: 'Pendiente',
                running: 'En ejecución',
                ok: 'Completado',
                error: 'Error'
            };
            return labels[status] || status;
        }

        function stateLabel(state) {
            const labels = {
                pending: 'En curso',
                done: 'Completa',
                failed: 'Error'
            };
            return labels[state] || state;
        }

        function truncateUrl(url) {
            return url && url.length > 80 ? url.substring(0, 80) + '...' : url;
        }

        function toggleDetail(id, tab) {
            hideTimingTooltip();
            const isOpen = expandedReq.value === id && (!tab || activeNetworkTab.value === tab);
            expandedReq.value = isOpen ? null : id;
            activeNetworkTab.value = tab || 'headers';
            if (!isOpen) {
                nextTick(() => document.getElementById(`network-tab-${activeNetworkTab.value}`)
                    ?.scrollIntoView({ block: 'nearest', inline: 'nearest' }));
            }
        }

        function navigateNetworkTabs(event) {
            const index = networkTabs.findIndex(tab => tab.id === activeNetworkTab.value);
            const last = networkTabs.length - 1;
            const destinations = {
                ArrowLeft: index === 0 ? last : index - 1,
                ArrowRight: index === last ? 0 : index + 1,
                Home: 0,
                End: last
            };
            const target = destinations[event.key];
            if (target === undefined) return;
            event.preventDefault();
            activeNetworkTab.value = networkTabs[target].id;
            document.getElementById(`network-tab-${activeNetworkTab.value}`)?.focus();
        }

        function showTimingTooltip(id, event) {
            const anchor = event.currentTarget;
            if (event.type === 'focus' && !anchor.matches(':focus-visible')) return;
            timingTooltipId.value = id;
            timingTooltipPosition.value = null;
            nextTick(() => {
                if (timingTooltipId.value !== id || !timingTooltipRef.value) return;
                const rect = anchor.getBoundingClientRect();
                const tooltip = timingTooltipRef.value.getBoundingClientRect();
                const gap = 8;
                const left = Math.max(gap, Math.min(rect.left, window.innerWidth - tooltip.width - gap));
                const below = rect.bottom + gap;
                const above = rect.top - tooltip.height - gap;
                const top = below + tooltip.height <= window.innerHeight - gap
                    ? below
                    : Math.max(gap, above);
                timingTooltipPosition.value = { top: `${top}px`, left: `${left}px` };
            });
        }

        function hideTimingTooltip() {
            timingTooltipId.value = null;
        }

        function addInfoLine(message, ts) {
            const time = new Date((ts || Date.now() / 1000) * 1000).toLocaleTimeString();
            infoLines.value.push({ time, message });
            if (infoLines.value.length > MAX_INFO) {
                infoLines.value.splice(0, infoLines.value.length - MAX_INFO);
            }
            nextTick(() => {
                if (infoLogRef.value) {
                    infoLogRef.value.scrollTop = infoLogRef.value.scrollHeight;
                }
            });
        }

        function identifyFlow(stepNames) {
            if (stepNames.includes('Buscar vuelos (aéreo)')) return 'Aéreo';
            if (stepNames.includes('Buscar hoteles')) return 'Hotel';
            return null;
        }

        function startFlow(endpoint, flowName) {
            isRunning.value = true;
            runningFlow.value = flowName;
            videoUrl.value = null;

            fetch(endpoint, { method: 'POST' })
                .then(async res => {
                    const result = await res.json();
                    if (!res.ok) throw new Error(result.error || `HTTP ${res.status}`);
                })
                .catch(err => {
                    addInfoLine(`No se pudo iniciar ${flowName}: ${err.message}`);
                    isRunning.value = false;
                    runningFlow.value = null;
                });
        }

        function openCancellation() {
            window.open('/cancelar', '_blank');
        }

        function refreshCancellationAvailability() {
            fetch('/pago_status')
                .then(async res => {
                    const result = await res.json();
                    if (!res.ok) throw new Error(result.error || `HTTP ${res.status}`);
                    canCancel.value = Boolean(result.available);
                })
                .catch(err => addInfoLine(`No se pudo consultar el pago: ${err.message}`));
        }

        function startCancellation() {
            fetch('/cancelar/iniciar', { method: 'POST' })
                .then(async res => {
                    const result = await res.json();
                    if (!res.ok) throw new Error(result.error || `HTTP ${res.status}`);
                })
                .catch(err => addInfoLine(`No se pudo iniciar la cancelación: ${err.message}`));
        }

        // --- Lightbox ---
        function openLightbox(stepIndex) {
            const step = steps.value[stepIndex];
            if (!step || !step.screenshot) return;
            lightbox.value = {
                open: true,
                src: 'data:image/png;base64,' + step.screenshot,
                title: `Paso ${stepIndex + 1}: ${step.name}`,
                stepIndex
            };
        }

        function closeLightbox() {
            lightbox.value.open = false;
        }

        function navigateLightbox(dir) {
            if (!lightbox.value.open) return;
            let idx = lightbox.value.stepIndex + dir;
            while (idx >= 0 && idx < steps.value.length) {
                if (steps.value[idx].screenshot) {
                    openLightbox(idx);
                    return;
                }
                idx += dir;
            }
        }

        function handleKeydown(e) {
            if (e.key === 'Escape') hideTimingTooltip();
            if (!lightbox.value.open) return;
            if (e.key === 'Escape') closeLightbox();
            if (e.key === 'ArrowLeft') navigateLightbox(-1);
            if (e.key === 'ArrowRight') navigateLightbox(1);
        }

        // --- Lucide Icons Refresh ---
        function refreshIcons() {
            nextTick(() => {
                if (window.lucide && typeof window.lucide.createIcons === 'function') {
                    window.lucide.createIcons();
                }
            });
        }

        // --- SSE (Server-Sent Events) ---
        let evtSource = null;

        function connectSSE() {
            evtSource = new EventSource(
                isCancellationPage ? '/cancelar/stream' : '/stream'
            );

            evtSource.onopen = () => {
                connected.value = true;
                refreshIcons();
            };

            evtSource.onerror = () => {
                connected.value = false;
                refreshIcons();
            };

            evtSource.onmessage = (event) => {
                let data;
                try {
                    data = JSON.parse(event.data);
                } catch (e) {
                    console.error('Error parseando evento SSE:', e, event.data);
                    return;
                }

                if (data.type === 'reset') {
                    document.dispatchEvent(new CustomEvent('developer-console:clear'));
                    const flow = isCancellationPage
                        ? 'Cancelación'
                        : identifyFlow(data.steps || []);
                    if (flow) {
                        runningFlow.value = flow;
                        isRunning.value = true;
                    }
                    steps.value = (data.steps || []).map(name => ({
                        name,
                        status: 'pending',
                        screenshot: null,
                        error: null
                    }));
                    requests.value = [];
                    requestMap.value = {};
                    expandedReq.value = null;
                    networkType.value = '';
                    hideTimingTooltip();
                    infoLines.value = [];
                    videoUrl.value = null;
                    refreshIcons();
                }

                if (data.type === 'pago_completado' && !isCancellationPage) {
                    canCancel.value = Boolean(data.itinerario);
                }

                if (data.type === 'step') {
                    const idx = data.index;
                    if (idx >= 0 && idx < steps.value.length) {
                        const updated = { ...steps.value[idx] };
                        if (data.status) updated.status = data.status;
                        if (data.screenshot) updated.screenshot = data.screenshot;
                        if (data.error) updated.error = data.error;
                        // Usamos splice para que Vue 3 reaccione sin fallar
                        steps.value.splice(idx, 1, updated);
                    }
                }

                if (data.type === 'info') {
                    addInfoLine(data.message, data.ts);
                }

                if (data.type === 'console') {
                    document.dispatchEvent(new CustomEvent('developer-console:log', {
                        detail: data
                    }));
                }

                if (data.type === 'done') {
                    const flow = runningFlow.value;
                    isRunning.value = false;
                    runningFlow.value = null;
                    if (!data.ok) {
                        addInfoLine(`Flujo ${flow || ''} finalizó con error.`);
                        if (data.error) {
                            addInfoLine(`Detalle: ${data.error}`);
                        }
                    } else {
                        addInfoLine(`Flujo ${flow || ''} completado exitosamente.`);
                    }
                    refreshIcons();
                }

                if (data.type === 'recording_started') {
                    recording.value = true;
                    addInfoLine('Grabación de video iniciada.');
                    refreshIcons();
                }

                if (data.type === 'recording_stopped') {
                    recording.value = false;
                    if (data.video_url) {
                        videoUrl.value = data.video_url + '?t=' + Date.now();
                        addInfoLine('Grabación de video finalizada. Video disponible.');
                    }
                    refreshIcons();
                }

                if (data.type === 'net') {
                    const existing = requestMap.value[data.id];
                    if (existing) {
                        Object.assign(existing, data);
                    } else {
                        const req = { ...data };
                        requestMap.value[data.id] = req;
                        requests.value.push(req);
                    }
                }
            };
        }

        // --- Lifecycle ---
        onMounted(() => {
            connectSSE();
            if (isCancellationPage) {
                startCancellation();
            } else {
                refreshCancellationAvailability();
            }
            document.addEventListener('keydown', handleKeydown);
            window.addEventListener('scroll', hideTimingTooltip, true);
            window.addEventListener('resize', hideTimingTooltip);
            refreshIcons();
        });

        onUnmounted(() => {
            if (evtSource) evtSource.close();
            document.removeEventListener('keydown', handleKeydown);
            window.removeEventListener('scroll', hideTimingTooltip, true);
            window.removeEventListener('resize', hideTimingTooltip);
        });

        return {
            connected,
            isRunning,
            runningFlow,
            canCancel,
            steps,
            requests,
            infoLines,
            expandedReq,
            recording,
            videoUrl,
            lightbox,
            infoLogRef,
            completedSteps,
            filteredRequests,
            requestTypes,
            networkQuery,
            networkType,
            networkErrorsOnly,
            networkTabs,
            activeNetworkTab,
            navigateNetworkTabs,
            timingTooltipId,
            timingTooltipRequest,
            timingTooltipRef,
            timingTooltipPosition,
            showTimingTooltip,
            hideTimingTooltip,
            timingSegments,
            formatDuration,
            statusLabel,
            stateLabel,
            truncateUrl,
            toggleDetail,
            startFlow,
            openCancellation,
            openLightbox,
            closeLightbox,
            refreshIcons
        };
    }
});

app.mount('#app');
