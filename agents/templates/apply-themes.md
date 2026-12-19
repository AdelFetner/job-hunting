STATUS: TEMPLATE — EDITÁ SEGÚN TU STACK Y EXPERIENCIA

# Application note: qué se adapta a cada oferta

Lo usa `scripts/send.py` junto con `apply-en.md` / `apply-es.md`. **Sin modelo y sin gastar tokens:** el sender mira el texto de la oferta (`data/jd/<id>.txt`, ya bajado y limpiado por `jd.py`) solo con expresiones regulares. El texto de la oferta **nunca se copia** al mensaje: las regex solo eligen entre frases que aprobás vos acá. Una oferta que meta palabras para "dirigir" el mensaje, como mucho cambia qué frase aprobada sale.

Se adapta, además de `{company}` y `{role}`:

1. **La línea de stack** (`{stack}`): las tecnologías de la oferta que de verdad usás (vocabulario cerrado de abajo), en el orden de abajo, máximo 5. Con menos de 2 coincidencias, la lista por defecto.
2. **Hasta 2 frases de encaje** (`{themes}`), una por tema que la oferta pide. Cada frase debe ser un hecho respaldado por `profile.md`.

## Cómo se elige

Sobre el texto en minúsculas (título + cuerpo; la oferta puede venir en inglés o español, las regex cubren ambos):

- Puntaje de un tema = `3` si matchea en el título + `min(coincidencias en el cuerpo, 3)`.
- Califica con puntaje **>= 2**. Se toman los **2 mejores**; empate: el orden de la lista de abajo.
- **0 temas** → bloque `generic`. **1 tema** → esa frase más `achievement`. **2 temas** → solo esas dos.
- En `short`: la cláusula corta del mejor tema; sin tema, la de `generic`.
- Sin texto de la oferta (no se pudo bajar): `generic`.

## Temas (id :: regex)

El orden es la prioridad en empates. Las frases viven en `apply-en.md` y `apply-es.md`, bloques `## theme: <id>`.

```
ai :: \bai\b|artificial intelligence|\bllms?\b|\bagent(s|ic)?\b|\bmcp\b|\brag\b|generative|machine learning|\bgpt\b|prompt|inteligencia artificial|\bia\b
teach :: \bteach|instructor|educat|developer advocate|devrel|\bcommunity\b|enablement|docente|capacitaci
lead :: \blead\b|tech(nical)? lead|team lead|\bmentor|staff engineer|principal|leadership|liderazgo|\blider
backend :: node\.?js|\bnode\b|nest\.?js|back-?end|\bapis?\b|graphql|microservices?|server-side
cloud :: \baws\b|\bgcp\b|google cloud|\becs\b|cloud run|\bs3\b|\brds\b|cloud infrastructure|\bdevops\b
clients :: \bclients?\b|customer-facing|stakeholders?|forward deployed|solutions? engineer|requirements|consult(ing|ancy)|\bagency\b|nearshore|staff augmentation|clientes?\b|requerimientos
product :: from scratch|greenfield|\b0[ -]to[ -]1\b|zero[ -]to[ -]one|early[- ]stage|start-?up|\bmvp\b|product engineer|product-minded|multi-?tenant|\bsaas\b|desde cero|producto
frontend :: \breact\b(?!\s*native)|next\.?js|front-?end
```

## Vocabulario de stack (Nombre :: regex)

Dejá acá **solo** lo que `profile.md` registra como usado por vos. El orden es el de salida.

```
TypeScript :: typescript
JavaScript :: javascript
React :: \breact\b(?!\s*native)
Next.js :: next\.?js
Node.js :: node\.?js|\bnode\b
NestJS :: nest\.?js
GraphQL :: graphql
MongoDB :: mongo(db)?\b
Java :: \bjava\b(?!\s*script)
.NET :: \.net\b|\bdotnet\b
AWS :: \baws\b|amazon web services
GCP :: \bgcp\b|google cloud
```

Lista por defecto (cuando la oferta no da 2 coincidencias): `TypeScript, React, Next.js, Node.js and NestJS, on AWS and GCP` (ES: `TypeScript, React, Next.js, Node.js y NestJS, en AWS y GCP`).

## Qué NO hace

- No busca ni lee nada de la empresa fuera de la oferta.
- No cita ni parafrasea el texto de la oferta.
- No nombra una tecnología que no esté en tu vocabulario cerrado de `profile.md`.
- No genera frases nuevas. Agregar un tema o una frase es editar este archivo y las plantillas `apply-en.md` / `apply-es.md`.
