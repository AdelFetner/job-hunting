# Ranking y tiers

Cómo se ordenan las ofertas de la Sheet, de la que más conviene a la que menos. Lo calcula `scripts/rank.py` (sin red y sin tokens) y escribe dos columnas: `tier` y `rank`.

**Qué es y qué no es.** Es una heurística transparente para poner primero lo que merece tu tiempo. **No es una probabilidad medida de que te contraten.** Ninguna postulación tiene respuesta todavía, así que los pesos y los cortes son provisorios (ver "Calibrar" abajo).

## Los tres criterios que pediste

Cada fila recibe tres puntajes de 0 a 1. Si algo no se puede juzgar con lo que hay en la fila, esa dimensión **se descarta** y los pesos se reescalan, igual que en el triage. Nunca se rellena con un valor medio.

| Dimensión | Peso | De dónde sale |
|---|---|---|
| **Fit** (match con tu perfil) | 0,55 | El puntaje del validador si la oferta ya fue leída. Si no, el del triage (que solo vio título, ubicación y a veces un fragmento) |
| **Chance** (que un humano la lea y pase a una segunda etapa) | 0,30 | Promedio de cuatro señales: frescura, apertura a Argentina o LatAm, nivel del título y, solo con validador, legitimidad |
| **Condiciones** (mejores que las demás) | 0,15 | Un sueldo mensual declarado contra el piso de 1000 USD. Hasta que corre un validador casi siempre se desconoce |

`rank = 100 x (0,55 fit + 0,30 chance + 0,15 condiciones) / (suma de los pesos de lo que se pudo juzgar)`

Las señales de **chance**:

| Señal | Valores |
|---|---|
| Frescura (`posted`) | hasta 3 días 1,0 · 7 días 0,85 · 14 días 0,65 · 30 días 0,4 · más viejo 0,2. Publicar hoy da ventaja: las primeras postulaciones se leen |
| Apertura | Argentina o LatAm nombrados 1,0 (menos competidores y explícitamente para vos) · worldwide 0,7 · remoto sin país 0,55 · presencial en otro lugar 0,2 · restricción escrita ("US only", "debés residir...") 0,1. **Una lista de países sin Argentina no cuenta como restricción** (tu decisión del 2026-11-27) |
| Nivel del título | senior, semi senior, ssr, lead, staff, mid 1,0 · sin nivel 0,7 · principal, director, head 0,5 (por encima) · junior, intern 0,2 |
| Legitimidad (solo validador) | High Confidence 1,0 · Proceed with Caution 0,6 · Suspicious 0,1 |

**Condiciones:** cifras en USD por mes (o por año, hora o semana convertidas). 3000 o más 1,0 · 2000 a 2999 0,8 · 1000 a 1999 0,55 · menos de 1000 0,1. Un sueldo ausente **nunca** penaliza (regla de `criteria.md`).

## Los nombres de los tiers

| Tier | Qué hacer | Condiciones para entrar |
|---|---|---|
| **top** | Postulación a mano, primero. Son las mejores | Solo con un **validador** que leyó la oferta. `rank` 92 o más, fit 4,3 o más, confianza no Low, legitimidad no Suspicious |
| **high** | Revisarlas pronto, en orden de `rank` | `rank` 88 o más. Una oferta que ningún validador leyó puede llegar a `high`, nunca a `top` |
| **mid** | Se postula si queda tiempo, o con ayuda | `rank` 74 o más |
| **low** | Se postula sola (envío automático, ver el diseño de auto-postulación) o último lugar | El resto con puntaje de fit |
| **ignore** | Nunca se postula | `status` `skipped` o `closed`, decisión del validador `Skip`, o `work_auth` `No sponsorship`. **No tienen `rank`**: el Panel las cuenta aparte. Una fila ya enviada o respondida conserva el tier que tenía |

Las filas sin triage (`found`) quedan sin tier ni rank: todavía nadie las miró.

**Por qué `top` exige validador:** el triage lee solo el título y da 5,0 con mucha facilidad. En la primera corrida 8 de 70 PASS dieron 5,0 sin haber leído el cuerpo de la oferta. Un `top` tiene que haber sido leído completo.

**Cómo se eligieron los cortes (2026-11-27).** Con los primeros cortes (72 y 58) el 77% de los PASS caía en `high`, y un tier con casi todo adentro no sirve para priorizar. Con 88 y 74, entre 70 PASS quedaron 20 `high`, 29 `mid` y 21 `low`. Es un reparto elegido a ojo sobre esos 70, no una medición.

## Cómo se usa

```
python scripts/rank.py compute            # escribe rank y tier en la tabla (la Sheet o el CSV)
python scripts/rank.py compute --dry-run  # solo cuenta, no escribe
python scripts/rank.py compute --explain <id>   # los componentes de una fila
python scripts/rank.py top --limit 20     # las mejores, en pantalla
python scripts/jobs.py list --sort rank --tier top,high --limit 20
```

Hay que volver a correr `rank.py compute` después de cada triage y de cada validación: el `rank` de una fila cambia cuando un validador la lee. En la Sheet, la pestaña **Panel** muestra las 25 mejores (tier top y high) siempre ordenadas, sin tocar nada, y la pestaña `jobs` queda ordenada por `rank` cuando se corre `restyle()` o `sortByRank()` desde el editor.

## Límites conocidos

- **No hay calibración.** Para saber si `rank` predice algo hay que comparar contra resultados reales (`replied`, `interview`, `rejected`). Con 0 respuestas no se puede. Cuando haya unas decenas, se compara y se ajustan las constantes de `rank.py`.
- **"Chance" son señales indirectas.** La frescura y la apertura se leen de la fila. No sé cuántos postulantes hay por oferta, ni si la oferta es un fantasma. El puntaje de "ghost job" que calcula Remote Rocketship no se guarda en la tabla, y no verifiqué que sea correcto.
- **El nivel sale de palabras del título.** Un título sin nivel vale 0,7 sin saber qué piden. No usa años de experiencia (no están en tu perfil y no se inventan).
- **Agencias y marketplaces** (Lemon.io, Jobsity, Wizdaa, Proxify) son intermediarios, no el empleador. Hoy no restan ni suman. Es un candidato a señal futura.
- **Las condiciones casi no pesan todavía** porque el sueldo se conoce recién con el validador, y muchas ofertas no lo publican.

## Primera medición (2026-11-27)

Antes de tener respuestas reales, lo único que se puede comparar es el triage contra el validador. De las primeras 15 ofertas validadas (ordenadas por `rank`), el validador puntuó entre 2.8 y 4.4. Cuatro pasaron de 4.0 en el validador y el juez las bajó todas debajo de 4.0 (3.7 a 3.9). Dos hallazgos:

- El `top` vacío es el resultado correcto con estas reglas, no un error: pide validador, juez y un puntaje de encaje alto, y hoy ningún caso reúne las tres.
- El triage da 5.0 con facilidad (8 de las 70 primeras PASS sin leer el cuerpo). Como el encaje pesa 55%, filas con ubicación dudosa quedan en `high`. Si la validación confirma que esas filas casi siempre caen, la salida es bajar su `chance` (hoy 0.35 por una ubicación que no nombra Argentina ni LATAM), no el peso del encaje.

## Calibrar

1. Cuando haya al menos 20 filas con resultado (`replied`, `interview`, `offer`, `rejected`), exportar la tabla y mirar si las filas con `rank` más alto respondieron más.
2. Si no, revisar primero la frescura y la apertura, que son las señales más fáciles de equivocar.
3. Mover los cortes de los tiers para que `top` y `high` tengan un tamaño que puedas atender (hoy, unas 15 validaciones por día).
