# 🎯 Job Hunting Pipeline

Embudo de búsqueda laboral diseñado para gastar pocos tokens: un scanner sin tokens descubre ofertas de portales públicos y ATS, agentes económicos las filtran (triage), un ranking determinista las ordena, agentes más capaces las validan contra tu `profile.md` y preparan borradores (CV, carta, LinkedIn, seguimientos), y opcionalmente un dashboard local de solo lectura + sender asistido sin modelo (`send.py`) ayudan a operar todo desde una Google Sheet o un CSV local.

**Regla no negociable:** ningún agente con modelo envía ni postula nada. Todo borrador queda en `STATUS: DRAFT, NOT APPROVED` hasta que lo revisás y aprobás vos. `jobs.py` bloquea pasar una fila a `approved`, `applied`, `replied`, `interview`, `offer`, `rejected` o `no-reply` si no corre con `JOBS_USER_CONFIRMED=1` desde tu propia terminal. El único programa que puede enviar formularios es `scripts/send.py` (sin modelo), solo para filas `mid`/`low` con triage PASS y solo cuando vos prendés `enabled = yes` en la pestaña `control` de la Sheet.

## Inicio rápido

### 1. Requisitos
- Python 3.11+
- Node.js 20+ (para el scanner `vendor/career-ops` y el dashboard Next.js)
- Opcional: Playwright (`pip install playwright && playwright install chromium`) solo si vas a usar `scripts/send.py`

### 2. Clonar el scanner (fijado y sin modificar)
`vendor/` está en `.gitignore`. Seguí exactamente estos comandos (ver [`VENDOR.md`](VENDOR.md) para el detalle de seguridad):

```bash
git clone https://github.com/career-ops-hq/career-ops.git vendor/career-ops
git -C vendor/career-ops checkout 5464a8bb75781d06f208a1e6296b62e792f787e4
cd vendor/career-ops
npm install --ignore-scripts --omit=dev --no-package-lock --no-audit --no-fund
cd ../..
```

Verificá el estado:
```bash
python scripts/scan.py status
```

### 3. Configurar tu perfil y criterios (quedan fuera de git)
```bash
cp profile.example.md profile.md   # editá con tus datos reales (gitignored)
cp voice.example.md voice.md       # opcional: reglas de tono para borradores (gitignored)
```
- Editá [`criteria.md`](criteria.md) con tus criterios (roles, piso salarial, modalidad, regiones).
- Editá [`portals.yml`](portals.yml) con tus filtros de títulos (`title_filter`) y empresas/portales que quieras escanear.
- Si vas a usar `send.py`, dejá tus PDFs en `cv/cv-en.pdf` y `cv/cv-es.pdf` (gitignored, ver [`cv/README.md`](cv/README.md)) y editá las plantillas en `agents/templates/apply-en.md`, `apply-es.md` y `apply-themes.md`.

### 4. Primera corrida (scanner + ranking, 0 tokens)
```bash
# Probar una empresa en seco sin escribir nada
python scripts/scan.py run --dry-run --company Vercel

# Correr el scanner completo (escribe data/leads/<fecha>-scan.jsonl)
python scripts/scan.py run

# Cargar ofertas sin duplicados (en jobs/jobs.csv por defecto, o en la Google Sheet si está configurada)
python scripts/jobs.py ingest data/leads/<fecha>-scan.jsonl

# Armar una tanda de hasta 40 ofertas para triage
python scripts/batch.py triage-batch --limit 40
```

## Flujo completo

| Etapa | Quién | Qué hace | Costo |
|---|---|---|---|
| 0. Descubrir | `scripts/scan.py` (usa `vendor/career-ops/scan.mjs`) | Lee APIs públicas (Greenhouse, Ashby, Lever, Teamtailor, Eightfold, Get on Board, HN, Himalayas, Jobicy, a16z speedrun, Wellfound...), filtra por título y antigüedad, deduplica | 0 tokens |
| 1. Huecos | agente `scout` (`agents/scout.md`) | Opcional: cubre fuentes fuera del scanner. Tope: 12 búsquedas y 10 lecturas | bajo |
| 2. Cargar | `scripts/jobs.py ingest` | Inserta filas `found` sin duplicados | 0 |
| 3. Triage | agente `triage` (`agents/triage.md`) | Evalúa título, empresa, ubicación y snippet contra `criteria.md`. Nunca abre URLs | bajo |
| 3b. Ordenar | `scripts/rank.py compute` | Calcula `rank` (0 a 100) y `tier` (`top`, `high`, `mid`, `low`, `ignore`): encaje 55%, chance 30%, condiciones 15%. Ver [`RANKING.md`](RANKING.md) | 0 |
| 4. Validar | agente `validator` (`agents/validator.md`) | Solo PASS. Descarga JD con `scripts/jd.py`, arma informe A–G y puntaje 1–5 en `drafts/<id>/report.md` | medio |
| 5. Revisar | `antagonist`, `factcheck`, `judge` | Solo puntaje ≥ 4.0. Buscan falsos "encaja" y datos no respaldados por `profile.md` | medio |
| 6. Redactar | `cv`, `cover`, `linkedin` | Solo los que el juez deja en `KEEP`. Deben pasar `scripts/factcheck.py` | medio |
| 7. Decidir | vos | Revisás, aprobás y mandás a mano (o `send.py --assist` en `mid`/`low`) | 0 |
| 8. Seguir | `scripts/jobs.py followups` + `followup` | Borradores de seguimiento (7 y 14 días), nunca marca nada como enviado | bajo |

El detalle completo de comandos y olas de agentes está en [`agents/README.md`](agents/README.md).

## Tabla local vs. Google Sheet compartida

Por defecto, `scripts/jobs.py` guarda todo localmente en `jobs/jobs.csv` (ignorado por git; ver columnas en [`jobs/jobs.example.csv`](jobs/jobs.example.csv)).

Si querés usar Google Sheets como backend compartido (necesario también para el sender y el dashboard):
1. Creá una Google Sheet nueva, abrí **Extensiones → Apps Script** y pegá [`apps-script/Code.gs`](apps-script/Code.gs).
2. Ejecutá `setup()` una vez (crea la pestaña `jobs` y loguea los tokens una sola vez). Opcional: pegá `Format.gs` y `FormatStyle.gs` y corré `restyle()` para dar formato y crear la pestaña `Panel`.
3. Publicá como **Aplicación web** (*Ejecutar como: Yo*, *Quién tiene acceso: Cualquiera*) y copiá la URL `/exec`.
4. Guardá `~/.job-hunting/jobs.json` (fuera del repo):
   ```json
   {
     "url": "https://script.google.com/macros/s/.../exec",
     "token": "<TOKEN_PC>",
     "sheetUrl": "https://docs.google.com/spreadsheets/d/.../edit"
   }
   ```
5. Si querés usar `scripts/send.py`, corré `setupSender()` en Apps Script y guardá `~/.job-hunting/sender.json` con `url` y `TOKEN_SENDER`. El envío arranca apagado (`enabled = no` en la pestaña `control`).

## Envío asistido (`scripts/send.py`, opcional)

`send.py` no usa modelos: completa formularios de Greenhouse y Ashby usando únicamente los datos de tu `profile.md`, respuestas guardadas en `answers` y tus plantillas en `agents/templates/apply-*.md`.
- `python scripts/send.py status` — muestra si el envío está prendido, ventana horaria, casos en `queue`, breaker y hosts pausados.
- `python scripts/send.py tick --dry-run` / `one <id> --dry-run` — abre la oferta y muestra el plan sin reclamar ni enviar.
- `python scripts/send.py one <id> --assist` — abre Chromium con el formulario completo y una barra superior aislada; revisás, apretás Submit vos mismo y confirmás en la barra si salió o no.

## Dashboard local de operaciones (`dashboard/`)

App Next.js de solo lectura en `http://127.0.0.1:4310` para ver estado del envío, casos en `queue`, progreso de olas (`scripts/events.py`), embudo y mejores ofertas:

```bash
cd dashboard
npm install
npm run build
npm start
```

Más detalles en [`dashboard/README.md`](dashboard/README.md).

## Estructura del repositorio

| Ruta | Qué contiene |
|---|---|
| [`criteria.md`](criteria.md) | Tus criterios de búsqueda (`unset` = sin restricción) |
| [`portals.yml`](portals.yml) | Fuentes públicas y filtros de título para el scanner |
| [`RANKING.md`](RANKING.md) | Fórmula de `rank` y definición de tiers |
| [`SOURCES.md`](SOURCES.md) | Investigación y reglas de términos de uso de cada fuente |
| [`VENDOR.md`](VENDOR.md) | Pin y reglas de seguridad para `vendor/career-ops` |
| [`profile.example.md`](profile.example.md) | Plantilla de perfil (copiar a `profile.md`) |
| [`voice.example.md`](voice.example.md) | Plantilla de tono de escritura (copiar a `voice.md`) |
| `agents/` | Prompts de cada agente, `_rules.md`, `APPROVAL.md` y plantillas |
| `scripts/` | `scan.py`, `jobs.py`, `batch.py`, `rank.py`, `jd.py`, `factcheck.py`, `clip.py`, `events.py`, `send*.py` y `tests/` |
| `apps-script/` | `Code.gs`, `Format.gs`, `FormatStyle.gs` para Google Sheets |
| `dashboard/` | Dashboard Next.js local de solo lectura |

## Pruebas

```bash
# Suite de Python (sin red)
python -m unittest discover -s scripts/tests -p "test_*.py"

# Suite del dashboard
cd dashboard && npm test && npm run typecheck
```
