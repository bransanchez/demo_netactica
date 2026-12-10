/**
 * Netactica Monitor - Frontend Vue 3 Application
 * Maneja eventos Server-Sent Events (SSE), estado de pasos, tabla de peticiones,
 * reproductor de video del proceso y lightbox de screenshots.
 */

const { createApp, ref, computed, nextTick, onMounted, onUnmounted } = Vue;
const isCancellationPage = window.location.pathname === '/cancelar';

const app = createApp({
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

        const sortedRequests = computed(() =>
            [...requests.value].reverse()
        );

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

        function toggleDetail(id) {
            expandedReq.value = expandedReq.value === id ? null : id;
        }

        function formatDetail(req) {
            return [
                `URL: ${req.url}`,
                `Método: ${req.method}`,
                `Tipo: ${req.rtype || '—'}`,
                `Estado: ${stateLabel(req.state)}`,
                `Status: ${req.status ?? 'Pendiente'}`,
                `Tiempo: ${req.time_ms != null ? req.time_ms + ' ms' : 'Pendiente'}`,
                `Tamaño: ${req.size != null ? req.size + ' bytes' : 'Pendiente'}`,
                `MIME: ${req.mime || '—'}`,
                '',
                'Request headers:',
                JSON.stringify(req.req_headers || {}, null, 2),
                '',
                'Payload:',
                req.post_data || 'No disponible',
                '',
                'Response headers:',
                JSON.stringify(req.res_headers || {}, null, 2),
                '',
                'Response body:',
                req.body || 'No disponible',
                req.error ? `\nError: ${req.error}` : ''
            ].join('\n');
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
            refreshIcons();
        });

        onUnmounted(() => {
            if (evtSource) evtSource.close();
            document.removeEventListener('keydown', handleKeydown);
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
            sortedRequests,
            statusLabel,
            stateLabel,
            truncateUrl,
            toggleDetail,
            formatDetail,
            startFlow,
            openCancellation,
            openLightbox,
            closeLightbox,
            refreshIcons
        };
    }
});

app.mount('#app');
