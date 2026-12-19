# Fuentes de ofertas: investigación del 2026-11-26

**Actualización:** con criterio global, una oferta no necesita mencionar Argentina ni LatAm. Un híbrido o presencial en tu país además suma. Las cifras de Argentina de abajo son un subconjunto útil, no el filtro. Lo que cambia: las fuentes remotas globales valen más (RemoteOK, We Work Remotely, Jobicy sin filtro de país, Himalayas completo), y las locales pasan a ser un plus.

Cuatro investigadores abrieron las fuentes de verdad (no repiten lo que dice cada sitio). Dos limitaciones: su lector no es el scanner, y varias cifras salen de fragmentos de buscador y no de la página (se marcan). Mercado Libre, Computrabajo AR, Indeed y Startups Argentina le dieron 403 o 429 al lector, así que no se pudieron leer directo. **Mercado Libre sí lo lee el scanner** (ver corridas de prueba).

**Regla que decide todo:** que un robots.txt lo permita no alcanza. Si los términos del sitio prohíben leerlo con un programa, el scanner no lo lee.

## 1. Lo que NO se puede leer automáticamente (cita textual)

| Fuente | Qué dicen sus reglas | Qué hacer |
|---|---|---|
| **LinkedIn** | robots.txt: "The use of robots or other automated means to access LinkedIn without the express permission of LinkedIn is strictly prohibited." User Agreement 8.2.2 prohíbe "scripts, robots ... (such as crawlers, browser plugins and add-ons ...)". No hay API de lectura para individuos (la de empleos es solo para socios y está cerrada a nuevos). | Solo alertas por mail (ver sección 5). Nunca pedirle a un programa que abra los links de LinkedIn. |
| **Remote Rocketship** | robots.txt lo permite, pero Términos 5: "Scraping the Platform, running automated browser sessions, or performing request bursts that mimic scraping is prohibited." Su API paga sí está permitida. | Alertas por mail o API paga (ver sección 4). Navegarlo a mano es libre. |
| **Y Combinator Work at a Startup** | Términos de YC: "you will not engage in or use any data mining, robots, scraping". Las páginas públicas se cortan a las 20 ofertas y piden crear perfil. De 20 ofertas remotas de ingeniería leídas, ninguna aceptaba LatAm. | No vale la pena. Mejor seguir a cada empresa YC en su propio Ashby o Greenhouse. |
| **Bumeran** | Términos 1.5.1: prohíben "cualquier máquina, software, herramienta, agente u otro mecanismo para navegar o buscar" fuera de sus buscadores. ZonaJobs comparte plataforma (términos sin leer, se asume igual). | Solo alertas por mail. |
| **Indeed** | robots.txt: `Disallow: /viewjob`, `/rc/`. | Solo alertas por mail. |
| **Startups Argentina** | robots.txt permite a un agente genérico pero prohíbe a ClaudeBot, anthropic-ai y Claude-Web. Tiene su propio conector MCP. | No lo escaneo yo. Si querés usarlo, conectalo vos a tu cuenta de Claude o ChatGPT. Qué es exactamente "Para vos" no se pudo ver (429). |

## 2. Se pueden prender solo con configuración (ya existen en el scanner)

| Fuente | Qué da | Verificado | Pendiente de probar |
|---|---|---|---|
| **Jobicy** con `geo: argentina` y otra con `geo: latam` | Remoto, filtro de país del lado del servidor | En las primeras 50 de LatAm, al menos 3 roles de ingeniería para Argentina (Oowlish, BigID) con fechas del 25 y 26 de nov | Términos sin leer. Pide como mucho una pasada por hora |
| **a16z speedrun talent** | Startups de a16z y SF, API pública sin clave | 22.783 roles. `q=argentina`: 11. `q=latam`: 90. Ingeniería remota con IA: 98 | El filtro de país no está documentado localmente |
| **Wellfound** (roles + remoto) | Startups, con sueldo y equity | 814 resultados remotos de full-stack. De 13 leídos, 6 "Remote only, Everywhere" | Términos completos sin leer. Hay publicaciones de hace 4 y 10 años: exigir antigüedad máxima. Puede generar cientos de pedidos por corrida |
| **Get on Board**: sumar `machine-learning-ai` y subir `max_pages` | Hoy `programming` con 3 páginas se corta a 300 filas sin avisar y deja afuera los roles de IA | API de Argentina: 15 resultados para "full stack" y 40 para "engineer", 7 de 15 con USD por mes (1.200 a 6.000) | Un puesto remoto aparece solo como `Remote`, sin los países |
| **Mercado Libre** (Eightfold, `mercadolibre.eightfold.ai`) | Mayor empleador tech de Argentina, con roles remotos e híbridos | Una oferta abierta ("Software Engineer Backend", Buenos Aires, híbrido, sin sueldo) | Probado con el scanner |
| **Despegar** (Lever), **Okta/Auth0** y **InvGate** (Greenhouse), **Canals** y **Atomic Invest** (Ashby) | Empresas con roles remotos o en Buenos Aires | APIs respondieron. Canals y Atomic Invest aceptan remoto Argentina explícito | Cantidad de roles útiles |
| **Naranja X, Belo, Ripio** (Teamtailor), **Ualá** (HiBob), **Grupo Fyo** (HiringRoom, Rosario) | Fintech y empresas de la provincia | RSS con 8, 6 y 3 ofertas. Fyo: 8 vacantes, incluye "Forward Deployed Engineer" y "Agent Engineer IA" en Rosario | El host `.na.teamtailor.com` puede no autodetectarse. HiBob pide un encabezado que el scanner manda |
| **Remotive** | 3 o 4 de 16 abiertas a LatAm | Término de uso: "no repostear" | Poco volumen |

**Mejor no prender:** Working Nomads (casi todo recruiters), Torre (retirado: la API devuelve 400), Gupy (solo Brasil y lee `profile.yml` si no se le dan palabras), Manfred (España), Welcome to the Jungle (Europa). Con el criterio global quedaron **prendidas** RemoteOK y We Work Remotely: tienen poco volumen de ingeniería, pero son gratis y una oferta sin país escrito cuenta.

## 3. Necesitan un parser local (hoy `VENDOR.md` regla 3 lo prohíbe)

| Fuente | Por qué | Qué trae |
|---|---|---|
| **Himalayas por búsqueda** | El proveedor actual tiene `limit=20` fijo y se corta en 30 páginas, o sea **600 de 116.707 ofertas (0,5%)**. No puede usar el filtro de país de la API | Con `q=full stack&country=Argentina` hay 286 resultados, unas 9 de 20 muestreadas son explícitas para LatAm o Argentina. Cuidado: varias son agencias (Lemon.io, Jobsity, G2i) |
| **Selenios** (plataforma de unos 55 empleadores argentinos: Pomelo, Kavak, Mendel...) | Sin proveedor. Su `llms.txt` invita a agentes | Un solo parser cubriría todos |
| **PyAr** (`python.org.ar/trabajo/rss/`) | RSS de la comunidad Python Argentina | 9 ofertas: backend Python remoto en USD, "Agentic Python Engineer" |
| **Get on Board con `country_code=AR`** | El proveedor lee categorías, no la búsqueda por país | Mejor filtro de Argentina |
| **StartupJobs.ar** | Sin proveedor | 104 ofertas, 5 de ingeniería de las primeras 20, casi todas Buenos Aires |
| **Remotery, DailyRemote** (páginas de Argentina) | Sin proveedor, términos sin leer | 62 y 116 ofertas de full-stack para Argentina |

**Riesgo del parser local (leído en el código):** el script corre sin sandbox, con red y archivos completos, y **hereda todo el entorno**. `scan.py` solo borra las variables `CAREER_OPS_*` y `PLAYWRIGHT_*`. Si se habilita, hay que escribir los scripts propios, auditarlos, y hacer que `scan.py` limpie el entorno completo antes de correrlos.

## 4. Remote Rocketship

- Agrega ofertas de las páginas de empleo de más de 100.000 empresas. **Cada oferta lleva al ATS original** (Ashby, Greenhouse, Workday, Eightfold), sin muro propio. Dice que cerca de un tercio no está en LinkedIn (para Argentina, 43% de la semana).
- **Argentina, remoto (sus conteos):** 4.988 ofertas en total, 526 nuevas esta semana. Por rol: software engineer 685, full-stack 323 (42 nuevas), front-end 50, AI engineer 79 (11 nuevas). Ojo: la página general de Argentina mezcla marketing y ventas; usar `/country/argentina/jobs/<rol>/`.
- **Precio:** $29 al mes, $59 por 3 meses, $99 al año. Mismo contenido en todos los planes. Alertas por mail cada hora o cada día, y API (500 pedidos o 3.000 ofertas por día, 50 por pedido, `locationFilters` acepta Argentina).
- **Ruta correcta:** usarlo como descubrimiento. Alertas pagas por mail, o la API con un llamado al día, y guardar **solo la URL del ATS original**. Después los proveedores de Ashby, Greenhouse y Eightfold ya existentes leen el texto real. Sus términos limitan el caché a 24 horas y prohíben el archivo histórico masivo. No está verificado si guardar títulos y URLs cuenta como archivo, por eso guardar solo la URL.
- Duplicados: se vieron repetidos (misma oferta en dos portales de Workday). El embudo deduplica por URL del ATS.

### Lectura opcional por browser relay (`scripts/relay/rrs.mjs`)

**Advertencia:** sus términos (sección 5) prohíben "running automated browser sessions". El script `scripts/relay/rrs.mjs` es opcional y no forma parte del scanner auditado; si decidís usarlo contra páginas públicas desde tu propio navegador, asumís ese riesgo. Por eso está acotado a volumen bajo:

**El método** (`scripts/relay/rrs.mjs`, no forma parte del scanner auditado):

- Solo páginas **públicas**: sin login, sin API, sin claves, sin funciones pagas.
- **Topes por corrida:** 10 páginas de listado (hoy 7, de 20 ofertas cada una, ordenadas por fecha) y 40 páginas de oferta. Pausas al azar de 2,5 a 6 segundos entre páginas.
- **Se frena** al primer síntoma de bloqueo (captcha, "too many requests", "access denied") y lo informa.
- Deja la pestaña en la URL en la que la encontró.
- **Qué guarda:** solo lo que el embudo necesita. La `url` del lead es el **link del empleador** (la oferta original en Ashby, Greenhouse, Workday, etc.), así el texto real lo lee después `jd.py` desde el empleador y nunca desde Remote Rocketship. Nada se archiva en masa.
- **El fragmento** (máx. 600 caracteres) lleva sueldo si lo hay, si no está en LinkedIn, el puntaje de "ghost job" que calcula el sitio, cuándo la vio por primera vez y, si la página lo marca, una nota de riesgo de la empresa (por ejemplo "parked domain" en Stayd). Se le sacan URLs, mails, teléfonos y frases que den órdenes a una IA.
- Los listados que lee hoy: Argentina (full-stack, front-end, AI engineer, software engineer) y globales (software engineer, AI engineer, node.js). Se editan en `DEFAULT_QUERIES`.
- **Salida:** `data/leads/<fecha>-rrs.jsonl`, que se carga con `jobs.py ingest` igual que el del scanner. El `source` es `agent:other:remoterocketship`.

**Qué se midió la primera vez (2026-11-27):** 140 ofertas listadas, 90 candidatas por el título de la URL, 40 leídas, **40 con link del empleador**, 0 bloqueos. Hosts de destino: Greenhouse 6, Ashby 4, Workable 4, Join 3, Workday 3, Teamtailor 2, Recruitee 2. Una oferta (Stayd) traía una nota de riesgo del propio sitio.

**Límites conocidos:** con 40 páginas por corrida se leen unas 40 de 90 candidatas; el resto queda para otra corrida o para subir el tope. El filtro por URL es grueso (la validación real es el triage). El sitio calcula el "ghost score" por su cuenta; no lo verifiqué. Dos fragmentos perdieron frases por el filtro de instrucciones, probablemente falsos positivos como "AI assistant" dentro de una descripción legítima.

**Qué haría falta para volver al camino sin riesgo:** pagar el plan ($29 al mes) y usar sus alertas por mail o su API con un llamado diario. Ya está medido en la sección anterior.

## 5. LinkedIn: rutina dentro de las reglas

El importador de career-ops **no entra a LinkedIn**: lee los mails de alerta guardados como `.eml`, `.txt` o `.mbox` (sin login ni Gmail) y guarda cada oferta como `linkedin.com/jobs/view/<id>`. Guarda solo el título y el link. **Nunca hay que dejar que un script abra ese link.** Hay que resolver cada fila a la oferta en el ATS de la empresa, o puntuarla desde ahí.

Seis alertas de LinkedIn (máximo 20 por cuenta, Premium no lo cambia), por **mail y diaria**, con notificaciones push apagadas:

1. `("full stack" OR fullstack) AND (React OR "Next.js" OR TypeScript OR Node)`: Argentina, remoto, nivel Mid-Senior y Associate.
2. `(frontend OR "front end" OR "front-end") AND (React OR "Next.js") AND TypeScript`: Argentina, remoto.
3. `("AI engineer" OR LLM OR "AI agents" OR MCP OR "AI automation") AND (TypeScript OR Node OR Python)`: Argentina, remoto.
4. `(NestJS OR GraphQL OR "Node.js") AND (AWS OR GCP) AND (senior OR staff OR lead)`: Argentina, remoto.
5. `("Latin America" OR LATAM OR Americas) AND (engineer OR developer) AND (React OR Node)`: Argentina, remoto al 100%.
6. `("founding engineer" OR "product engineer" OR "full stack") AND (startup OR seed OR "Series A")`: San Francisco Bay Area, remoto (muchas serán solo para EE. UU.).

**Las alertas las creás a mano.** LinkedIn también prohíbe automatizar actividad con "browser plug-ins, or browser extensions". No está verificado si el mail de alerta lleva la descripción del puesto ni si Premium permite guardar sus filtros en una alerta.

## 6. Hacker News

Hoy se lee solo el hilo "Who is hiring". Faltan los hilos mensuales **"Freelancer? Seeking freelancer?"** (hay de oct, sept y nov 2026), que encajan con "cualquier tipo de relación". El hilo "Who wants to be hired?" (665 comentarios en nov) es un canal de salida: publicar tu perfil a mano. Cuántas ofertas son remotas o aceptan Argentina no está verificado.

## 7. Cosas sin leer ni verificar

Términos de Wellfound (completo), Jobicy, WWR, Remotive, Working Nomads, Remotery, DailyRemote, Kickstart y Hidden Jobs. Cantidad de remotos y de Argentina en los tableros de VC de Getro (Accel, Index) y de Sequoia (Consider), que solo mostraron cáscara de JavaScript. Matchar y Platanus (solo JavaScript). Rappi y Globant (sin ATS identificado). Computrabajo Argentina e Indeed (403). Lo que dice "Para vos" en Startups Argentina.

## Corridas de prueba del 2026-11-27 (todas en seco, no escriben nada)

Cada fuente nueva se probó sola con `scan.py run --dry-run --company <nombre>`. "Pasan" = ofertas que sobreviven al filtro de títulos y de antigüedad y no estaban ya en el historial. Todas respondieron sin error.

| Fuente | Encontradas | Pasan | Nota |
|---|---|---|---|
| Wellfound | 1.313 | 466 | **Lectura parcial.** Es casi la mitad del volumen nuevo |
| a16z speedrun talent | 500 | 193 | **Lectura parcial** (tope de 10 páginas) |
| Jobicy | 1.558 | 158 | Muchas dicen "USA" o "Canada" en la ubicación: son restricciones de país que el validador evalúa |
| Mercado Libre (Eightfold) | 752 | 69 | **Anda en el scanner**, aunque al investigador le dio 403 |
| Okta | 361 | 52 | Cuántas son de Argentina no está medido |
| Himalayas | 1.000 | 44 | **Parcial**: 1.000 de 116.707. Es el tope de 50 páginas |
| Get on Board | 340 | 15 | Con `machine-learning-ai` agregado; 86 ya estaban en el historial |
| Remote.com + RemoteOK + We Work Remotely | 245 | 18 | Con `--company Remote` se probaron las tres juntas |
| Vercel | 86 | 6 | |
| Canals | 20 | 6 | Incluye roles remotos de Argentina |
| Remotive | 16 | 4 | |
| Naranja X | 8 | 2 | |
| Atomic Invest, Grupo Fyo | 13 y 7 | 1 y 1 | |
| PostHog, Despegar, InvGate, Belo, Ripio, Ualá | 9, 103, 10, 6, 3 y 7 | 0 | Sin ofertas de ingeniería que pasen el filtro hoy |

**Total:** unas 1.000 ofertas nuevas, además de las 234 de la primera corrida. Es mucho para triage manual, pero el triage lee solo título, empresa, ubicación y un fragmento, y los validadores quedan acotados a 15 por día.

**Para decidir:** Wellfound y a16z traen casi dos tercios del volumen y ambos se leen parciales. Si el triage los encuentra ruidosos, se acota Wellfound a `full-stack-engineer` y se baja a un par de páginas. No lo recorté todavía porque no sé cuántas de esas 466 son buenas.

## Orden propuesto (actualizado)

1. Configurar las fuentes de la sección 2 en `portals.yml` y probar con `scan.py run --dry-run`.
2. Opcional: habilitar parsers locales auditados (Himalayas por búsqueda, Selenios, PyAr, Get on Board AR) limpiando el entorno antes de correrlos.
3. Opcional: usar alertas o API de Remote Rocketship.
4. Crear las alertas de LinkedIn a mano.
5. A mano o con el scout, sin scanner: Y Combinator, Bumeran, ZonaJobs, Indeed y Startups Argentina (este último por su propio MCP).
