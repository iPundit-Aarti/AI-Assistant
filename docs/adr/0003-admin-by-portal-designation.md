# ADR 0003: Admin from the company portal's designation (pilot exception to AGENTS §2 rule 11)

- **Status**: Accepted by the developer on 2026-12-24 as a pilot exception. It changes security-critical sign-in (task 7.2), so it needs the senior engineer's review before merge.
- **Task**: pilot change on branch `feat/admin-by-designation`, recorded in `docs/PROGRESS.md`.

## Context

Lumen runs inside the company portal through the portal's server-side bridge (widget sign-in, `POST /api/widget/session`). The portal knows each employee's designation. The developer wants Directors, HR and Managers to be Lumen admins and everyone else (Employees, Trainees) to be normal users, with no manual upkeep.

AGENTS §2 rule 11 says roles never come from the widget's host token, and task 7.2 reads only `sub` and `name`. Admin is a bigger privilege than a role, so this is a deliberate exception.

Options considered: the login provider's group sync (the portal's bridge doesn't use it), a server-to-server role push API (new work for the portal team), and admins made by hand (they drift when the portal changes).

## Decision

- The host token may carry `designation` (a text, up to 100 characters).
- Each widget has **admin designations** (`behaviour.admin_designations`, at most 50), set by a Lumen admin on the Widget page. **An empty list turns the feature off.** Tokens can't add to the list.
- At each sign-in with a non-empty list and a `designation`:
  - designation in the list (exact match, case and extra spaces ignored): the person becomes an admin, marked `users.admin_by_designation = true` (migration 0026);
  - another designation: admin is taken away **only if** `admin_by_designation` is true. Admins made by hand (CLI, `false`) never change.
- A token without `designation` changes nothing.
- Every change is audited (`user.admin_by_designation`, `user.admin_removed_by_designation`) without the designation, which is personal data (AGENTS §2 rule 6).
- Reading access (principals) does not change, and a widget session still can't reach the admin portal (`/api/admin/*` needs a web sign-in). Through the bridge, admin unlocks only the chat's admin actions (`require_chat_admin`, e.g. adding chat files to sources).

## Consequences

- Anyone holding the widget's signing secret can sign a token that makes someone an admin. The secret must stay on the portal's server; rotate it if it may have leaked.
- The portal decides who is admin, and Lumen trusts its designation text. A typo or a renamed designation in the portal adds or removes admins at the next sign-in.
- The change takes effect only at sign-in, so a demoted person keeps admin until they next sign in through the portal (at most one widget session, 30 minutes, if the portal signs in for each question).
- After the pilot: either keep it with the senior engineer's approval and update AGENTS §2 rule 11, or replace it with a server-to-server role push API.
