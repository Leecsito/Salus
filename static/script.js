document.addEventListener('DOMContentLoaded', () => {
    const chatForm = document.getElementById('chat-form');
    const messageInput = document.getElementById('message-input');
    const chatMessages = document.getElementById('chat-messages');
    const sendBtn = document.getElementById('send-btn');
    const resetBtn = document.getElementById('reset-btn');

    // Auto-focus input
    messageInput.focus();

    function scrollToBottom() {
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    function addMessage(content, type) {
        const msgDiv = document.createElement('div');
        msgDiv.className = `message ${type}-message`;
        
        // Convierte saltos de línea en <br> y URLs en enlaces si es necesario
        // En este caso, solo ponemos el texto con saltos de línea preservados
        let formattedContent = content.replace(/\n/g, '<br>');
        
        // Detectar URLs y hacerlas clickeables si es bot. Se limpia la puntuación
        // pegada (paréntesis, punto, coma...) para que el enlace no salga roto.
        if (type === 'bot') {
            const urlRegex = /(https?:\/\/[^\s<>()]+)/g;
            formattedContent = formattedContent.replace(urlRegex, (url) => {
                const limpia = url.replace(/[.,;:!?]+$/, '');
                const cola = url.slice(limpia.length);
                return `<a href="${limpia}" target="_blank" rel="noopener noreferrer">Ver Producto</a>${cola}`;
            });
        }

        msgDiv.innerHTML = `<p>${formattedContent}</p>`;
        chatMessages.appendChild(msgDiv);
        scrollToBottom();
    }

    function showTypingIndicator() {
        const indicatorDiv = document.createElement('div');
        indicatorDiv.className = 'message bot-message typing-container';
        indicatorDiv.id = 'typing-indicator';
        indicatorDiv.innerHTML = `
            <div class="typing-indicator">
                <div class="typing-dot"></div>
                <div class="typing-dot"></div>
                <div class="typing-dot"></div>
            </div>
        `;
        chatMessages.appendChild(indicatorDiv);
        scrollToBottom();
    }

    function hideTypingIndicator() {
        const indicator = document.getElementById('typing-indicator');
        if (indicator) {
            indicator.remove();
        }
    }

    chatForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        
        const message = messageInput.value.trim();
        if (!message) return;

        // UI: Add user message
        addMessage(message, 'user');
        messageInput.value = '';
        messageInput.disabled = true;
        sendBtn.disabled = true;

        // UI: Show typing
        showTypingIndicator();

        try {
            const response = await fetch('/api/chat', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ mensaje: message })
            });

            const data = await response.json();
            
            hideTypingIndicator();
            
            if (response.ok) {
                addMessage(data.respuesta, 'bot');
            } else {
                addMessage('Lo siento, ocurrió un error de conexión.', 'system');
            }

        } catch (error) {
            hideTypingIndicator();
            addMessage('Lo siento, no pude conectar con el servidor.', 'system');
            console.error('Error:', error);
        } finally {
            messageInput.disabled = false;
            sendBtn.disabled = false;
            messageInput.focus();
        }
    });

    resetBtn.addEventListener('click', async () => {
        if (confirm("¿Estás seguro de reiniciar el chat?")) {
            try {
                await fetch('/api/reset', { method: 'POST' });
                chatMessages.innerHTML = `
                    <div class="message system-message">
                        <p>Chat reiniciado. ¿En qué te podemos ayudar hoy?</p>
                    </div>
                `;
            } catch (error) {
                console.error("Error al reiniciar", error);
            }
        }
    });

    // ── Panel de logs del servidor ──────────────────────────────
    const logBtn     = document.getElementById('log-btn');
    const logPanel   = document.getElementById('log-panel');
    const logEntries = document.getElementById('log-entries');
    const logClose   = document.getElementById('log-close');
    const logClear   = document.getElementById('log-clear');
    const logCopy    = document.getElementById('log-copy');
    const logAuto    = document.getElementById('log-autoscroll');
    const logStatus  = document.getElementById('log-status');

    let logTimer = null;
    let ultimasEntradas = [];
    // Token de LOGS_TOKEN: se pide una vez y se conserva solo en memoria.
    let logsToken = '';

    async function fetchLogs(url, opciones = {}) {
        const opcionesConToken = {
            ...opciones,
            headers: { ...(opciones.headers || {}) }
        };
        if (logsToken) {
            opcionesConToken.headers['X-Logs-Token'] = logsToken;
        }
        let respuesta = await fetch(url, opcionesConToken);
        if (respuesta.status === 401) {
            const token = window.prompt('Este panel requiere token (LOGS_TOKEN):');
            if (token && token.trim()) {
                logsToken = token.trim();
                opcionesConToken.headers['X-Logs-Token'] = logsToken;
                respuesta = await fetch(url, opcionesConToken);
            }
        }
        return respuesta;
    }

    function crearCelda(clase, texto) {
        const celda = document.createElement('span');
        celda.className = clase;
        celda.textContent = texto;
        return celda;
    }

    function renderAviso(mensaje) {
        ultimasEntradas = [];
        logEntries.textContent = '';
        const aviso = document.createElement('div');
        aviso.className = 'log-empty';
        aviso.textContent = mensaje;
        logEntries.appendChild(aviso);
    }

    function renderLogs(entradas) {
        ultimasEntradas = entradas;
        logEntries.textContent = '';
        if (!entradas.length) {
            renderAviso('Sin actividad todavía.');
            return;
        }
        for (const entrada of entradas) {
            const fila = document.createElement('div');
            fila.className = 'log-row log-' + (entrada.nivel || 'info').toLowerCase();
            fila.append(
                crearCelda('log-time', entrada.ts || ''),
                crearCelda('log-level', entrada.nivel || ''),
                crearCelda('log-module', entrada.modulo || ''),
                crearCelda('log-msg', entrada.mensaje || '')
            );
            logEntries.appendChild(fila);
        }
        if (logAuto.checked) {
            logEntries.scrollTop = logEntries.scrollHeight;
        }
    }

    async function cargarLogs() {
        try {
            const respuesta = await fetchLogs('/api/logs?limit=200');
            const datos = await respuesta.json();
            if (respuesta.ok) {
                logStatus.textContent = 'en vivo';
                logStatus.className = 'log-status ok';
                renderLogs(datos.logs || []);
            } else {
                logStatus.textContent = 'error';
                logStatus.className = 'log-status error';
                renderAviso(datos.respuesta || 'Logs no disponibles.');
            }
        } catch (error) {
            logStatus.textContent = 'sin conexión';
            logStatus.className = 'log-status error';
            renderAviso('No se pudo conectar con /api/logs.');
        }
    }

    function detenerLogs() {
        if (logTimer) {
            clearInterval(logTimer);
            logTimer = null;
        }
    }

    logBtn.addEventListener('click', () => {
        const estabaAbierto = !logPanel.hidden;
        logPanel.hidden = estabaAbierto;
        logBtn.classList.toggle('active', !estabaAbierto);
        if (estabaAbierto) {
            detenerLogs();
        } else {
            cargarLogs();
            logTimer = setInterval(cargarLogs, 3000);
        }
    });

    logClose.addEventListener('click', () => {
        logPanel.hidden = true;
        logBtn.classList.remove('active');
        detenerLogs();
    });

    logClear.addEventListener('click', async () => {
        const textoOriginal = logClear.textContent;
        try {
            await fetchLogs('/api/logs/clear', { method: 'POST' });
            renderAviso('Logs vaciados.');
            logClear.textContent = 'Limpiado ✓';
            setTimeout(() => { logClear.textContent = textoOriginal; }, 1200);
        } catch (error) {
            ultimasEntradas = [];
            logEntries.textContent = '';
            logStatus.textContent = 'sin conexión';
            logStatus.className = 'log-status error';
        }
    });

    async function copiarLogs() {
        const texto = ultimasEntradas
            .map(e => `[${e.ts}] ${e.nivel} ${e.modulo}: ${e.mensaje}`)
            .join('\n');

        if (!texto) {
            logCopy.textContent = 'Vacío';
            setTimeout(() => { logCopy.textContent = 'Copiar'; }, 1200);
            return;
        }

        try {
            await navigator.clipboard.writeText(texto);
        } catch (error) {
            const area = document.createElement('textarea');
            area.value = texto;
            area.style.position = 'fixed';
            area.style.opacity = '0';
            document.body.appendChild(area);
            area.select();
            document.execCommand('copy');
            area.remove();
        }

        logCopy.textContent = 'Copiado ✓';
        setTimeout(() => { logCopy.textContent = 'Copiar'; }, 1500);
    }

    logCopy.addEventListener('click', copiarLogs);
});
