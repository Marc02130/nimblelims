# Sidebar Navigation Documentation

## Overview

NimbleLIMS uses a **unified sidebar navigation** (left drawer) for all authenticated routes. Items are grouped into:

| Section | Visibility | Contents |
|--------|------------|----------|
| **Core Features** | All users | Dashboard, Help |
| **Sample Mgmt** | Any of: sample:create, sample:read, sample:update, test:update, test:assign, batch:manage, result:enter | Receive, Asked-for, Samples, Tests, Containers, Batches, Results |
| **Experiments** | experiment:manage | All Experiments (ELN), Work Orders (`/work-orders`), Processes (ELN `/v1/eln-processes`), Experiment Templates, Runs (**LimsRun** `/runs` — not ELN Experiments; not `/v1/processes` checklists) |
| **Lab Mgmt** | Any of: project:manage, project:read, analysis:manage | Projects, Clients, Client Proj, Analyses, Analytes |
| **Admin** | config:edit | Overview, Lists, Container Types, Units, Users, Roles, Analyses, Routing map, Dest-type transitions, Analytes, Test Batteries, Schema, Configuring agent, Configuring agent settings, Workflow Templates, Help Management |

The sidebar is a persistent left-side drawer (240px expanded, 56px collapsed on desktop; temporary overlay on mobile). Navigation is permission-based: menu items and routes are shown or hidden by role/permissions.

### MainNav and routing
- **MainNav** (`frontend/src/components/MainNav.tsx`) defines the central navigation structure and exports the **Admin** section items (including sub-links to `/admin/name-templates`, `/admin/custom-attributes`, `/admin/lists`). The Sidebar imports `adminNavItems` from MainNav for the Admin accordion.
- **React Router** is used for routing (`react-router-dom`); routes are declared in `frontend/src/App.tsx`.
- **Admin routes** are protected with an authentication guard: routes under `/admin/*` require `hasPermission('config:edit')` (or other role-specific permissions). Users without access are redirected to `/dashboard`.

## 1. Unified Sidebar Navigation

### Location
- Component: `frontend/src/components/Sidebar.tsx` (uses `adminNavItems` from `frontend/src/components/MainNav.tsx` for Admin section)
- MainNav: `frontend/src/components/MainNav.tsx`
- Layout Component: `frontend/src/layouts/MainLayout.tsx`
- Display: Persistent left sidebar (240px width expanded, 56px collapsed) on all authenticated routes
- Layout: Permanent drawer on desktop (≥600px), temporary drawer on mobile (<600px)
- Collapsible: Desktop sidebar can be collapsed to icon-only mode (56px width) with tooltips

### Structure

```
┌─────────────┐
│ [Logo]      │ ← Clickable, navigates to /dashboard
│ NimbleLIMS  │
├─────────────┤
│ Core        │
│ Features    │
├─────────────┤
│ Dashboard   │
│ Help        │
├─────────────┤
│ ▼ Sample    │ ← Accordion (collapsible, requires sample/test/batch/result permissions)
│   Mgmt      │
│   Receive   │
│   Asked-for │
│   Samples   │
│   Tests     │
│   Containers│
│   Batches   │
│   Results   │
├─────────────┤
│ ▼ Experiments│ ← Accordion (experiment:manage)
│   All       │  ELN experiments (notebook)
│   Experiments│
│   Work Orders│  Route planner (not Start)
│   Processes  │  ELN process def + instance — not /v1/processes checklists
│   Experiment │
│   Templates  │
│   Runs       │  LIMS Runs (analysis/instrument) — not ELN Experiments
├─────────────┤
│ ▼ Lab Mgmt  │ ← Accordion (collapsible, requires project:manage | project:read | analysis:manage)
│   Projects  │
│   Clients   │
│   Client    │
│     Proj    │
│   Analyses  │
│   Analytes  │
├─────────────┤
│ ▼ Admin     │ ← Accordion (collapsible)
│   Overview  │
│   Lists     │
│   Container │
│     Types   │
│   Users     │
│   Roles     │
│   Analyses  │
│   Analytes  │
│   Batteries │
│   Help      │
│     Management│
├─────────────┤
│ testuser    │
│ (Lab Tech)  │
└─────────────┘
```

### Navigation Sections

#### Core Features Section
Core features are organized with Dashboard and Help at the top. These items are always visible to authenticated users:

| Menu Item | Route | Icon | Permission Required | Description |
|-----------|-------|------|---------------------|-------------|
| **Dashboard** | `/dashboard` | Dashboard | Always visible | Main dashboard with sample overview and statistics |
| **Help** | `/help` | Help | Always visible | Role-filtered help content and documentation |

#### Sample Management Section (Accordion)
The Sample Management section uses a Material-UI Accordion component for collapsible submenu functionality. It is only visible to users with at least one of the following permissions: `sample:create`, `sample:read`, `sample:update`, `test:update`, `batch:manage`, or `result:enter`. This section consolidates all sample-related workflow functions.

**Accordion Behavior:**
- Auto-expands when user navigates to any `/receive`, `/asked-for`, `/samples`, `/tests`, `/containers`, `/batches`, or `/results` route
- Can be manually collapsed/expanded by clicking the accordion header
- Shows active state (primary color icon) when on any sample management route
- Contains sample management sub-items in a nested list structure
- Header displays "Sample Mgmt" with tooltip "Sample Management" for accessibility
- ARIA labels: `aria-label="Sample Management section"`, `aria-controls="sample-mgmt-navigation-content"`

**Sub-items:**

| Menu Item | Route | Icon | Permission Required | Description |
|-----------|-------|------|---------------------|-------------|
| **Receive** | `/receive` | Science | `sample:create` | Atomic receive (CORE happy path): scan 1..N vessels. No analysis picker. |
| **Asked-for** | `/asked-for` | Assignment | view `sample:read`; create/cancel/Route `test:assign` + project access (not Client) | Record **requested analysis + TAT** for already-received samples — a later look-up, not the click after a receive commit. Route is an unnumbered later planner and does **not** require `experiment:manage`. Unauthorized Client or project-scoped writes return **403**, not 404. Listed after Receive in the sidebar; that is nav order, not a work queue. |
| **Samples** | `/samples` | Science | `sample:read` | Sample management interface with list and edit functionality |
| **Tests** | `/tests` | Biotech | `test:update` | Tests on existing Test rows (not the request path) |
| **Containers** | `/containers` | Inventory | `sample:update` | Container management interface with list, create, and edit functionality |
| **Batches** | `/batches` | ViewList | `batch:manage` | Batch creation and management |
| **Results** | `/results` | Assessment | `result:enter` | Results entry interface |

#### Experiments Section (Accordion) — Navigation Refactor v2.1
The **Experiments** section is its own top-level accordion, placed immediately after Sample Mgmt and before Lab Mgmt. It is visible to users with `experiment:manage`; Work Orders is also visible with `sample:read`. Route remains a separate, later action on `/asked-for`: this section is not the next stop after Receive or asked-for save.

**Accordion Behavior:**
- Auto-expands on `/experiments`, `/work-orders`, and `/runs` routes
- Can be manually collapsed/expanded by clicking the accordion header
- Shows active state (primary color icon) when on any experiments route
- Header displays "Experiments" with tooltip "Experiments & Processes"
- ARIA labels: `aria-label="Experiments section"`, `aria-controls="experiments-navigation-content"`

**Sub-items:**

| Menu Item | Route | Icon | Tooltip | Permission | Description |
|-----------|-------|------|---------|------------|-------------|
| **All Experiments** | `/experiments` | Biotech | Experiments | (section) `experiment:manage` | ELN experiment list/detail (notebook). Not LimsRuns |
| **Work Orders** | `/work-orders` | AssignmentTurnedIn | Routed work orders | view `sample:read`; Start `experiment:manage` | Planning backlog with ordered process routes. **Start instantiates the first process only**; later starts advance in snapshot order. Route/Start do not start the whole chain. A queued work order is not started work |
| **Processes** | `/experiments/processes` | AccountTree | ELN process definitions and instances (not LimsRun checklists) | `experiment:manage` | ELN `/v1/eln-processes`. Not `/v1/processes` checklists |
| **Experiment Templates** | `/experiments/templates` | ViewList | Experiment template definitions | `experiment:manage` (same as section) | Template CRUD, SOP/AI-assisted creation, sign-off, activation (`ExperimentTemplatesManagement`) |
| **Runs** | `/runs` | PlayCircleOutline | LIMS Runs (analysis / instrument) — not ELN Experiments | `experiment:manage` | `/v1/lims-runs`. WO-7 Test at first LimsRun start. Not ELN Experiments; not `/v1/processes` |

**Templates visibility:** The "Experiment Templates" sub-item is shown whenever the user has `experiment:manage` (Administrator, Lab Manager, Lab Technician in default seed roles). It is not restricted to `config:edit`.

#### Lab Mgmt Section (Accordion)
The Lab Mgmt section uses a Material-UI Accordion component for collapsible submenu functionality. It is only visible to users with `project:manage`, `project:read`, or `analysis:manage` permission. With `project:read` alone (Client role), Projects, Clients, and Client Proj open read-only: no create, edit, or delete. **Experiments are not in Lab Mgmt;** they have their own Experiments accordion (see above).

**Accordion Behavior:**
- Auto-expands when user navigates to any `/clients`, `/projects`, `/client-projects`, `/analyses`, or `/analytes` route
- Can be manually collapsed/expanded by clicking the accordion header
- Shows active state (primary color icon) when on any lab management route
- Contains lab management sub-items in a nested list structure
- Header displays "Lab Mgmt" with tooltip "Lab Management" for accessibility
- ARIA labels: `aria-label="Lab Management section"`, `aria-controls="lab-mgmt-navigation-content"`

**Sub-items:**

| Menu Item | Route | Icon | Tooltip | Permission | Description |
|-----------|-------|------|---------|------------|-------------|
| **Projects** | `/projects` | Folder | Internal Projects | `project:manage` (edit) or `project:read` (view) | Core NimbleLIMS projects list/edit interface |
| **Clients** | `/clients` | People | - | `project:manage` or `project:read` (view); `config:edit` (CRUD) | Client (organization) management (CRUD) |
| **Client Proj** | `/client-projects` | ViewList | Client Projects | `project:manage` (edit) or `project:read` (view) | Client project groupings for tracking multiple projects under client initiatives (US-25) |
| **Analyses** | `/analyses` | Biotech | Analysis Methods | `analysis:manage` | Analyses management with expandable linked analytes grid |
| **Analytes** | `/analytes` | Science | Measurable Analytes | `analysis:manage` | Analytes management (name, CAS number, data type, units) |

**Client Projects Distinction (US-25):**
- **Internal Projects** (`/projects`): Core NimbleLIMS projects used for sample tracking and workflow management
- **Client Projects** (`/client-projects`): Groupings that link multiple internal projects under a client initiative for holistic tracking and reporting aggregation

**Analyses and Analytes Management:**
- **Analyses** (`/analyses`): CRUD management for analysis methods with expandable detail rows showing linked analytes. Users can link/unlink analytes directly from the main grid via the expand icon.
- **Analytes** (`/analytes`): CRUD management for analytes with fields for name, CAS number, default units, data type, and custom attributes.

#### Admin Section (Accordion)
The Admin section uses a Material-UI Accordion component for collapsible submenu functionality. It is only visible to users with `config:edit` permission. The navigation structure is driven by **MainNav** (`frontend/src/components/MainNav.tsx`), which exports `adminNavItems`; the Sidebar imports these items so the Admin sub-links are defined in one place.

**Accordion Behavior:**
- Auto-expands when user navigates to any `/admin/*` route
- Can be manually collapsed/expanded by clicking the accordion header
- Shows active state (primary color icon) when on any admin route
- Contains all admin sub-items in a nested list structure
- ARIA labels: `aria-label="Admin section"`, `aria-controls="admin-navigation-content"`

**Primary Admin sub-links (Name Templates, Custom Attributes, Lists):**

| Menu Item | Route | Icon | Description |
|-----------|-------|------|-------------|
| **Overview** | `/admin` | DashboardIcon | Admin dashboard with statistics |
| **Name Templates** | `/admin/name-templates` | Tune | Manage name templates (entity naming) |
| **Custom Attributes** | `/admin/custom-attributes` | Tune | Manage custom attribute configurations (EAV) |
| **Lists** | `/admin/lists` | ViewList | Manage configurable lists and list entries |
| **Container Types** | `/admin/container-types` | Inventory | Manage container type definitions |
| **Units Management** | `/admin/units` | Straighten | One base unit per type (multiplier 1). Other units store how many of that base are in one of them. **Use as base** rescales the rest. Not a Schema table. |
| **Users Management** | `/admin/users` | People | User CRUD operations |
| **Roles & Permissions** | `/admin/roles` | Security | Role and permission management |
| **Analyses Management** | `/admin/analyses` | Science | Test analysis configuration |
| **Routing map** | `/admin/routing-map` | AltRoute | Configure TAT + ordered `process_definition[]`. No analysis or sample-type picker. A route may have multiple LimsRun analyses. Show route order, first-process first-step types, and LIMS Run analyses in the chain. Asked-for matches any route that **contains** that analysis. Map save 409s on overlapping TAT **and** first-step types **and** LIMS Run analysis sets. Route 409s when two saved rows both accept current type and asked-for analysis |
| **Analytes Management** | `/admin/analytes` | Biotech | Analyte definitions |
| **Test Batteries** | `/admin/test-batteries` | BatteryChargingFull | Test battery configuration |
| **Schema** | `/admin/schema/tables` | Tune | Table browser over real Postgres (Lab / System badges, locked system columns) plus UI CREATE TABLE / ADD COLUMN and 1:N / 1:1 side-link relations. Five surfaces: Tables, Columns, Relations, Layouts, Privileges. Mutate needs `schema:edit` (Admin default). Layouts also `layout:edit`. Asked-for / routing leave as is. `/admin/custom-fields` redirects here. Lists, list items, and units are not on this screen — use **Lists** and **Units**. Many-to-many is deferred; there is no universal join table. See [ui-schema.md](ui-schema.md). |
| **Configuring agent** | `/admin/configuring-agent` | Assignment | Named configuration, lab files, proposal, and apply. Files and the ledger stay on the configuration. Apply is one transaction. See [configuring-agent.md](configuring-agent.md). |
| **Configuring agent settings** | `/admin/settings/configuring-agent` | Settings | Provider, live model list, encrypted key. `config:edit`. |
| **Custom Names** | `/admin/custom-names` | Tune | Manage name template configurations (alternate) |
| **Workflow Templates** | `/admin/workflow-templates` | Tune | Define and manage workflow templates (steps, actions) |
| **Help Management** | `/admin/help` | Help | Manage help entries (CRUD) - requires `config:edit` permission |

Admin routes are protected in `App.tsx` with `hasPermission('config:edit')` (or role-specific permissions); unauthenticated or unauthorized users are redirected to `/dashboard`.

### Visual States

- **Active State**: Current page highlighted with Material-UI `selected` prop and primary color icon
- **Inactive State**: Default styling
- **Hidden**: Menu items not shown if user lacks required permission
- **Accordion Expanded**: Experiments, Lab Mgmt, and Admin sections expand automatically when on related routes
- **Accordion Collapsed**: Accordions can be manually collapsed when not needed

### User Info Section

Located at the bottom of the sidebar:
- **Display**: `{username} ({role})` (read-only, non-clickable)
- **Styling**: Secondary text color, medium font weight
- **Note**: Logout functionality is handled in the top AppBar

## 2. Top AppBar

### Location
- Component: `frontend/src/layouts/MainLayout.tsx`
- Display: Fixed at top of all authenticated pages
- Layout: Horizontal toolbar with title, navigation controls, and user actions

### Structure

```
┌─────────────────────────────────────────────────────────────┐
│ [☰] [←] Dashboard                    testuser (Lab Tech) [🚪]│
└─────────────────────────────────────────────────────────────┘
```

### AppBar Components

- **Mobile Menu Toggle** (hamburger icon): Visible only on mobile (<600px), toggles sidebar drawer
- **Desktop Sidebar Toggle** (ChevronLeft/ChevronRight): Visible only on desktop (≥600px), toggles sidebar collapsed state
  - ChevronLeft icon when expanded (collapses sidebar to icon-only mode)
  - ChevronRight icon when collapsed (expands sidebar to full width)
  - ARIA labels: "Collapse sidebar" / "Expand sidebar"
  - State persists to localStorage
- **Back Button** (arrow icon): Visible for nested routes (e.g. `/admin/analyses/:id/analytes` → `/admin/analyses`) and for experiment detail (`/experiments/:id` → `/experiments`). Navigates to parent route.
- **Page Title**: Dynamically set based on current route (e.g., "Dashboard", "Admin Dashboard", "Lists Management", "Clients")
- **User Info**: `{username} ({role})` - visible on desktop, hidden on mobile
- **Logout Button**: Logout icon button, calls logout function and navigates to `/login`

### Dynamic Title Mapping

The AppBar title is automatically determined from the current route:

| Route | Title |
|-------|-------|
| `/dashboard` | Dashboard |
| `/receive` | Receive |
| `/asked-for` | Asked-for |
| `/accessioning` | Receive (redirect only; wizard removed) |
| `/samples` | Samples Management |
| `/samples/:id` | Edit Sample |
| `/tests` | Tests Management |
| `/tests/:id` | Edit Test |
| `/containers` | Containers |
| `/containers/:id` | Edit Container |
| `/batches` | Batches |
| `/results` | Results |
| `/clients` | Clients |
| `/projects` | Projects |
| `/client-projects` | Client Projects |
| `/analyses` | Analyses |
| `/analytes` | Analytes |
| `/experiments` | Experiments |
| `/experiments/:id` | Experiment Detail |
| `/work-orders` | Work Orders |
| `/experiments/processes` | ELN Processes |
| `/experiments/processes/:id` | Process Detail |
| `/experiments/templates` | Experiment Templates |
| `/runs` | Experiment Runs |
| `/runs/:id` | Run Detail |
| `/help` | Help |
| `/admin` | Admin Dashboard |
| `/admin/lists` | Lists Management |
| `/admin/name-templates` | Name Templates |
| `/admin/custom-attributes` | Custom Attributes |
| `/admin/container-types` | Container Types |
| `/admin/users` | Users Management |
| `/admin/roles` | Roles & Permissions |
| `/admin/analyses` | Analyses Management |
| `/admin/routing-map` | Routing Map |
| `/admin/analyses/:id/analytes` | Analysis Analytes Configuration |
| `/admin/analytes` | Analytes Management |
| `/admin/test-batteries` | Test Batteries |
| `/admin/units` | Units Management |
| `/admin/schema/tables` | Schema Tables |
| `/admin/schema/columns` | Schema Columns |
| `/admin/schema/layouts` | Schema Layouts |
| `/admin/schema/privileges` | Schema Privileges |
| `/admin/schema/relations` | Schema Relations |
| `/admin/configuring-agent` | Configuring agent |
| `/admin/settings/configuring-agent` | Configuring agent settings |
| `/admin/custom-fields` | Redirect → `/admin/schema/tables?from=custom-fields` |
| `/admin/custom-names` | Custom Names Management |
| `/admin/workflow-templates` | Workflow Templates |
| `/admin/help` | Help Management |
| Unknown routes | NimbleLIMS (default) |

## 3. Route Structure

### All Routes Use Unified Layout

All authenticated routes use the `MainLayout` component, which provides the unified sidebar and top AppBar:

| Route | Component | Layout |
|-------|-----------|--------|
| `/` | Redirect to `/dashboard` | MainLayout |
| `/dashboard` | Dashboard | MainLayout |
| `/receive` | AtomicReceive | MainLayout |
| `/asked-for` | AskedFor | MainLayout |
| `/accessioning` | Redirect to `/receive` (wizard removed) | — |
| `/samples` | SamplesManagement | MainLayout |
| `/tests` | TestsManagement | MainLayout |
| `/containers` | ContainerManagement | MainLayout |
| `/batches` | BatchManagement | MainLayout |
| `/results` | ResultsManagement | MainLayout |
| `/clients` | ClientsManagement | MainLayout |
| `/projects` | ProjectsManagement | MainLayout |
| `/client-projects` | ClientProjects | MainLayout |
| `/analyses` | AnalysesManagement | MainLayout |
| `/analytes` | AnalytesManagement | MainLayout |
| `/experiments` | ExperimentsManagement | MainLayout |
| `/experiments/:id` | ExperimentsManagement (detail view) | MainLayout |
| `/work-orders` | WorkOrders | MainLayout |
| `/experiments/processes` | ProcessesManagement | MainLayout |
| `/experiments/processes/:id` | ProcessesManagement (detail view) | MainLayout |
| `/experiments/templates` | ExperimentTemplatesManagement | MainLayout |
| `/runs` | RunsManagement | MainLayout |
| `/runs/:id` | LimsRunDetail | MainLayout |
| `/help` | HelpPage | MainLayout |
| `/admin` | AdminOverview | MainLayout |
| `/admin/name-templates` | NameTemplatesAdmin | MainLayout |
| `/admin/custom-attributes` | CustomAttributesAdmin | MainLayout |
| `/admin/lists` | ListsAdmin | MainLayout |
| `/admin/container-types` | ContainerTypesManagement | MainLayout |
| `/admin/users` | UsersManagement | MainLayout |
| `/admin/roles` | RolesManagement | MainLayout |
| `/admin/analyses` | AnalysesManagement | MainLayout |
| `/admin/routing-map` | RoutingMapManagement | MainLayout |
| `/admin/analyses/:analysisId/analytes` | AnalysisAnalytesConfig | MainLayout |
| `/admin/analytes` | AnalytesManagement | MainLayout |
| `/admin/test-batteries` | TestBatteriesManagement | MainLayout |
| `/admin/units` | UnitsManagement | MainLayout |
| `/admin/schema/relations` | SchemaRelations | MainLayout |
| `/admin/custom-names` | CustomNamesManagement | MainLayout |
| `/admin/workflow-templates` | WorkflowTemplatesManagement | MainLayout |
| `/admin/help` | HelpManagement | MainLayout |

### Route Protection

- **Authentication**: All routes require user authentication (redirects to `/login` if not authenticated)
- **Permission-Based Routes**: Routes check permissions and redirect to `/dashboard` if unauthorized
  - Admin routes require `config:edit` or specific permissions; `/admin/routing-map` requires `config:edit`
  - Core feature routes require respective permissions (e.g., `sample:create` for `/receive`, `sample:read` for samples list, `sample:update` for sample/edit/containers)
  - Asked-for Route actions require `test:assign` plus project access; Client and inaccessible-project writes return **403**, not 404. Route does not require `experiment:manage`
  - Experiments routes: `/experiments`, `/experiments/:id`, `/experiments/processes`, `/experiments/templates`, and `/runs` require `experiment:manage`; `/work-orders` route is visible with `sample:read` or `experiment:manage`, while its list API requires `sample:read` and Start requires `experiment:manage`
  - Lab Mgmt routes: `/clients`, `/projects`, `/client-projects` require `project:manage` or `project:read` (read-only view); `/analyses`, `/analytes` require `analysis:manage`
  - Edit routes (`/samples/:id`, `/tests/:id`, `/containers/:id`) require `sample:update` or `test:update` permissions respectively
- **Permission-Based Visibility**: Sidebar items hidden if user lacks required permission

## 4. Permission-Based Navigation

### Permission Checks

Navigation visibility is controlled by the `hasPermission()` function from `UserContext`:

```typescript
hasPermission('sample:create') || hasPermission('sample:read') || hasPermission('sample:update') || hasPermission('test:update') || hasPermission('batch:manage') || hasPermission('result:enter')  // Sample Mgmt section (accordion) - visible if user has any sample/test/batch/result permission
hasPermission('experiment:manage')  // Experiments section (accordion) - All Experiments + Experiment Templates
hasPermission('project:manage') || hasPermission('project:read') || hasPermission('analysis:manage')  // Lab Mgmt section (accordion) - Projects, Clients, Client Proj, Analyses, Analytes
hasPermission('config:edit')    // Admin section (accordion)
// Help menu: No permission required - always visible to all users
```

### Role-Based Access

| Role | Visible Sidebar Items | Sample Mgmt Access | Experiments Access | Lab Mgmt Access | Admin Access |
|------|---------------------|-------------------|--------------------|-----------------|--------------|
| **Administrator** | All items (including Help) | Full access (accordion visible, all items) | Full access (accordion visible; All Experiments + Experiment Templates) | Full access (accordion visible) | Full access (accordion visible, including Help Management) |
| **Lab Manager** | Dashboard, Help, Sample Mgmt (filtered), Experiments (both sub-items), Lab Mgmt (if project/analysis) | Visible if has any sample/test/batch/result permission | Visible if has `experiment:manage`; sees All Experiments and Experiment Templates | Visible if has `project:manage` or `analysis:manage` | No access (accordion hidden) |
| **Lab Technician** | Dashboard, Help, Sample Mgmt (filtered), Experiments (both sub-items) | Visible if has any sample/test/batch/result permission | Visible if has `experiment:manage`; sees All Experiments and Experiment Templates | No access (accordion hidden) | No access (accordion hidden) |
| **Client** | Dashboard, Help, Sample Mgmt (filtered, typically only Samples), Lab Mgmt (Projects, Clients, Client Proj read-only) | Visible if has any sample/test/batch/result permission | No access (accordion hidden) | Read-only via `project:read` (no create/edit/delete; API writes **403**) | No access (accordion hidden) |

### Edge Cases

- **No Permissions**: If user has no permissions for core items, Dashboard is still visible, and a "No items available" message may appear
- **Administrator Role**: Administrators see all items regardless of permissions array (role check takes precedence)
- **Missing User**: Layout handles missing user gracefully, showing basic structure

## 5. Navigation Patterns

### Programmatic Navigation

Uses React Router's `useNavigate()` hook:

```typescript
const navigate = useNavigate();
navigate('/dashboard');
navigate('/admin/lists');
navigate('/projects');
```

### Active Route Detection

Uses `useLocation()` to detect current route with exact and prefix matching:

```typescript
const location = useLocation();
// Exact match for Dashboard and Admin Overview
const isActive = location.pathname === '/dashboard';
// Prefix match for other routes
const isActive = location.pathname.startsWith('/admin/lists');
const isActive = location.pathname.startsWith('/projects');
```

### Navigation from Components

- **Logo click**: Navigates to `/dashboard`
- **Sidebar item clicks**: Navigate to respective routes
- **Accordion expansion**: Auto-expands when navigating to sample management, lab management, or admin routes
- **Mobile drawer**: Auto-closes after navigation on mobile devices
- **Back button**: Navigates to parent route for nested routes

## 6. User Context Integration

Navigation relies on `UserContext` for:
- **User information**: Username, role, permissions
- **Permission checks**: `hasPermission(permission)`
- **Logout functionality**: `logout()` function (called from AppBar)
- **Loading state**: Prevents navigation during auth check

## 7. Responsive Design

### Breakpoints

- **Mobile**: < 600px (sm breakpoint)
- **Desktop**: ≥ 600px

### Mobile Adaptations

- **Sidebar**: Converts to temporary drawer with overlay
- **Drawer Toggle**: Hamburger icon appears in AppBar on mobile
- **User Info**: Text hidden on mobile (only logout icon visible)
- **Auto-Close**: Sidebar drawer closes automatically after navigation on mobile
- **Full-Screen**: Temporary drawer takes full screen width on mobile
- **Accordions**: Lab Mgmt and Admin accordions function normally on mobile, auto-expand on route navigation

### Desktop Adaptations

- **Sidebar**: Permanent drawer always visible (240px width expanded, 56px collapsed)
- **Collapsible Sidebar**: Toggle button in AppBar allows collapsing to icon-only mode
  - Collapsed state: 56px width, icons only with tooltips on hover
  - Expanded state: 240px width, full text labels
  - State persists to localStorage across sessions
  - Accordions auto-collapse when sidebar is collapsed
  - Accordions auto-expand on item click if sidebar is collapsed
- **Content Offset**: Main content area offset by sidebar width (adjusts dynamically)
- **User Info**: Full username and role displayed in AppBar
- **Toggle Button**: ChevronLeft/ChevronRight icon in AppBar for sidebar collapse/expand

## 8. Navigation Flow Examples

### Accessing Core Features

1. User clicks **Receive** in Sample Mgmt (requires `sample:create`)
2. Route changes to `/receive`
3. Sidebar highlights **Receive** as active
4. AppBar title updates to **Receive**
5. `AtomicReceive` renders. No analysis picker. Commit and stay on the form for the next tube — the receive flow ends here. **Asked-for** (`/asked-for`) records requested analysis in a separate, later visit; it does not mint a Test.

### Accessing Experiments Section

1. User clicks "Experiments" accordion header in sidebar (requires `experiment:manage`)
2. Accordion expands (if collapsed) or remains expanded
3. User clicks "All Experiments" or "Experiment Templates"
4. Route changes to `/experiments` or `/experiments/templates`
5. Sidebar highlights the chosen sub-item as active
6. AppBar title updates to "Experiments" or "Experiment Templates"
7. **All Experiments:** `ExperimentsManagement` (list, detail). **Experiment Templates:** `ExperimentTemplatesManagement` (template list, create/edit dialog, SOP upload, sign-off). From the experiments list, "My Experiments" filter works via query param `?mine=true`.

### Accessing Lab Mgmt Section

1. User clicks "Lab Mgmt" accordion header in sidebar (requires `project:manage`, `project:read`, or `analysis:manage`)
2. Accordion expands (if collapsed) or remains expanded
3. User clicks "Int Projects" sub-item
4. Route changes to `/projects`
5. Sidebar highlights "Int Projects" as active
6. AppBar title updates to "Projects"
7. ProjectsManagement component renders in main content area

### Accessing Admin Section

1. User clicks "Admin" accordion header in sidebar (requires `config:edit`)
2. Accordion expands (if collapsed) or remains expanded
3. User clicks "Overview" sub-item
4. Route changes to `/admin`
5. Sidebar highlights "Overview" as active
6. AppBar title updates to "Admin Dashboard"
7. AdminOverview component renders in main content area

### Accessing Nested Admin Routes

1. User in Admin section clicks "Analyses Management"
2. Route changes to `/admin/analyses`
3. Sidebar highlights "Analyses Management" as active (prefix match)
4. AppBar title updates to "Analyses Management"
5. AnalysesManagement component renders in main content area

### Accessing Deeply Nested Routes

1. User clicks "Analyses Management" in admin accordion
2. Route changes to `/admin/analyses`
3. User clicks "Configure Analytes" action on an analysis
4. Route changes to `/admin/analyses/:id/analytes`
5. AppBar shows back button (←) for nested route
6. AppBar title updates to "Analysis Analytes Configuration"
7. Sidebar still highlights "Analyses Management" (parent route)
8. AnalysisAnalytesConfig component renders in main content area
9. User clicks back button to return to `/admin/analyses`

### Mobile Navigation

1. User on mobile device sees hamburger icon in AppBar
2. User clicks hamburger icon
3. Sidebar drawer opens as overlay
4. User clicks navigation item
5. Route changes and drawer auto-closes
6. Content updates in main area

## 9. Logo Component

- **Location**: `frontend/src/components/Logo.tsx`
- **Usage**: Displayed in sidebar header (clickable, navigates to `/dashboard`)
- **Styling**: Customizable via `sx` prop (fontSize, margin, etc.)
- **Accessibility**: Has `aria-label="Navigate to dashboard"`

## 10. Refinements: Unified Sidebar Architecture

### Shift from Dual Navigation

The navigation system was refactored from a dual approach (top Navbar + separate Admin Sidebar) to a unified sidebar architecture. This change provides:

**Benefits:**
- **Consistency**: Single navigation pattern across all routes eliminates layout switching
- **Space Efficiency**: Sidebar uses vertical space more effectively than horizontal navbar
- **Scalability**: Easy to add new sections or submenus without cluttering the interface
- **Mobile-Friendly**: Drawer pattern works better on mobile devices than horizontal navigation
- **Visual Hierarchy**: Clear organization with sections and collapsible accordions

**Implementation Details:**
- All routes now use `MainLayout` component
- Sidebar is always present (hidden on mobile until toggled)
- Top AppBar provides context (page title, back button, user actions)
- No layout switching between admin and non-admin sections

### Accordion Usage for Sample Mgmt, Lab Mgmt, and Admin Sections

Sample Mgmt, Lab Mgmt, and Admin sections use Material-UI's Accordion component to provide collapsible submenu functionality:

**Features:**
- **Auto-Expansion**: Accordions automatically expand when user navigates to related routes
  - Sample Mgmt: Expands on `/receive`, `/asked-for`, `/samples`, `/tests`, `/containers`, `/batches`, or `/results` routes
  - Experiments: Expands on any `/experiments` route (list, detail, templates)
  - Lab Mgmt: Expands on `/clients`, `/projects`, `/client-projects`, `/analyses`, or `/analytes` routes
  - Admin: Expands on any `/admin/*` route
- **Manual Toggle**: Users can collapse/expand accordions by clicking the header
- **Active State**: Accordion icons show primary color when on related routes
- **Nested Structure**: Sub-items are indented (pl: 4) to show hierarchy
- **Accessibility**: Proper ARIA labels and tooltips for screen readers
  - Sample Mgmt header: `aria-label="Sample Management section"` with tooltip "Sample Management"
  - Lab Mgmt header: `aria-label="Lab Management section"` with tooltip "Lab Management"
  - Admin header: `aria-label="Admin section"`
  - Sub-items have descriptive tooltips where needed (e.g., "Internal Projects", "Client Projects")

**Technical Implementation:**
```typescript
<Accordion
  expanded={labMgmtExpanded}
  onChange={(_, expanded) => setLabMgmtExpanded(expanded)}
>
  <AccordionSummary 
    expandIcon={<ExpandMore />}
    aria-label="Lab Management section"
    aria-controls="lab-mgmt-navigation-content"
  >
    <Tooltip title="Lab Management">
      <SettingsApplicationsIcon color={isLabMgmtRoute ? 'primary' : 'inherit'} />
    </Tooltip>
    <Typography>Lab Mgmt</Typography>
  </AccordionSummary>
  <AccordionDetails>
    <List>
      {/* Lab Mgmt sub-items */}
    </List>
  </AccordionDetails>
</Accordion>
```

### Brevity Principles

Navigation follows brevity principles for compact display:
- **Headers**: Keep accordion headers under 10 characters where possible (e.g., "Lab Mgmt", "Admin")
- **Menu Items**: Use concise labels (e.g., "Int Projs", "Client Projs")
- **Accessibility**: Full descriptions provided via tooltips and ARIA labels
- **Tooltips**: Tooltips provide full context (e.g., "Lab Management", "Internal Projects", "Client Projects")
- **ARIA Labels**: Descriptive ARIA labels ensure screen reader accessibility

### Future Enhancements

Potential navigation improvements for future iterations:

- **Breadcrumb Navigation**: Show breadcrumb trail for deep nested routes (e.g., Admin > Analyses > Analysis Details > Analytes)
- **Quick Search/Command Palette**: Keyboard shortcut (Cmd/Ctrl+K) to open command palette for quick navigation
- **Recent Pages History**: Show recently visited pages in sidebar or quick access menu
- **Keyboard Shortcuts**: Navigate using keyboard shortcuts (e.g., `g d` for dashboard, `g a` for admin, `g l` for lab mgmt)
- **Collapsible Core Sections**: Allow collapsing core features section for users who primarily use one feature (partially implemented via sidebar collapse)
- **Customizable Sidebar**: Allow users to pin/favorite frequently used items
- **Contextual Navigation**: Show related items based on current page context
- **Search Within Navigation**: Filter navigation items by search term
- **Enhanced Mobile Accordions**: Consider swipe gestures for accordion expansion on mobile devices

## 11. Component Architecture

### Sidebar Component (`frontend/src/components/Sidebar.tsx`)

**Props:**
- `mobileOpen: boolean` - Controls mobile drawer visibility
- `onMobileClose: () => void` - Callback to close mobile drawer
- `collapsed?: boolean` - Controls desktop sidebar collapsed state (default: false)

**Features:**
- Permission-based item filtering
- Active state detection (exact and prefix matching)
- Responsive drawer variants (permanent/temporary)
- Collapsible on desktop (icon-only mode with tooltips)
- Accordions for Experiments, Lab Mgmt, and Admin sections
- Auto-expand accordions on navigation when collapsed
- User info display at bottom (hidden when collapsed)
- ARIA labels and tooltips for accessibility

### MainLayout Component (`frontend/src/layouts/MainLayout.tsx`)

**Props:**
- `children: React.ReactNode` - Page content to render

**Features:**
- Unified layout wrapper for all routes
- Top AppBar with dynamic title
- Mobile drawer toggle
- Desktop sidebar collapse toggle (with localStorage persistence)
- Back button for nested routes
- Logout functionality
- Responsive content area offset (adjusts for collapsed sidebar)

### Integration

Both components work together:
- `MainLayout` manages sidebar state and provides layout structure
- `Sidebar` handles navigation rendering and permission checks
- Both use `UserContext` for user information and permissions
- Both use React Router hooks for navigation and location

---

## Summary — Navigation Refactor (v2.1) and Experiment Management

**Navigation refactor (v2.1):** Experiments were moved out of the Lab Mgmt accordion into their own top-level **Experiments** accordion, placed immediately after Sample Mgmt. The section is visible to users with `experiment:manage` (Administrator, Lab Manager, Lab Technician). Sub-items: **All Experiments** (`/experiments`) and **Experiment Templates** (`/experiments/templates`); both require `experiment:manage`. Lab Mgmt no longer includes Experiments. Auto-expansion, active states, collapsed mode, tooltips, ARIA, and mobile drawer behavior match Sample Mgmt and Lab Mgmt. Back button in MainLayout shows for experiment detail (`/experiments/:id` → back to `/experiments`).

**Experiment Templates UI (v2.2 docs):** `/experiments/templates` is implemented by `ExperimentTemplatesManagement.tsx` (not the experiments list page). Features include manual template authoring (tabbed form), optional **Upload SOP** flow (multipart SOP + instrument CSV → background Claude extraction → apply to create records), per-step mandatory review sign-off, and activation toggle when sign-offs are complete.

**Files created/modified (navigation refactor and experiment integration):**
- `frontend/src/components/Sidebar.tsx` — Experiments accordion, isExperimentsRoute, experimentItems, hasExperimentsAccess, hasExperimentTemplatesAccess; removed Experiments from labMgmtItems; collapse/expand and permission comments.
- `frontend/src/App.tsx` — Routes: `/experiments`, `/experiments/:id`, `/experiments/templates` (all protected with `experiment:manage`; templates route renders `ExperimentTemplatesManagement`).
- `frontend/src/layouts/MainLayout.tsx` — getRouteTitle: Experiments, Experiment Detail, Experiment Templates; shouldShowBackButton and getBackButtonTarget for `/experiments/:id`.
- `frontend/src/pages/ExperimentsManagement.tsx` — "My Experiments" filter via `?mine=true` (useSearchParams, mineFilter, chip, API param).
- `frontend/src/services/apiService.ts` — getExperiments accepts `mine` param.
- `backend/app/routers/experiments.py` — list_experiments: `mine` query param, current_user, created_by passed to service.
- `backend/app/services/experiment_service.py` — list_experiments accepts created_by.
- `backend/app/repositories/experiment_repository.py` — list_experiments filters by created_by when provided.
- `navigation.md` — This file: full documentation of Experiments accordion, Lab Mgmt without Experiments, routes, permissions, role table, back button, and summary.
