# Criteria

What you are looking for. These rules are read by the scanner (through `portals.yml`), triage, the validators and the drafting agents.

**`unset` means there is no constraint.** Missing data never penalizes an opening, and no agent makes up a value for an `unset` key. Edit each key with your own preferences before running triage.

```
target_roles: Product and engineering. Full-stack, AI and roles weighted towards front-end or backend (examples: senior full-stack React, mid-level software engineer, backend)
seniority: any. Priority to mid-level and senior
remote: any
regions_allowed: global
timezone_overlap: unset
contract_types: any
comp_floor: 1000 USD per month
languages: English and Spanish
hard_dealbreakers: the posting states that office attendance is mandatory (fully on-site or relocation required) and allows no remote arrangement or travel agreement
soft_red_flags: unset
linkedin_premium: no
daily_validation_cap: 15
```

## How to read these rules

- **Remote:** a remote opening that is global or names no country counts the same as one for your country. A hybrid or on-site role is only a dealbreaker if the posting states it as a hard, mandatory requirement with no room for negotiation.
- **Regions:** global. An exclusion written in the posting ("US only", "citizenship required", "must reside in...") is handled by the validator as `Work auth: No sponsorship` with a verbatim quote, and triage lowers it to 2.5. A list of countries that doesn't include yours is not automatically treated as an exclusion (many agencies list the countries where they usually hire): it goes to review so the validator can look at it.
- **Contract:** any type (contractor, employee).
- **Salary floor:** a missing salary never breaks the floor. It only applies when the posting publishes a figure in the same currency and period below the minimum, with a verbatim quote.
- **Seniority:** any, with priority in the fit score as configured above.
- **LinkedIn Premium:** `yes` raises the connection note limit from 200 to 300 characters.
- **Daily validation cap:** 15 per day by default.
