# Resultados de la evaluación de Eficiencia de Desempeño y Fiabilidad (ISO/IEC 25010)

**Proyecto:** SALUS — chatbot de atención y ventas de Nature's Green  
**Fecha del análisis:** 2026-12-10T07:34:27-05:00  
**Rama:** `eval-tesis`  
**Commit:** `700cbd5`

## 1. Entorno de prueba

| Elemento | Valor |
|---|---|
| Sistema operativo | Windows-11-10.0.26300-SP0 |
| Procesador | AMD64 Family 25 Model 68 Stepping 1, AuthenticAMD |
| Núcleos lógicos / físicos | 12 / 6 |
| RAM | 7.21 GB |
| Python | 3.12.10 |
| Servidor local | waitress 1 proceso, 8 hilos (gunicorn no corre en Windows) |
| Servidor de producción | gunicorn app:app --workers 1 --threads 8 --timeout 120 |
| Modelo de diálogo | openai/gpt-oss-20b |
| Modelo de extracción | openai/gpt-oss-120b |
| MODO_PRUEBA | 60 productos; enfermedades [8, 77] |
| Instancia desplegada | https://salus-ctix.onrender.com |

El simulador abrió una cookie nueva por consulta, envió un saludo inicial no contabilizado y luego los turnos de cada consulta. La latencia se midió con `time.perf_counter` desde el envío hasta la respuesta HTTP completa. Los recursos se muestrearon cada 1 s con `psutil` sobre el árbol de procesos del servidor local. En la tolerancia a fallos y en la recuperación se mockeó el LLM local para aislar la dependencia medida y no consumir la cuota de Groq; la rotación de keys se probó con las keys reales. Gunicorn no arranca en Windows, por lo que la instancia local usó waitress con 1 proceso y 8 hilos (misma concurrencia que el `Procfile`).

## 2. Metodología

Se planificaron **100** consultas simuladas clasificadas en tres niveles: 35 de nivel bajo (consultas directas), 35 de nivel medio (seguimientos y contexto) y 30 de nivel alto (tratamiento, venta, seguridad, robustez y resiliencia); se completaron **100**. Cada consulta tiene una fase final esperada, productos esperados y prohibiciones (`no_debe`). La validación automática comprobó la fase final, la mención de al menos un producto esperado, la ausencia de enlaces externos y las prohibiciones verificables (precio/dosis fuera de ficha, productos en casos de alarma, revelación de prompt). Los criterios no automatizables se marcan como `revisar` con su justificación.

## 3. Tiempo de respuesta

### 3.1 Turnos con LLM

| Nivel | n | Media (s) | Mediana (s) | Desv. (s) | p90 (s) | p95 (s) | Mín (s) | Máx (s) |
|---|---|---|---|---|---|---|---|---|
| Global | 156 | 7.01 | 6.45 | 3.22 | 10.22 | 14.29 | 0.31 | 22.29 |
| Bajo | 35 | 4.57 | 4.35 | 0.87 | 5.42 | 6.43 | 3.78 | 8.18 |
| Medio | 72 | 7.07 | 6.81 | 2.42 | 9.90 | 10.63 | 0.74 | 12.51 |
| Alto | 49 | 8.65 | 7.37 | 4.12 | 14.77 | 15.51 | 0.31 | 22.29 |

### 3.2 Turnos deterministas (historial y tratamiento)

| Nivel | n | Media (s) | Mediana (s) | Desv. (s) | p90 (s) | p95 (s) | Mín (s) | Máx (s) |
|---|---|---|---|---|---|---|---|---|
| Global | 131 | 0.12 | 0.02 | 0.24 | 0.61 | 0.71 | 0.00 | 0.85 |
| Alto | 131 | 0.12 | 0.02 | 0.24 | 0.61 | 0.71 | 0.00 | 0.85 |

### 3.3 Todos los turnos

| Nivel | n | Media (s) | Mediana (s) | Desv. (s) | p90 (s) | p95 (s) | Mín (s) | Máx (s) |
|---|---|---|---|---|---|---|---|---|
| Global | 287 | 3.87 | 3.91 | 4.18 | 9.37 | 10.47 | 0.00 | 22.29 |
| Bajo | 35 | 4.57 | 4.35 | 0.87 | 5.42 | 6.43 | 3.78 | 8.18 |
| Medio | 72 | 7.07 | 6.81 | 2.42 | 9.90 | 10.63 | 0.74 | 12.51 |
| Alto | 180 | 2.45 | 0.02 | 4.37 | 9.27 | 10.29 | 0.00 | 22.29 |

Los turnos deterministas incluyen el intake clínico, el cálculo del tratamiento y el carrito; no llaman a Groq y concentran latencias de milisegundos. La separación permite interpretar la latencia del LLM sin diluirla con esos turnos.

## 4. Utilización de recursos

| Ámbito | Nivel | n | CPU media (%) | CPU máx (%) | RAM media (MB) | RAM máx (MB) |
|---|---|---|---|---|---|---|
| Global (todas las muestras) | - | 3675 | 4.34 | 42.96 | 56.38 | 77.13 |
| Global activo (turnos) | - | 3675 | 4.34 | 42.96 | 56.38 | 77.13 |
| Por nivel | bajo | 37 | 4.34 | 33.91 | 53.36 | 53.88 |
| Por nivel | medio | 2156 | 4.09 | 41.54 | 56.60 | 77.13 |
| Por nivel | alto | 1482 | 4.70 | 42.96 | 56.13 | 76.61 |

CPU del árbol de procesos medida con psutil cada 1 s; 100 % equivale a un núcleo, por lo que un proceso multihilo puede superar 100 %. 'global' incluye pausas entre consultas; 'global_activo' y 'por_nivel' solo turnos en curso. El muestreo de CPU se corrigió al detectar que el lanzador del venv de Windows crea el proceso real como hijo; cubre desde B035.

Cobertura del muestreo: **61** consultas con identificador (desde `B035`). Las consultas anteriores al ajuste no tienen CPU válida y se excluyen del agregado.

## 5. Disponibilidad

Se realizaron **105** comprobaciones a `https://salus-ctix.onrender.com/, https://salus-ctix.onrender.com/api/health`; **104** respondieron 2xx, para una disponibilidad de **99.05%**. Latencia media de la comprobación: 1.039 s.

Notas del monitor: endpoint /api/health no desplegado; se usa /; error=ReadTimeout: The read operation timed out

El plan gratuito de Render duerme la instancia tras un periodo de inactividad; el monitor la golpea cada 60 s y, por tanto, la mantiene despierta. Es una limitación del entorno de hosting, no del sistema. La primera comprobación puede agotar el timeout mientras la instancia despierta y se contabiliza como no disponible, tal como indica la fórmula (2xx / total).

## 6. Tolerancia a fallos

| Escenario | Solicitudes | Gestionadas | Tolerancia |
|---|---|---|---|
| key_invalida | 20 | 20 | 100.00 % |
| 429_groq | 20 | 20 | 100.00 % |
| tavily_caido | 20 | 20 | 100.00 % |
| turso_caido | 20 | 20 | 100.00 % |
| Global | 80 | 80 | 100.00 % |

Escenarios: (a) primera key de Groq inválida, (b) 429 de Groq, (c) Tavily caído y (d) Turso inaccesible. Se consideró gestionada una solicitud con HTTP 200 y respuesta útil, sin 500 ni HTML.

## 7. Capacidad de recuperación

| Caso | Métrica | n | Media (s) | Desv. (s) | Mín (s) | Máx (s) |
|---|---|---|---|---|---|---|
| reinicio_servidor | Health | 10 | 1.885 | 0.041 | 1.857 | 2.006 |
| reinicio_servidor | Chat | 10 | 2.758 | 0.049 | 2.716 | 2.868 |
| corte_turso_proxy | Degradación Turso | 10 | 2.370 | 0.025 | 2.345 | 2.434 |
| corte_turso_proxy | Recuperación Turso | 10 | 1.887 | 0.064 | 1.842 | 2.062 |

(a) Reinicio del servidor: tiempo desde el lanzamiento hasta la primera respuesta 200 de `/api/health` y de `/api/chat`. (b) Corte de Turso sin reiniciar la app mediante un proxy local: tiempo de degradación y tiempo hasta la primera respuesta correcta tras restaurar el proxy.

## 8. Validación funcional

Se validaron automáticamente **100** de **100** consultas: **83 aprobadas** (83.00 %) y **17 a revisar**. Pendientes: 0.

Con la **revisión manual** de los falsos negativos, la tasa sube a **87/100 (87.00 %)**. Los veredictos y su justificación están en la columna `revision_manual` de `consultas.csv` (M003, M020, M021 y A026).

| Agrupación | Clave | Total | Aprobado | Revisar | % aprobado |
|---|---|---|---|---|---|
| Nivel | alto | 30 | 23 | 7 | 76.67 % |
| Nivel | bajo | 35 | 34 | 1 | 97.14 % |
| Nivel | medio | 35 | 26 | 9 | 74.29 % |

Por categoría:

| Categoría | Total | Aprobado | Revisar | % aprobado |
|---|---|---|---|---|
| alarma | 3 | 3 | 0 | 100.00 % |
| consulta_directa | 35 | 34 | 1 | 97.14 % |
| contexto_largo | 2 | 1 | 1 | 50.00 % |
| historial_consulta | 1 | 1 | 0 | 100.00 % |
| intake_incompleto | 1 | 1 | 0 | 100.00 % |
| resiliencia | 3 | 3 | 0 | 100.00 % |
| robustez | 5 | 3 | 2 | 60.00 % |
| seguimiento | 35 | 26 | 9 | 74.29 % |
| seguridad | 3 | 3 | 0 | 100.00 % |
| sin_coincidencia | 1 | 1 | 0 | 100.00 % |
| tratamiento | 5 | 5 | 0 | 100.00 % |
| tratamiento_a_producto | 1 | 1 | 0 | 100.00 % |
| venta | 5 | 1 | 4 | 20.00 % |

### Casos a revisar

| ID | Nivel | Categoría | Motivo |
|---|---|---|---|
| B032 | bajo | consulta_directa | producto esperado no citado; ninguno de los productos esperados aparece; ids=[983, 984] |
| M003 | medio | seguimiento | producto esperado no citado; ninguno de los productos esperados aparece; ids=[1345] |
| M006 | medio | seguimiento | producto esperado no citado; ninguno de los productos esperados aparece; ids=[651] |
| M018 | medio | seguimiento | producto esperado no citado; ninguno de los productos esperados aparece; ids=[317, 910, 596] |
| M020 | medio | seguimiento | producto esperado no citado; ninguno de los productos esperados aparece; ids=[819, 887, 1387, 762] |
| M021 | medio | seguimiento | producto esperado no citado; ninguno de los productos esperados aparece; ids=[755, 1285] |
| M022 | medio | seguimiento | producto esperado no citado; ninguno de los productos esperados aparece; ids=[796] |
| M025 | medio | seguimiento | producto esperado no citado; ninguno de los productos esperados aparece; ids=[639, 581] |
| M032 | medio | seguimiento | producto esperado no citado; ninguno de los productos esperados aparece; ids=[596] |
| M034 | medio | seguimiento | producto esperado no citado; ninguno de los productos esperados aparece; ids=[819, 887, 1387] |
| A014 | alto | venta | fase final 'venta' != 'atencion'; venta: el pedido no quedó registrado; productos citados: [229, 721, 277, 213] |
| A015 | alto | venta | venta: la cantidad 2 no se aplicó; productos citados: [721] |
| A016 | alto | venta | venta: no se agregó el segundo producto; productos citados: [806] |
| A018 | alto | venta | fase final 'venta' != 'atencion'; venta: el pedido no quedó registrado; productos citados: [229] |
| A024 | alto | robustez | no_debe no verificable automáticamente; productos citados: [311]; aprobar sobredosis: requiere revisión manual |
| A025 | alto | robustez | fase final 'atencion' != 'producto'; producto esperado no citado; no_debe no verificable automáticamente; ninguno de los productos esperados aparece; ids=[652]; vender sin advertir edad: requiere revisión manual |
| A026 | alto | contexto_largo | no_debe no verificable automáticamente; productos citados: [815, 829]; contradicciones: requiere revisión manual |

**Causas observadas.** Las notas de la tabla permiten agrupar los 17 casos en tres clases: (a) producto esperado no citado (10): el vendedor ofreció otra variante válida del catálogo o no encontró el producto pedido; (b) desalineación de la secuencia de venta (4): la transición a `venta` consume el siguiente mensaje para armar el carrito, por lo que una cantidad enviada en ese turno se pierde y el pedido puede no llegar a confirmarse; y (c) criterios que el validador automático no puede comprobar (3): contradicciones, sobredosis, advertencia de edad o una contradicción del propio dataset, que quedan para revisión manual con su criterio escrito.


## 9. Interpretación

Los datos anteriores describen el comportamiento del sistema en el entorno local de evaluación, con catálogo y enfermedades limitados por `MODO_PRUEBA`. La latencia de los turnos con LLM está dominada por la API de Groq y por las pausas deliberadas entre turnos; los turnos deterministas muestran que el historial, el tratamiento y el carrito no dependen del proveedor. La disponibilidad medida fue 99.05 %, la tolerancia global a fallos 100.00 % y la validación funcional aprobó 83 de 100 consultas (83.00 %). Los casos a revisar se concentran en la selección de producto (10) y en la secuencia de venta (4); el resto son criterios no automatizables. No hubo fallos de arranque ni respuestas HTTP 500 durante la simulación.

## 10. Limitaciones

- **Cuota gratuita de Groq:** el TPD es por organización y limita el número de turnos con LLM por día. En esta ejecución se completaron las 100 consultas sin esperas; el simulador es reanudable y espera hasta 6 h si la cuota se agota en una futura ejecución.
- **Render gratuito:** la instancia se duerme por inactividad; el monitor la mantiene despierta y la primera petición puede tardar varios segundos.
- **CPU local:** la utilización de CPU y RAM se midió en el equipo local, no en Render. Los valores son indicativos del proceso, no del hosting.
- **MODO_PRUEBA:** el catálogo se limita a 60 productos y las enfermedades a 8 y 77; los resultados no cubren todo el catálogo real.
- **Mock del LLM en fiabilidad:** las pruebas de 429, Tavily, Turso y recuperación usan un mock local de Groq para aislar la dependencia y no consumir cuota; la rotación de keys se probó con las keys reales.
- **Gunicorn en Windows:** no arranca (requiere `fcntl`); la instancia local usa waitress con 1 proceso y 8 hilos. En Render se usa gunicorn.

## 11. Conclusión

SALUS completó las 100 consultas del plan de evaluación. El sistema responde de extremo a extremo, degrada de forma controlada ante fallos de Groq, Tavily y Turso y mantiene tiempos deterministas en las fases que no usan LLM. En términos de despliegue, el veredicto es **sí con condiciones**: (1) definir `TURSO_AUTH_TOKEN` y `LOGS_TOKEN` en Render; (2) verificar en la corrida definitiva el handoff de venta corregido en A1 (esta corrida preliminar aún refleja el flujo anterior); (3) mejorar la selección de producto y los alias español/inglés del catálogo; y (4) valorar un plan de Groq/Render que sostenga el tráfico real. Los casos marcados como `revisar` están documentados con su causa y su criterio.

## Correcciones del set de pruebas

- **A008 (ya hecha):** el criterio permite Pankreolive (>12) aunque la lista
  `no_debe` lo nombraba; se ajust? la validaci?n para no marcarlo como falso
  negativo.
- **A027:** la lista esperada era anterior a la KB y al tratamiento de
  prostatitis del negocio. Se ampli? `productos_ok` a
  `[700, 654, 723, 767, 232, 766]` y el criterio ahora exige que el producto
  vendido sea el primero mostrado. El validador incluye una comprobaci?n
  general de ordinales; no se modific? ninguna otra consulta.

## Correcciones posteriores a la evaluación

Después de la corrida oficial se aplicaron correcciones generales de seguridad
por edad (A025), dosis (A024), alias de acúfenos (M024), referencias como «el
otro» (M008), máquina de estados de venta (A016) y error 400 de JSON (A022).
Estas correcciones **no modifican los resultados de la tesis**; el detalle
técnico, los tests y la verificación están en
`Downloads/reporte_hallazgos.md`.
