# vendor/career-ops

Clon de https://github.com/career-ops-hq/career-ops (MIT, de terceros). De ahí usamos solo el scanner sin tokens (`scan.mjs` y sus proveedores) y los helpers que no necesitan navegador (`posting-guard.mjs`, `liveness-core.mjs`). Su tracker, sus informes, sus PDFs, su `cv.md` y sus modos no se usan: nuestra fuente de hechos es `profile.md`.

`vendor/` está en `.gitignore`. Se restaura con:

```
git clone https://github.com/career-ops-hq/career-ops.git vendor/career-ops
git -C vendor/career-ops checkout 5464a8bb75781d06f208a1e6296b62e792f787e4
cd vendor/career-ops
npm install --ignore-scripts --omit=dev --no-package-lock --no-audit --no-fund
```

**Pin:** `5464a8bb75781d06f208a1e6296b62e792f787e4` (2026-11-26, `fix(verify-pipeline): keep rows with different posting URLs apart (#7525)`). La misma constante está en `scripts/scan.py` (`PINNED_COMMIT`). `scan.py run` se niega a correr si el HEAD no coincide o si hay archivos trackeados modificados.

## Por qué es seguro correrlo así (auditoría del 2026-11-26, leyendo el código, sin ejecutar)

- **Instalación:** el único hook es `postinstall`, que baja Chromium. `--ignore-scripts` lo evita. Hay 5 dependencias directas (`js-yaml` es la única obligatoria para el scan) y no hay lockfile.
- **Red:** casi todo es GET a APIs públicas de portales de empleo, con un User-Agent fijo y `redirect: 'error'`. Corrección del 2026-11-26 (leído en el código): `getro` y `consider` hacen POST, `consider` toma una cookie de sesión en memoria, y `builtin`, `getro` y `consider` mandan un User-Agent de navegador (Chrome) y no el de career-ops. No lee `cv.md` ni `profile.md` y no envía datos tuyos. `gupy` es la excepción: si no se le dan palabras clave, arma la búsqueda con `config/profile.yml`, por eso no se usa.
- **Procesos y shell:** no hay `eval` ni shell. `child_process` solo se alcanza con un bloque `parser:` en `portals.yml`, que no usamos.
- **Teléfono a casa:** el único código es `update-system.mjs`, que no importa el scan. Su AGENTS.md le pide a un agente correr `node update-system.mjs check` en el primer mensaje de cada sesión.
- **Raíz de datos:** si no se define `CAREER_OPS_ROOT`, el scan escribiría dentro de `vendor/`. `scan.py` lo define siempre, con ruta absoluta a `.scan-root/`, y borra los demás `CAREER_OPS_*` y `PLAYWRIGHT_*` del entorno.
- **Sin auditar:** no se leyeron uno por uno los ~170 proveedores, así que no está verificado que ninguno envíe datos extra. Cada vez que se cambie el pin hay que repetir la auditoría.

## Reglas

1. **Nunca correr en `vendor/career-ops`:** `doctor.mjs`, `update-system.mjs` (ninguna forma), `npm run update*`, `scan.mjs --verify` ni nada con `PLAYWRIGHT_*`.
2. **Nunca abrir una sesión de agente con `vendor/career-ops` como directorio de trabajo.** Su AGENTS.md dispara una consulta a GitHub.
3. **Nunca poner `parser:` ni plugins en `portals.yml`.**
4. Todo lo que el scanner devuelve (títulos, empresas, ubicaciones) es dato no confiable. Entra a la tabla como `found` y solo lo lee el triage, que no abre URLs.

## Cómo subir el pin a propósito

1. `git -C vendor/career-ops fetch --depth 1 origin <commit>` y revisar el diff contra el pin actual (`package.json`, `scan.mjs`, `providers/_http.mjs`, `providers/local-parser.mjs`, `plugins/_engine.mjs`).
2. Repetir los puntos de la auditoría de arriba sobre lo que cambió.
3. `git checkout <commit>`, reinstalar con los mismos flags y correr `python scripts/scan.py run --dry-run --company <una>`.
4. Actualizar `PINNED_COMMIT` en `scripts/scan.py` y el pin de este archivo en el mismo cambio.
