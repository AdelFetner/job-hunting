STATUS: TEMPLATE — EDIT WITH YOUR OWN FACTS AND APPROVE BEFORE USING WITH send.py

# Application note template, Spanish

Used by `scripts/send.py` when the posting is in Spanish, so the note itself stays in Spanish. `{company}` and `{role}` are filled by the sender. `{stack}` and `{themes}` are chosen from the posting by regex, with no model: see `apply-themes.md` for the triggers and selection rules.

**Before using `send.py` for real:** replace the example text below with facts backed by your own `profile.md` (every claim is gated by `scripts/factcheck.py`).

## standard

Hola, equipo de {company}:

Me postulo al puesto de {role}. Soy desarrollador Full Stack y de IA, de Buenos Aires, Argentina. Trabajo sobre todo con {stack}.

Hoy manejo sistemas agénticos de IA y soy responsable de ellos de punta a punta. Las automatizaciones con IA que armé convirtieron una revisión manual de 10 minutos y muchos pasos en un flujo único, y redujeron 3x los errores en los pedidos.

{themes}

Les dejo mi CV adjunto. Cuando quieran, charlamos.

Alex Rivera
alex@example.com | alexrivera.example | linkedin.com/in/alexrivera

## short

Hola, equipo de {company}. Me postulo al puesto de {role}. Soy desarrollador Full Stack y de IA en Buenos Aires, Argentina ({stack}). Hoy manejo sistemas agénticos de IA y armo automatizaciones con IA, y {theme}. Les dejo el CV. Alex Rivera, alex@example.com

## generic

long: También doy clases de Full Stack y mentoreo estudiantes, lideré el desarrollo de un MCP para una plataforma de IA y gané el primer puesto en competencias técnicas en 2024 y 2026.
short: lideré el desarrollo de un MCP para una plataforma de IA

## achievement

long: También gané el primer puesto en competencias técnicas en 2024 y 2026.

## theme: ai

long: Lideré el desarrollo de un MCP para una plataforma de IA.
short: lideré el desarrollo de un MCP para una plataforma de IA

## theme: clients

long: Estoy acostumbrado a trabajar directo con clientes: lideré reuniones técnicas para relevar requerimientos, definir alcances y presentar avances.
short: lidero reuniones técnicas con clientes para relevar requerimientos

## theme: product

long: Construí de 0 a 1 una plataforma multitenant de gestión de usuarios para LATAM, con cientos de ubicaciones y decenas de usuarios en cada una, y me gusta hacerme cargo de un problema de punta a punta.
short: construí de 0 a 1 una plataforma multitenant para LATAM

## theme: lead

long: Mentoreo estudiantes en una carrera de Full Stack y lideré equipos chicos de desarrollo.
short: lideré equipos chicos de desarrollo

## theme: backend

long: En backend trabajo con Node.js, NestJS y GraphQL, incluyendo servicios de importación y exportación masiva de datos sobre AWS S3.
short: construyo backends con Node.js, NestJS y GraphQL

## theme: frontend

long: En frontend construyo con React y Next.js, y escribo los backends en Node.js que los respaldan.
short: construyo frontends con React y Next.js

## theme: cloud

long: Despliego en AWS (S3, ECS, ECR, RDS) y GCP (Cloud Run, Artifact Registry).
short: despliego en AWS y GCP

## theme: teach

long: Doy clases de Full Stack, mentoreo estudiantes y doy charlas para comunidades de desarrolladores.
short: doy clases de Full Stack y mentoreo estudiantes
