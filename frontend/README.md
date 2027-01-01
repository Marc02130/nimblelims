# NimbleLIMS frontend

React 18 and TypeScript client for NimbleLIMS. It is the lab UI for receive, asked-for, samples, routes, experiments, runs, results, and administration.

The API is [backend/README.md](../backend/README.md). How to run the whole stack is [the root README](../README.md). Sidebar map: [manuals/navigation.md](../manuals/navigation.md).

## License

MIT. See [LICENSE](../LICENSE).

Copyright (c) 2025 Marc Breneiser

## What it shows

Authenticated pages sit in `MainLayout`: a collapsible sidebar and a top bar (title, back, user, logout). Menu items follow the signed-in user's permissions. Routes are declared in `src/App.tsx`. Admin routes require the matching permission (`config:edit`, `user:manage`, or a more specific one). `/` redirects to `/dashboard`.

| Screen | Route | What it is |
|--------|-------|------------|
| Receive | `/receive` | Scan one or more vessels and commit. No analysis picker. `/accessioning` redirects here. |
| Asked-for | `/asked-for` | Record a requested analysis for samples already received. Creates no test. |
| Samples, tests, containers, batches, results | `/samples`, `/tests`, `/containers`, `/batches`, `/results` | Day-to-day lab lists and detail. |
| Work orders | `/work-orders` | Routes for asked-for work. |
| Experiments | `/experiments`, `/experiments/templates`, `/experiments/processes` | Notebooks, templates (tables and forms), and ELN processes. `experiment:manage`. Cohort start is the process **Start** dialog. |
| Runs | `/runs`, `/runs/:runId`, `/runs/:runId/dose-response` | LimsRuns and the curve curator. |
| Admin | `/admin/...` | Lists, units, container types, analyses, analytes, batteries, schema, users, roles, routing map, configuring agent. Schema is the table browser. `/admin/custom-fields` redirects to Schema. |

The API client is `src/services/apiService.ts`. It calls `REACT_APP_API_URL` or, when that is unset, `/api` (the Nginx proxy in the Docker image).

## Stack

- React 18, TypeScript, Create React App (`react-scripts`)
- ESLint 10 flat config (`eslint.config.mjs`)
- Material UI (including X Data Grid and date pickers)
- React Router 7
- Formik and Yup
- Axios
- Jest and Testing Library
- Plotly for dose-response charts

Auth state is a React context. The access token is sent as a Bearer token. Permission hooks hide actions the user cannot perform.

## Run locally

Node 26 matches the Docker build image.

Against a running API, from this directory:

```bash
npm install
REACT_APP_API_URL=http://localhost:8000 npm start
```

The dev server does not proxy `/api`. Set `REACT_APP_API_URL` to the API origin (no `/api` suffix). The Docker image does not need that variable: Nginx proxies `/api/` to `http://backend:8000/`.

Production build:

```bash
npm run build
```

`npm run lint` runs ESLint 10 with `eslint.config.mjs`. Create React App's webpack ESLint plugin stays off (`scripts/run-cra.js`) because it still expects the old `react-app` eslintrc config. The image build runs `npm run lint` and then `npm run build`.

Optional flags read by batch screens:

- `REACT_APP_REQUIRE_QC_FOR_BATCH_TYPES` — batch-type ids that require QC samples
- `REACT_APP_FAIL_QC_BLOCKS_BATCH` — `true` blocks completion when QC fails

## Tests

```bash
npm test
```

## Layout

```
src/App.tsx                 Routes
src/layouts/MainLayout.tsx  Shell
src/components/             Sidebar, shared widgets
src/pages/                  Screens, including pages/admin/
src/services/apiService.ts  HTTP client
public/                     CRA static files
nginx.conf                  Serves the build and proxies /api/
Dockerfile
package.json
```

## Related

- [manuals/HOWTO.md](../manuals/HOWTO.md)
- [manuals/navigation.md](../manuals/navigation.md)
- [manuals/atomic-receive.md](../manuals/atomic-receive.md)
- [manuals/asked-for.md](../manuals/asked-for.md)
