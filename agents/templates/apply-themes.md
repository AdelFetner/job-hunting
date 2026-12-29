STATUS: TEMPLATE — EDIT TO MATCH YOUR STACK AND EXPERIENCE

# Application note: what gets adapted to each posting

Used by `scripts/send.py` together with `apply-en.md` / `apply-es.md`. **No model and no tokens spent:** the sender looks at the posting text (`data/jd/<id>.txt`, already downloaded and cleaned by `jd.py`) with regular expressions only. The posting text is **never copied** into the message: the regexes only choose between sentences you approve here. A posting that plants words to "steer" the message can, at most, change which approved sentence goes out.

Besides `{company}` and `{role}`, this is what gets adapted:

1. **The stack line** (`{stack}`): the technologies in the posting that you really use (closed vocabulary below), in the order below, 5 at most. With fewer than 2 matches, the default list.
2. **Up to 2 fit sentences** (`{themes}`), one per theme the posting asks for. Each sentence must be a fact backed by `profile.md`.

## How the choice is made

On the lowercased text (title + body; the posting can be in English or Spanish, the regexes cover both):

- A theme's score = `3` if it matches in the title + `min(matches in the body, 3)`.
- It qualifies with a score **>= 2**. The **best 2** are taken; ties follow the order of the list below.
- **0 themes** → `generic` block. **1 theme** → that sentence plus `achievement`. **2 themes** → only those two.
- In `short`: the short clause of the best theme; with no theme, the `generic` one.
- With no posting text (it couldn't be downloaded): `generic`.

## Themes (id :: regex)

The order is the priority on ties. The sentences live in `apply-en.md` and `apply-es.md`, in `## theme: <id>` blocks.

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

## Stack vocabulary (Name :: regex)

Leave here **only** what `profile.md` records as used by you. The order is the output order.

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

Default list (when the posting doesn't give 2 matches): `TypeScript, React, Next.js, Node.js and NestJS, on AWS and GCP` (ES: `TypeScript, React, Next.js, Node.js y NestJS, en AWS y GCP`).

## What it does NOT do

- It doesn't look up or read anything about the company outside the posting.
- It doesn't quote or paraphrase the posting text.
- It doesn't name a technology that isn't in your closed vocabulary from `profile.md`.
- It doesn't generate new sentences. Adding a theme or a sentence means editing this file and the `apply-en.md` / `apply-es.md` templates.
