# Criteria

Lo que buscás. Las reglas las leen el scanner (vía `portals.yml`), el triage, los validadores y los redactores.

**`unset` significa que no hay restricción.** Un dato que falta nunca penaliza una oferta, y ningún agente inventa un valor para una clave `unset`. Editá cada clave con tus propias preferencias antes de correr el triage.

```
target_roles: Producto e ingeniería. Full-stack, IA y roles con peso en front-end o backend (ejemplos: senior full-stack React, software engineer Ssr, backend)
seniority: any. Prioridad a semi senior y senior
remote: any
regions_allowed: global
timezone_overlap: unset
contract_types: any
comp_floor: 1000 USD per month
languages: inglés y español
hard_dealbreakers: la oferta aclara que la presencia en oficina es obligatoria (presencial fijo o mudanza exigida) y no admite ninguna modalidad remota ni un acuerdo de viajes
soft_red_flags: unset
linkedin_premium: no
daily_validation_cap: 15
```

## Cómo se leen estas reglas

- **Remoto:** una oferta remota global o sin país aclarado cuenta igual que una para tu país. Un puesto híbrido o presencial solo es dealbreaker si la oferta lo declara como requisito duro obligatorio sin posibilidad de negociación.
- **Regiones:** global. Una exclusión escrita por la oferta ("US only", "citizenship required", "must reside in...") la maneja el validador como `Work auth: No sponsorship` con cita textual, y el triage la baja a 2.5. Una lista de países que no incluye el tuyo no se toma automáticamente como exclusión (muchas agencias listan países donde suelen contratar): pasa a revisión para que el validador la mire.
- **Contrato:** cualquier tipo (contractor, relación de dependencia).
- **Piso salarial:** un salario ausente nunca rompe el piso. Solo se aplica cuando la oferta publica una cifra en la misma moneda y período por debajo del mínimo, con cita textual.
- **Seniority:** cualquiera, con prioridad en puntaje de ajuste según lo configurado arriba.
- **LinkedIn Premium:** `yes` sube el límite de la nota de conexión de 200 a 300 caracteres.
- **Tope diario de validaciones:** por defecto 15 por día.
