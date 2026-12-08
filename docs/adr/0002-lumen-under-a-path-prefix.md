# ADR 0002: Lumen under a path of another site (`/chatbot`)

- **Status**: Accepted by the developer on 2026-12-08. It changes how DESIGN §21 publishes Lumen, so it needs the senior engineer's confirmation.
- **Task**: pilot fixes before go-live (branch `fix/pilot-path-prefix`), recorded in `docs/PROGRESS.md`.

## Context

The pilot puts Lumen on the company portal. IT will not create a DNS name or certificate for Lumen. Instead, their reverse proxy publishes it under a path of the portal: `https://<portal>/chatbot` forwards to Lumen on the VM `iep-ai` (`192.168.1.170:443`).

The design assumes Lumen is at the root of its own name (`https://lumen.company.com/`). Under a path, three things broke:

1. **The widget** took Lumen's address from the origin of its script, so it called `https://<portal>/api/...` instead of `https://<portal>/chatbot/api/...`.
2. **The web app** (portal, agent console, chat screen) loaded its files from `/assets/...`, used routes `/portal`, `/chat`, `/agent`, and called `/api/...`. All of these are the portal's root, not Lumen, so the screen stayed blank.
3. **Sign-in with a login provider** redirected to `/login` and to the page the person came from, and set its flow cookie on `/api/auth/oidc`, all without the path.

Admins and agents have to use the portal address as well. The developer decided that every part of Lumen must work there, not only the widget.

## Decision

**Lumen's path comes from `server.public_url`.** `https://<portal>/chatbot` gives the base path `/chatbot` (`ServerSettings.base_path`); an address without a path gives "" and nothing changes. There is no separate setting, so the address people open and the path can't disagree.

**The API is still served from `/`.** The path is removed before a request reaches Lumen, either by the portal's proxy or by Lumen's own Caddy (`install.sh --path-prefix /chatbot` adds `uri strip_prefix /chatbot`). Addresses work with and without the path, so it does not matter whether IT's proxy removes it.

**Everything the browser sees starts with the base path:**

| Part | How |
|---|---|
| Web app files | Built with relative addresses (`./assets/...`, Vite `base: "./"`). `index.html` has `<base href="/" />`; the server replaces it with `<base href="{base path}/" />` on every page. |
| Web app routes and API calls | `frontend/app/src/basePath.ts` reads the `<base>`; the router gets it as `basepath`; the API client calls `<origin><base path>/api/...` (`setApiBase`, `apiUrl`). |
| Widget | Lumen's address is the script's URL without `/widget/<file>.js`, so the path is kept (`frontend/widget/src/base.ts`). |
| Embed code | Built from `public_url` (returned by `GET /api/assistant`), not from the address the admin happens to use. |
| Login provider | Redirects to `/login` and to `next`, and the flow cookie's path, start with the base path. The callback already used `public_url`. |

One build works at a site's root and under any path. Nothing is rebuilt per install.

## Options considered

1. **Widget only under the path; admins and agents use Lumen's own address** (direct IP, or a DNS name later). It needs less work, but staff would need to reach the VM directly, and IT wants one entry point. Rejected by the developer.
2. **A separate name for Lumen** (`chatbot.ipundit-solutions.com` with its own certificate), as DESIGN assumes. It is still possible later and needs no code change (`public_url` without a path). For now it is waiting on IT (public IP, ports, certificate).
3. **A separate `base_path` setting.** Rejected: it could disagree with `public_url`, and every link Lumen makes already starts from `public_url`.
4. **Building the frontend per path** (Vite `base: "/chatbot/"`). Rejected: one package must work for every customer's install (Lumen is self-hosted).
5. **Lumen serving its routes under the path itself** (FastAPI `root_path`). Rejected: the proxy or Caddy removing the path is simpler and keeps one set of routes.

## Consequences

- **Setup**: set `server.public_url` to the address people open, with the path. The installer writes it only on a first install, so on an existing install change it by hand. Run `install.sh` with `--path-prefix` so Caddy accepts the path. For a login provider, register `<public_url>/api/auth/oidc/callback`.
- **The portal's proxy must pass WebSocket upgrades** for `<path>/api/live` (live updates, handover, agent console).
- **The session cookie keeps path `/`**, so the browser also sends it to the rest of the portal site. The portal's proxy already sees all of Lumen's traffic, so this does not expose more. It can be narrowed to the base path later if needed.
- **Live updates** check the `Origin` against `public_url`'s host, which is the portal's host. This needs no change.
- **Tests**: `test_serve.py` (the `<base>` in pages), `test_oidc_units.py` (redirects and cookie path), `test_vm_install.py` (Caddyfile, refused prefixes), `frontend/app/src/basePath.test.ts`, `frontend/widget/src/base.test.ts`, `frontend/shared/src/api/client.test.ts` (API calls and quiet paths under a path).
- **Later work** that builds browser links (for example the out-of-hours email in 10.4, or other email links) must start from `public_url`, not from `/`.
