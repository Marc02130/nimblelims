# NimbleLIMS frontend

React 18 and TypeScript UI for NimbleLIMS. Material UI for components, React Router v6 for routes, Formik and Yup for forms, Axios for the API. The production image builds with Node 18 and serves the build through Nginx (`frontend/Dockerfile`).

What the screens are for is summarized in the [root README](../README.md). The page and component list that used to live here is in [`.docs/internal/design/surface-from-readmes.md`](../.docs/internal/design/surface-from-readmes.md). The sidebar map is [manuals/navigation.md](../manuals/navigation.md).

## License

MIT. See [LICENSE](../LICENSE).

Copyright (c) 2025 Marc Breneiser

## What you can open

Authenticated routes are declared in `src/App.tsx`. The lab path:

| Path | Screen |
|------|--------|
| `/receive` | Scan vessels and receive a sample. `/accessioning` redirects here. |
| `/asked-for` | Record a requested analysis for samples already received. |
| `/work-orders` | Routed work. Start runs the first process. |
| `/samples`, `/tests`, `/containers`, `/batches`, `/results` | Sample, test, container, batch, and result lists. |
| `/experiments`, `/experiments/templates`, `/experiments/processes` | Experiments, templates, and ELN processes. `experiment:manage`. |
| `/runs` | LimsRuns, including dose-response review on a run. |
| `/admin/schema/tables` (and columns, relations, layouts, privileges) | Schema. `/admin/custom-fields` redirects to Schema tables. |
| `/admin/lists`, `/admin/units`, `/admin/users`, `/admin/roles` | Lists, units, users, and roles. |

Lists, list entries, and units are not Schema tables. Entry columns for an experiment template are created on the template, not as sample custom fields.

The sign-in page posts to the API. The SPA session is an httpOnly `nimble_access` cookie. Mutating requests send the `nimble_csrf` cookie value in `X-CSRF-Token`. The access token is not stored in `localStorage`.

The sidebar is the navigation for signed-in users. Items follow the caller's permissions. Collapsed state is stored in `localStorage`.

## Run with Compose

From the repo root (see the [root README](../README.md)):

```bash
docker compose up -d --build
```

The site is http://localhost:3000. Nginx proxies `/api/` to the backend (`frontend/nginx.conf`).

## Run on the host

The API should already be on port 8000.

```bash
cd frontend
npm install
REACT_APP_API_URL=http://localhost:8000 npm start
```

`src/services/apiService.ts` uses `REACT_APP_API_URL` when it is set, and `/api` otherwise. `/api` works behind the container's Nginx. The dev server does not proxy `/api` (there is no `proxy` field in `package.json`), so the host command sets `REACT_APP_API_URL`.

Production build:

```bash
npm run build
```

Scripts in `package.json`: `start`, `build`, `test`, `lint`, `lint:fix`.

## Tests

```bash
cd frontend
npm test
```

## Related

- [Root README](../README.md)
- [manuals/HOWTO.md](../manuals/HOWTO.md)
- [manuals/navigation.md](../manuals/navigation.md)
- [Surface inventory](../.docs/internal/design/surface-from-readmes.md)
