# Archive: previous `frontend/README.md`

Moved on 2026-12-10 so the README can describe the app or folder. The text below this line is the previous file, unchanged. Links in that text were written for `frontend/README.md` and are not adjusted.

Living description: [../../../frontend/README.md](../../../frontend/README.md).

The page, component, and endpoint inventories moved here. The living README describes the web app. Navigation detail remains [manuals/navigation.md](../../../manuals/navigation.md).

---

# NimbleLIMS Frontend

React frontend for the NimbleLIMS Laboratory Information Management System (LIMS) MVP.

## License

This project is licensed under the MIT License - see the [LICENSE](../LICENSE) file for details.

Copyright (c) 2025 Marc Breneiser

## Features

### Sample receive (US-1)
- Atomic receive at `/receive`: scan 1..N vessels in one transaction
- System-assigned sample ID; barcode is the container name
- Status on commit: Available for Testing
- No analysis picker, no wizard, no bulk intake UI (wizard removed)
- After receive: **Asked-for** (`/asked-for`) records **requested analysis** (zero Tests; does not start work). Classic `/tests` is not the request path.

### Container Management (US-5)
- Create and manage hierarchical containers
- Container types pre-setup by administrators
- Dynamic container instance creation during workflows
- Support for different container types (tube, plate, well, rack)
- Contents linking with concentration/amount/units
- Pooled samples support with calculations

### Admin Configuration (US-15, US-16)
- **Container Types Management**: CRUD operations for container types
- **Lists Management**: Full CRUD for lists and list entries
- **Analyses Management**: CRUD operations for analyses (methods, turnaround times, costs)
- **Analytes Management**: CRUD operations for analytes
- **Analysis-Analyte Configuration**: Configure validation rules (data types, ranges, significant figures)
- **Test Batteries Management**: Create and manage test batteries (grouped analyses with sequence and optional flags)
- **Schema** (`/admin/schema/*`): Table browser (Lab / System badges, Browse fields), Columns with locked system columns and read-only Links row, Relations tab (1:N / 1:1 over real FK columns; many-to-many deferred; no universal join table), Layouts, Privileges. The Custom Fields page is removed; `/admin/custom-fields` redirects to Schema Tables. Lists, list items, and units are not schema tables — use Lists (`/admin/lists`) and Units (`/admin/units`). On Units, one unit per type is the base (multiplier 1); **Use as base** rescales the others.
- **Users Management**: CRUD operations for users
- **Roles & Permissions Management**: CRUD operations for roles and permission assignments
- Restricted to users with `config:edit`, `test:configure`, or `user:manage` permissions
- Enables system customization without code changes

### Requested analysis (asked-for, P1)
- Record **requested analysis** on **Asked-for** (`/asked-for`) — a later look-up for already-received samples, not the click after a receive commit
- Does **not** assign a Test or start work
- Not part of receive (CORE receive mints zero Tests; non-empty `analysis_ids` → 422)
- Classic Tests (`/tests` / TestForm) still mint Tests for typing a number on an existing Test — **not** the request path
- Test batteries still exist in admin; they are not the receive path

### Batch Management (US-11, US-26, US-27)
- Create batches with container tracking
- **Cross-Project Batching**: Select containers from multiple projects with compatibility validation
- **QC at Batch Creation**: Automatically generate QC samples when creating batches
- Batch status management (Created → In Process → Completed)
- Batch validation endpoint for pre-checking compatibility

### Results Entry (US-9, US-28)
- **Batch Results Entry**: Tabular interface for entering results for multiple tests/samples
- Real-time validation (data type, range, required fields)
- QC sample indicators and validation
- Auto-update test and batch statuses on completion
- Configurable QC blocking behavior

### Dashboard
- Role-based views (client sees own projects)
- Sample listing with filtering by status/project
- Summary statistics
- Real-time status updates

### Experiments & experiment templates
- **Experiments** (`/experiments`, `/experiments/:id`): List with filters and “My Experiments” (`?mine=true`); detail tabs (Overview, Sample Executions, Details/Steps, Lineage, Linked Processes); bidirectional links with samples. Requires `experiment:manage`.
- **Experiment Templates** (`/experiments/templates`): Basic Info + Tables & forms; **Create field** for entry table columns; presets (header, samples, aliquot); SOP upload; active toggle. Capture: `EntryCapturePanel`. **Start cohort (Decision #24):** `StartExperimentDialog` dual-list from process **Start** (not a permanent experiment-detail panel).

## Technical Implementation

### Architecture
- **React 18** with TypeScript
- **Material-UI** for components and theming
- **Formik + Yup** for form management and validation
- **React Router** for navigation
- **Axios** for API communication
- **Jest + Testing Library** for testing
- **Unified Sidebar Navigation**: Persistent sidebar with permission-based menu items and collapsible admin section

### State Management
- Context API for user authentication and permissions
- Local state for component-specific data
- API service layer for backend communication

### Security
- JWT token-based authentication
- Role-based access control (RBAC)
- Permission-based UI rendering
- Secure API communication

### Accessibility
- ARIA labels and semantic HTML
- Keyboard navigation support
- Screen reader compatibility
- WCAG 2.1 compliance

## Components

### Pages
- `Dashboard` - Main overview with sample listing and filtering
- `ExperimentsManagement` - Experiments list, detail, create (`/experiments`, `/experiments/:id`)
- `ExperimentTemplatesManagement` - Experiment templates CRUD (entries), SOP upload (`/experiments/templates`)
- `AtomicReceive` - Scan-loop receive (`/receive`)
- `AskedFor` - Requested analyses after receive (`/asked-for`)
- `ContainerManagement` - Container instance creation and management
- `BatchManagement` - Batch creation and management
- `ResultsManagement` - Results entry and review
- `ClientProjects` - Client project management
- `Login` - User authentication
- `AdminOverview` - Admin dashboard with statistics (admin-only)

### Container Components
- `ContainerForm` - Container instance creation/editing form
- `ContainerDetails` - Container information and contents management
- `ContainerGrid` - Batch container grid display

### Admin Components
- `AdminOverview` - Main admin dashboard with statistics (admin-only)
- `NameTemplatesAdmin` - Manage name templates for entity naming (admin-only)
- `CustomAttributesAdmin` - Manage custom attribute configurations (admin-only)
- `ListsAdmin` - Manage lists and list entries (admin-only)
- `ContainerTypesManagement` - Manage container types (admin-only)
- `AnalysesManagement` - Manage analyses (CRUD operations, admin-only)
- `AnalysisAnalytesConfig` - Configure analyte rules and validation for analyses (admin-only)
- `AnalytesManagement` - Manage analytes (CRUD operations, admin-only)
- `TestBatteriesManagement` - Manage test batteries with analyses grouping (admin-only)
- `BatteryFormDialog` - Create/edit battery dialog with analysis selector
- `AnalysisSelector` - Multi-select component for adding analyses to batteries with sequence/optional controls
- `CustomFieldsManagement` - Manage custom attribute configurations (Post-MVP, admin-only)
- `CustomFieldDialog` - Create/edit custom attribute configuration dialog
- `UsersManagement` - Manage users (CRUD operations, admin-only)
- `RolesManagement` - Manage roles and permissions (admin-only)

### Layout Components
- `MainLayout` - Unified layout wrapper with sidebar and top AppBar for all authenticated routes
- `Sidebar` - Persistent sidebar navigation with permission-based menu items and collapsible admin accordion
- `Logo` - Application logo component (clickable, navigates to dashboard)

### Shared Components
- `UserContext` - Authentication and permission management
- `CustomAttributeField` - Reusable component for rendering custom attribute fields dynamically (text, number, date, boolean, select)

## API Integration

### Endpoints Used
- `POST /auth/login` - User authentication
- `GET /auth/me` - Current user information
- `GET /samples` - List samples with filtering
- `POST /samples` - Create new sample
- `PATCH /samples/{id}` - Update sample
- `GET /tests` - List tests
- `POST /tests` - Create test assignment
- `GET /containers` - List containers
- `POST /containers` - Create container instance
- `GET /containers/types` - Get container types (public lookup)
- `POST /containers/types` - Create container type (admin)
- `PATCH /containers/types/{id}` - Update container type (admin)
- `POST /contents` - Link sample to container
- `GET /analyses` - List available analyses
- `GET /test-batteries` - List test batteries
- `GET /lists` - Get all lists with entries
- `GET /lists/{name}/entries` - Get lookup data
- `POST /lists` - Create list (admin)
- `POST /lists/{name}/entries` - Add entry to list (admin)
- `GET /units` - Get measurement units (`is_base` when multiplier is 1)
- `POST /units`, `PATCH /units/{id}`, `DELETE /units/{id}` - Unit CRUD (`config:edit`; delete soft-deactivates)
- `POST /units/{id}/base` - Make this unit the base and rescale the others (`config:edit`)
- `GET /projects` - Get user projects
- `GET /batches` - List batches
- `POST /batches` - Create batch (with cross-project and QC support)
- `POST /batches/validate-compatibility` - Validate container compatibility
- `POST /results/batch` - Enter batch results
- `GET /test-batteries` - List test batteries
- `GET /client-projects` - List client projects
- `GET/POST/PATCH/DELETE /v1/experiment-templates` - Experiment templates (requires `experiment:manage`)
- `GET/POST/PATCH /v1/experiments` - Experiments (requires `experiment:manage`)
- `GET/POST/PATCH/DELETE /v1/eln-processes` (+ steps, samples, instantiate, advance) - ELN multi-step processes (requires `experiment:manage`; Phase 1 API via `apiService`)
- `POST /v1/sop-parse`, `GET /v1/sop-parse/{job_id}`, `POST /v1/sop-parse/{job_id}/apply` - SOP extraction jobs (requires `experiment:manage`)
- `GET /admin/custom-attributes` - List custom attribute configs (admin)
- `POST /admin/custom-attributes` - Create custom attribute config (admin)
- `PATCH /admin/custom-attributes/{id}` - Update custom attribute config (admin)
- `DELETE /admin/custom-attributes/{id}` - Delete custom attribute config (admin)

### Error Handling
- Global error handling with user-friendly messages
- Form validation with real-time feedback
- Network error recovery
- Authentication error handling

## Testing

### Test Coverage
- Component rendering tests
- Form submission tests
- User interaction tests
- API integration tests
- Error handling tests

### Running Tests
```bash
npm test
```

### Test Structure
- Unit tests for individual components
- Integration tests for user workflows
- Mock API responses for consistent testing
- Accessibility testing with screen readers

## Development

### Prerequisites
- Node.js 18+
- npm or yarn
- Backend API running on localhost:8000

### Setup
```bash
npm install
npm start
```

### Environment Variables
```env
REACT_APP_API_URL=http://localhost:8000
```

### Code Quality
- ESLint for code linting
- TypeScript for type safety
- Prettier for code formatting
- Husky for pre-commit hooks

## Deployment

### Build
```bash
npm run build
```

### Docker
The frontend is containerized with Nginx for production serving.

### Environment Configuration
- Development: `npm start`
- Production: Built files served via Nginx
- API URL configurable via environment variables

## Navigation

NimbleLIMS uses a unified sidebar navigation system:

- **Sidebar**: Persistent left sidebar (240px) with all navigation items
- **Permission-Based**: Menu items shown/hidden based on user permissions
- **Admin Accordion**: Collapsible admin section with submenu items
- **Top AppBar**: Dynamic page titles, back button for nested routes, user info, logout
- **Responsive**: Permanent drawer on desktop, temporary drawer on mobile

See [manuals/HOWTO.md](../manuals/HOWTO.md) for the lab path. [manuals/navigation.md](../manuals/navigation.md) has the full sidebar map.

## User Workflows

### Sample receive workflow
1. Click **Receive** in sidebar (requires `sample:create`)
2. Set sticky sample type, project, and 1×1 container type
3. Scan primary barcode; optionally add more barcodes for the same sample
4. Receive; stay on the page for the next tube

### Container Management Workflow
1. Click "Containers" in sidebar (requires `sample:update` permission)
2. Create new container with type and specifications
3. Add samples to container with concentration/amount
4. Manage container contents
5. Track container hierarchy

### Dashboard Workflow
1. View sample summary statistics
2. Filter samples by status/project
3. Track sample progress
4. Monitor test assignments

### Admin Configuration Workflow
1. Click "Admin" accordion in sidebar (requires `config:edit` permission)
2. Accordion expands to show admin submenu items
3. Select admin section (e.g., "Lists Management", "Analyses Management")
4. Manage configuration items via CRUD operations
5. Use back button in AppBar for nested routes (e.g., Analysis Analytes Configuration)

## Security Considerations

### Authentication
- JWT tokens stored in localStorage
- Automatic token refresh
- Secure logout with token cleanup

### Authorization
- Role-based component rendering
- Permission-based feature access
- Client data isolation

### Data Protection
- Input validation and sanitization
- XSS protection
- CSRF token handling
- Secure API communication

## Performance

### Optimization
- Code splitting for route-based loading
- Lazy loading for heavy components
- Memoization for expensive calculations
- Efficient re-rendering with React.memo

### Monitoring
- Error boundary implementation
- Performance metrics tracking
- User interaction analytics
- API response time monitoring
