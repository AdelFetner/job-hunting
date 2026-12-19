STATUS: TEMPLATE — EDIT WITH YOUR OWN FACTS AND APPROVE BEFORE USING WITH send.py

# Application note template, English

Used by `scripts/send.py` when the posting is in English. `{company}` and `{role}` are filled by the sender. `{stack}` and `{themes}` are chosen from the posting by regex, with no model: see `apply-themes.md` for the triggers and selection rules.

**Before using `send.py` for real:** replace the example text below with facts backed by your own `profile.md` (every claim is gated by `scripts/factcheck.py`).

## standard

Hi {company} team,

I'm applying for the {role} role. I'm a Full Stack and AI developer from Buenos Aires, Argentina. I work mostly with {stack}.

Right now I manage agentic AI systems and own them end to end. The AI automations I built turned a manual review of 10 minutes and many steps into a single workflow, and cut request errors 3x.

{themes}

My CV is attached. Happy to talk whenever it works for you.

Alex Rivera
alex@example.com | alexrivera.example | linkedin.com/in/alexrivera

## short

Hi {company} team, I'm applying for the {role} role. I'm a Full Stack and AI developer in Buenos Aires, Argentina ({stack}). Right now I manage agentic AI systems and build AI automations, and {theme}. CV attached. Alex Rivera, alex@example.com

## generic

long: I also teach full-stack development and mentor students, I led the development of an MCP for an AI platform, and I won first place in technical competitions in 2024 and 2026.
short: I led the development of an MCP for an AI platform

## achievement

long: I also won first place in technical competitions in 2024 and 2026.

## theme: ai

long: I led the development of an MCP for an AI platform.
short: I led the development of an MCP for an AI platform

## theme: clients

long: I'm used to working directly with clients: I've run technical meetings to gather requirements, define scope and present progress.
short: I run technical meetings with clients to gather requirements

## theme: product

long: I built a multi-tenant user management platform from 0 to 1 for LATAM, with hundreds of locations and dozens of users at each, and I like owning a problem end to end.
short: I built a multi-tenant platform from 0 to 1 for LATAM

## theme: lead

long: I mentor students in a full-stack program, and I've led small development teams.
short: I have led small development teams

## theme: backend

long: On the backend I work with Node.js, NestJS and GraphQL, including bulk data import and export services on AWS S3.
short: I build Node.js and NestJS backends with GraphQL

## theme: frontend

long: On the frontend I build with React and Next.js, and I write the Node.js backends behind them.
short: I build React and Next.js frontends

## theme: cloud

long: I deploy on AWS (S3, ECS, ECR, RDS) and GCP (Cloud Run, Artifact Registry).
short: I deploy on AWS and GCP

## theme: teach

long: I teach full-stack development, mentor students, and give talks for developer communities.
short: I teach full-stack development and mentor students
