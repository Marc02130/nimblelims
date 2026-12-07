# UAT Scripts: Security and RBAC

## Overview

This document contains User Acceptance Testing (UAT) scripts for security and Role-Based Access Control (RBAC) in NimbleLIMS. These scripts validate authentication, authorization, and data isolation as defined in:

- **User Stories**: US-12 (User Authentication), US-13 (Role-Based Access Control), US-14 (Project and Client Data Isolation)
- **PRD**: Section 3.1 (Security and Auth)
- **Technical Document**: `technical-accessioning-to-reporting.md` (RLS policies)
- **Schema**: `role_permissions` junction table, `project_users` junction table, RLS policies

## Test Environment Setup

### Prerequisites
- NimbleLIMS application running (backend and frontend)
- Database seeded with:
  - Roles: Administrator, Lab Manager, Lab Technician, Client
  - Permissions: All 13 core permissions (see Reference Documentation for full list)
  - Role-permission mappings via `role_permissions` junction table
  - At least one user per role with appropriate permissions
  - At least one client user with `client_id` set
  - At least two projects (one accessible to client, one not)
  - At least one sample in accessible project
  - At least one sample in inaccessible project
- Test user accounts:
  - Client user with `client_id` set to specific client (not System), read permissions only (`sample:read`, `test:read`, `result:read`, `project:read`, `batch:read`; migration 0136). No `test:assign`, `result:review`, or `project:manage`
  - Administrator user (for comparison)
  - Lab Technician user (seeded as `lab-tech` with `client_id = System_client_id`, full lab technician permissions)
  - Lab Manager user (seeded as `lab-manager` with `client_id = System_client_id`)

---

## Test Case 1: Login/Logout - JWT Token Authentication

### Test Case ID
TC-AUTH-LOGIN-001

### Description
Verify user authentication with username/password, JWT token generation, token validation, and logout functionality.

### Preconditions

| Item | Value |
|------|-------|
| **User Account Exists** | At least one user account exists in database:<br>- Username: `testuser`<br>- Password: `testpassword`<br>- Active: `true`<br>- Role assigned with permissions |
| **Database Seeded** | Roles and permissions seeded via migrations |
| **No Active Session** | User not currently logged in |

### Test Steps

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to login page (e.g., `/login`) | Login form loads with username and password fields |
| 2 | **Enter Credentials** | |
| 2.1 | Enter username: `testuser` | Field accepts input |
| 2.2 | Enter password: `testpassword` | Field accepts input (password masked) |
| 2.3 | Click "Login" button | Form submits, loading spinner shown |
| 3 | Wait for API response | Success response received |
| 4 | **Verify Login Response** | |
| 4.1 | Verify JWT token received | Response contains `access_token` field (JWT string) |
| 4.2 | Verify user information | Response contains:<br>- `user_id`: UUID<br>- `username`: "testuser"<br>- `email`: user's email<br>- `role`: role name (e.g., "Lab Technician")<br>- `permissions`: array of permission strings |
| 4.3 | Verify session cookies | `nimble_access` (HttpOnly) + `nimble_csrf` set; **no** `localStorage.token` (P4 / S10) |
| 4.4 | Verify token added to API requests | Authorization header set: `Bearer {token}` |
| 5 | **Verify Token Validation** | |
| 5.1 | Make authenticated API call: GET `/auth/me` | API call succeeds (HTTP 200) |
| 5.2 | Verify user information returned | Response contains current user details |
| 5.3 | Verify `last_login` updated | User's `last_login` field updated in database |
| 6 | **Test Logout** | |
| 6.1 | Click "Logout" button or navigate to logout | Logout action triggered |
| 6.2 | Verify session cleared | Auth cookies cleared; no `localStorage.token` |
| 6.3 | Verify API token cleared | Authorization header no longer sent |
| 6.4 | Verify redirect to login | User redirected to login page |
| 6.5 | Attempt authenticated API call: GET `/auth/me` | API call fails (HTTP 401 Unauthorized) |

### Expected Results

| Category | Expected Outcome |
|----------|------------------|
| **API Call** | POST `/auth/login` called with:<br>```json
{
  "username": "testuser",
  "password": "testpassword"
}
``` |
| **Backend Processing** | 1. **User Lookup**:<br>   - Query user by username<br>   - Return 401 if user not found<br>2. **Password Verification**:<br>   - Verify password using bcrypt<br>   - Return 401 if password incorrect<br>3. **Active Check**:<br>   - Verify user is active<br>   - Return 401 if user inactive<br>4. **Permission Retrieval**:<br>   - Get user permissions via `role_permissions` junction<br>   - Query: `SELECT p.name FROM permissions p JOIN role_permissions rp ON p.id = rp.permission_id WHERE rp.role_id = {user.role_id}`<br>5. **JWT Token Creation**:<br>   - Create access token with payload:<br>     - `sub`: user.id (UUID as string)<br>     - `username`: user.username<br>     - `role`: user.role.name<br>     - `permissions`: array of permission strings<br>     - `exp`: expiration timestamp<br>   - Sign with SECRET_KEY using HS256 algorithm<br>6. **Update last_login**:<br>   - Set `user.last_login` = current timestamp<br>   - Commit to database<br>7. **Set RLS Context**:<br>   - Call `set_current_user_id(user.id, db)` for RLS |
| **Login Response** | ```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer",
  "user_id": "uuid",
  "username": "testuser",
  "email": "test@example.com",
  "role": "Lab Technician",
  "permissions": ["sample:create", "sample:read", "sample:update", "test:assign", "test:update", "result:enter", "batch:manage", "batch:read"]
}
```<br>- HTTP 200 OK |
| **Token Storage** | - SPA: JWT in httpOnly `nimble_access` cookie + `nimble_csrf` double-submit (P4)<br>- Scripts may still use `Authorization: Bearer` from login JSON<br>- Mutating cookie-auth requests send `X-CSRF-Token` |
| **Token Validation** | - GET `/auth/me` endpoint validates token:<br>   - Decode JWT token<br>   - Verify signature with SECRET_KEY<br>   - Check expiration<br>   - Return user information if valid<br>   - Return 401 if invalid/expired |
| **Logout** | - `POST /auth/logout` clears cookies<br> - User redirected to login page<br> - Subsequent `/auth/me` returns 401 |

### Test Steps - Invalid Credentials (Negative Test)

| Step | Action | Expected Result |
|------|--------|-----------------|
| 7 | **Test Invalid Username** | |
| 7.1 | Enter username: `nonexistent` | Field accepts input |
| 7.2 | Enter password: `testpassword` | Field accepts input |
| 7.3 | Click "Login" | Form submits |
| 7.4 | Verify error response | HTTP 401 Unauthorized:<br>- Error message: "Incorrect username or password" |
| 8 | **Test Invalid Password** | |
| 8.1 | Enter username: `testuser` | Field accepts input |
| 8.2 | Enter password: `wrongpassword` | Field accepts input |
| 8.3 | Click "Login" | Form submits |
| 8.4 | Verify error response | HTTP 401 Unauthorized:<br>- Error message: "Incorrect username or password" |
| 9 | **Test Inactive User** | |
| 9.1 | Set user active = false in database | User deactivated |
| 9.2 | Attempt login with valid credentials | Form submits |
| 9.3 | Verify error response | HTTP 401 Unauthorized:<br>- Error message: "Incorrect username or password" (same as steps 7.4 and 8.4)<br>- Header: `WWW-Authenticate: Bearer`<br>- The response must not reveal that the password matched |
| 9.4 | Repeat step 9.2 more than `LOGIN_MAX_FAILURES` times from the same address | Attempts count toward lockout like a wrong password; HTTP 429 `login_locked` once the limit is reached |

### Expected Results - Invalid Credentials

| Category | Expected Outcome |
|----------|------------------|
| **Error Response** | - HTTP 401 Unauthorized<br>- Error message: "Incorrect username or password" for unknown usernames, wrong passwords, and inactive accounts alike<br>- Header: `WWW-Authenticate: Bearer`<br>- No token returned |
| **UI Feedback** | - Error message displayed on login form<br>- User remains on login page<br>- No token stored |

### Pass/Fail Criteria

| Criteria | Pass | Fail |
|----------|------|------|
| Login succeeds with valid credentials | ✓ | ✗ |
| JWT token received in response | ✓ | ✗ |
| Token contains user_id, username, role, permissions | ✓ | ✗ |
| Session cookies (httpOnly access); no localStorage JWT | ✓ | ✗ |
| Token added to API requests | ✓ | ✗ |
| GET /auth/me succeeds with valid token | ✓ | ✗ |
| last_login updated in database | ✓ | ✗ |
| Logout removes token | ✓ | ✗ |
| Invalid credentials return 401 | ✓ | ✗ |
| Inactive user cannot login | ✓ | ✗ |

### Test Result
- [ ] **PASS** - All criteria met
- [ ] **FAIL** - One or more criteria not met

**Notes**: _________________________________________________________

---

## Test Case 2: Permission Denial - RBAC Enforcement

### Test Case ID
TC-RBAC-PERMISSION-002

### Description
Verify that users without required permissions are denied access to protected endpoints, with appropriate 403 Forbidden responses.

### Preconditions

| Item | Value |
|------|-------|
| **User Role** | Lab Technician |
| **User Permissions** | Lab Technician has: `sample:create`, `sample:read`, `sample:update`, `test:assign`, `test:update`, `result:enter`, `batch:manage`, `batch:read`<br>Lab Technician does NOT have: `config:edit`, `result:review`, `user:manage`, `role:manage`, `project:manage` |
| **Role-Permission Mapping** | `role_permissions` junction table configured correctly per migration 0004 |
| **User Logged In** | User successfully authenticated with valid JWT token |
| **List Exists** | At least one list exists for configuration edit test |

### Test Steps

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Log in as Lab Technician (`lab-tech` user) | User authenticated, token received with Lab Technician permissions |
| 2 | **Verify Route Protection (UI Redirect)** | |
| 2.1 | Navigate directly to `/admin/lists` via URL bar | User is redirected to `/dashboard` (route requires `config:edit`) |
| 2.1a | Navigate directly to `/admin/name-templates` via URL bar (no `config:edit`) | User is redirected to `/dashboard` |
| 2.1b | Navigate directly to `/admin/custom-attributes` via URL bar (no `config:edit`) | User is redirected to `/dashboard` |
| 2.1c | Call POST `/admin/sequences/sample/start` with body `{"start_value": 1}` without admin token | HTTP 401 or 403 (sequence start requires `config:edit`) |
| 2.2 | Navigate directly to `/admin` via URL bar | User is redirected to `/dashboard` |
| 2.3 | Verify sidebar does not show Admin section | Admin accordion not visible (no `config:edit` permission) |
| 3 | **Test Allowed Action (Sample Creation)** | |
| 3.1 | Navigate to Receive (`/receive`) | Page loads (user has `sample:create` permission). `/accessioning` redirects here. |
| 3.2 | Fill in sample creation form with valid data | Form accepts input |
| 3.3 | Submit the form | Action succeeds (HTTP 201 Created) |
| 3.4 | Verify sample created | Sample appears in samples list |
| 4 | **Test API Permission Denial (Browser DevTools)** | |
| 4.1 | Open browser DevTools (F12) → Network tab | DevTools opens |
| 4.2 | Copy the Authorization header from any successful request | Bearer token obtained |
| 4.3 | Open DevTools Console and run:<br>`fetch('/api/lists', {method: 'POST', headers: {'Authorization': 'Bearer YOUR_TOKEN', 'Content-Type': 'application/json'}, body: JSON.stringify({name: 'test_denied', description: 'test'})}).then(r => console.log(r.status))` | API call made |
| 4.4 | Verify response status | HTTP 403 Forbidden returned |

### Expected Results

| Category | Expected Outcome |
|----------|------------------|
| **Route Protection** | - Frontend routes check `hasPermission('config:edit')` before rendering admin pages<br>- Users without permission are automatically redirected to `/dashboard`<br>- No error message shown (seamless redirect) |
| **Sidebar Visibility** | - Admin section hidden from users without `config:edit` permission<br>- Lab Technician sees: Dashboard, Receive, Samples, Tests, Containers, Batches, Results, Help |
| **Allowed Action** | - User can access `/receive` (requires `sample:create`)<br>- Atomic receive succeeds (HTTP 201) or legacy create path<br>- Sample appears in samples list |
| **API Permission Denial** | - Direct API call to POST `/lists` returns HTTP 403<br>- Response body: `{"detail": "Permission 'config:edit' required"}`<br>- Backend correctly blocks unauthorized actions even if UI is bypassed |
| **Backend Processing** | 1. **Token Validation**: JWT verified and decoded<br>2. **Permission Check**: `require_permission("config:edit")` queries user's role permissions<br>3. **Denial**: Permission not found → HTTPException 403 raised |

### Test Steps - Administrator Access (Positive Test)

| Step | Action | Expected Result |
|------|--------|-----------------|
| 6 | **Test Administrator Access** | |
| 6.1 | Log in as Administrator | User authenticated |
| 6.2 | Verify Administrator has all permissions | Administrator role has all 13 permissions via `role_permissions` |
| 6.3 | Attempt list creation | Action succeeds (HTTP 201) |
| 6.4 | Verify list created | List record created in database |

### Expected Results - Administrator Access

| Category | Expected Outcome |
|----------|------------------|
| **Administrator Permissions** | - Administrator role has all permissions via `role_permissions` junction<br>- Includes `config:edit` permission |
| **List Creation** | - List creation succeeds<br>- List record created in database |

### Pass/Fail Criteria

| Criteria | Pass | Fail |
|----------|------|------|
| Lab Technician denied access to config:edit endpoint | ✓ | ✗ |
| HTTP 403 Forbidden returned | ✓ | ✗ |
| Error message is clear and informative | ✓ | ✗ |
| No data created/modified by unauthorized user | ✓ | ✗ |
| Lab Technician can create samples (has sample:create) | ✓ | ✗ |
| Administrator can access all endpoints | ✓ | ✗ |
| Permission check uses role_permissions junction | ✓ | ✗ |

### Test Result
- [ ] **PASS** - All criteria met
- [ ] **FAIL** - One or more criteria not met

**Notes**: _________________________________________________________

---

## Test Case 3: Client Isolation - RLS on Projects

### Test Case ID
TC-RLS-CLIENT-ISOLATION-003

### Description
Verify that client users can only access their own projects, samples, and results via Row-Level Security (RLS) policies, with data isolation enforced at the database level.

### Preconditions

| Item | Value |
|------|-------|
| **User Role** | Client |
| **User client_id** | Client user has `client_id` set (e.g., "Client Alpha" UUID) |
| **User Permissions** | Client user has read permissions only: `sample:read`, `test:read`, `result:read`, `project:read`, `batch:read` (migration 0136). No `test:assign`, `result:review`, or `project:manage` |
| **Projects Exist** | At least two projects exist:<br>- Project Alpha: `client_id` = Client Alpha UUID (accessible)<br>- Project Beta: `client_id` = Client Beta UUID (inaccessible) |
| **Samples Exist** | At least one sample in Project Alpha (accessible)<br>At least one sample in Project Beta (inaccessible) |
| **RLS Enabled** | RLS policies enabled on `samples`, `projects`, `tests`, `results` tables |
| **User Logged In** | Client user successfully authenticated with valid JWT token |

### Test Steps

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Log in as Client user | User authenticated, token received |
| 2 | **Verify Project Access** | |
| 2.1 | Navigate to `/projects` route | Projects list page loads |
| 2.2 | Verify projects displayed | Only Project Alpha visible (client's project)<br>Project Beta NOT visible |
| 2.3 | Click on Project Alpha | Project details view opens |
| 2.4 | Attempt to access Project Beta directly: GET `/projects/{project_beta_uuid}` | API call made |
| 2.5 | Verify access denied | HTTP 403 Forbidden or 404 Not Found (RLS hides record) |
| 3 | **Verify Sample Access** | |
| 3.1 | Navigate to `/samples` route | Samples Management page loads |
| 3.2 | Verify samples displayed | Only samples from Project Alpha visible<br>Samples from Project Beta NOT visible |
| 3.3 | Click on sample from Project Alpha | Sample details view opens |
| 3.4 | Attempt to access sample from Project Beta directly: GET `/samples/{sample_beta_uuid}` | API call made |
| 3.5 | Verify access denied | HTTP 403 Forbidden or 404 Not Found |
| 4 | **Verify RLS Enforcement** | |
| 4.1 | Make API call: GET `/samples` | API call succeeds (HTTP 200) |
| 4.2 | Verify response filtered | Response contains only samples from accessible projects |
| 4.3 | Verify database query | Database query automatically filtered by RLS policy:<br>- `samples_access` policy checks `has_project_access(project_id)`<br>- Policy returns only rows where user has access |
| 5 | **Verify Client Is Read-Only** | |
| 5.1 | On `/projects` and `/client-projects` | Lists load; no Create, Edit, or Delete controls |
| 5.2 | API: POST `/tests/` and POST `/tests/assign` on a Project Alpha sample | HTTP 403; no test row created |
| 5.3 | API: PATCH `/tests/{id}/review` on a Project Alpha test | HTTP 403; test status, `review_date`, and sample status unchanged |
| 5.4 | API: POST `/projects`, PATCH and DELETE `/projects/{project_alpha_uuid}` | HTTP 403; project unchanged and still active |
| 5.5 | API: POST `/client-projects`, PATCH and DELETE `/client-projects/{id}` for Client Alpha | HTTP 403; client project unchanged and still active |

### Expected Results

| Category | Expected Outcome |
|----------|------------------|
| **RLS Policies** | RLS policies enabled on tables:<br>1. **samples_access policy**:<br>   ```sql
   CREATE POLICY samples_access ON samples
   FOR ALL
   USING (
       is_admin() OR has_project_access(project_id)
   );
   ```<br>2. **projects_access policy**:<br>   ```sql
   CREATE POLICY projects_access ON projects
   FOR ALL
   USING (
       is_admin() OR has_project_access(id)
   );
   ```<br>3. **tests_access policy**:<br>   - Checks access via sample's project<br>4. **results_access policy**:<br>   - Checks access via test → sample → project |
| **has_project_access() Function** | Function checks client access with System client support:<br>```sql
CREATE OR REPLACE FUNCTION has_project_access(project_uuid UUID)
RETURNS BOOLEAN AS $$
DECLARE
    project_client_id UUID;
    user_client_id UUID;
    system_client_id UUID;
BEGIN
    -- Admin users can access all projects
    IF is_admin() THEN
        RETURN TRUE;
    END IF;
    
    -- System client ID: '00000000-0000-0000-0000-000000000001'
    system_client_id := '00000000-0000-0000-0000-000000000001'::UUID;
    
    -- Get user's client_id
    SELECT u.client_id INTO user_client_id
    FROM users u
    WHERE u.id = current_user_id();
    
    -- If user is associated with System client, grant full access (lab employees)
    IF user_client_id = system_client_id THEN
        RETURN TRUE;
    END IF;
    
    -- Get the project's client_id
    SELECT p.client_id INTO project_client_id
    FROM projects p
    WHERE p.id = project_uuid;
    
    -- Check if user's client_id matches project's client_id
    IF user_client_id IS NOT NULL AND project_client_id = user_client_id THEN
        RETURN TRUE;
    END IF;
    
    -- Fall back to project_users check (for granular grants)
    RETURN EXISTS (
        SELECT 1 FROM project_users pu
        WHERE pu.project_id = project_uuid
        AND pu.user_id = current_user_id()
    );
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;
``` |
| **Database Queries** | - All queries automatically filtered by RLS:<br>  - `SELECT * FROM samples` → Returns only accessible samples<br>  - `SELECT * FROM projects` → Returns only accessible projects<br>  - `SELECT * FROM tests` → Returns only tests for accessible samples<br>  - `SELECT * FROM results` → Returns only results for accessible tests |
| **API Responses** | - GET `/projects`: Returns only accessible projects<br>- GET `/samples`: Returns only samples from accessible projects<br>- GET `/samples/{id}`: Returns 403 or 404 for inaccessible samples<br>- GET `/tests`: Returns only tests for accessible samples<br>- GET `/results`: Returns only results for accessible tests |
| **UI Display** | - Projects list shows only accessible projects<br>- Samples list shows only accessible samples<br>- Inaccessible data not visible in UI<br>- Direct access attempts show error message |

### Test Steps - Lab Technician Access (Comparison)

| Step | Action | Expected Result |
|------|--------|-----------------|
| 5 | **Test Lab Technician Access** | |
| 5.1 | Log in as Lab Technician | User authenticated |
| 5.2 | Verify Lab Technician has project access via `project_users` | Lab Technician has entry in `project_users` junction for Project Alpha |
| 5.3 | Navigate to `/projects` route | Projects list loads |
| 5.4 | Verify projects displayed | Project Alpha visible (via `project_users`)<br>Project Beta NOT visible (no `project_users` entry) |
| 5.5 | Verify RLS enforcement | RLS uses `project_users` check for lab technicians |

### Expected Results - Lab Technician Access

| Category | Expected Outcome |
|----------|------------------|
| **project_users Junction** | - Lab Technician has entry in `project_users` table:<br>  - `project_id` = Project Alpha UUID<br>  - `user_id` = Lab Technician UUID |
| **RLS Access** | - `has_project_access()` function checks `project_users` junction for lab technicians<br>- Lab Technician can access Project Alpha<br>- Lab Technician cannot access Project Beta (no junction entry) |

### Pass/Fail Criteria

| Criteria | Pass | Fail |
|----------|------|------|
| Client user sees only own projects | ✓ | ✗ |
| Client user sees only own samples | ✓ | ✗ |
| RLS policies enabled on tables | ✓ | ✗ |
| has_project_access() function works correctly | ✓ | ✗ |
| Database queries filtered by RLS | ✓ | ✗ |
| Direct access to inaccessible data returns 403/404 | ✓ | ✗ |
| Lab Technician access via project_users works | ✓ | ✗ |
| Administrator can access all data | ✓ | ✗ |

### Test Result
- [ ] **PASS** - All criteria met
- [ ] **FAIL** - One or more criteria not met

**Notes**: _________________________________________________________

---

## Test Case 4: Account Administration Cannot Grant More Than the Caller Holds

### Test Case ID
TC-RBAC-ACCOUNT-ADMIN-001

### Description
Verify that `config:edit` alone cannot create, change, or deactivate users, and that a `user:manage` holder cannot give anyone (including themselves) a permission, a privileged role name, or a client scope they do not hold.

### Preconditions

| Item | Value |
|------|-------|
| **Configuration Editor** | `config-editor` (migration 0088): `config:edit` plus read permissions, no `user:manage`. Password set by `seed_dev_passwords.py --apply --secrets-out PATH` |
| **Narrow user manager** | A role with only `user:manage` and `sample:read`, and one user in it on the System client |
| **Administrator** | Seeded `admin` |

### Test Steps

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Log in as `config-editor`. Open Admin → Users | The list loads. No **Create User**, **Edit**, or **Delete** actions are shown |
| 2 | As `config-editor`, `PATCH /users/{admin_id}` with a new password | **403** `Permission 'user:manage' required`. Administrator can still log in with the old password |
| 3 | As `config-editor`, `PATCH /users/{own_id}` with the Administrator `role_id` | **403**. `GET /auth/me` still shows the Configuration Editor role |
| 4 | As `config-editor`, `POST /users` with any role | **403**. No user row is created |
| 5 | As `config-editor`, `PATCH /roles/{administrator_role_id}` with a new name, then `PATCH /roles/{own_role_id}` with name `Administrator` | Both **403** (`Only a user whose role is at least 'Administrator' ...`). Role names are unchanged |
| 6 | As `config-editor`, `PUT /roles/{own_role_id}/permissions` adding `user:manage` | **403** `Cannot grant permissions you do not hold: user:manage`. Role permissions unchanged |
| 7 | As `config-editor`, `PUT /roles/{bench_role_id}/permissions` with only permissions `config-editor` holds | **200** |
| 8 | As `config-editor`, `PUT /roles/{administrator_role_id}/permissions` with only permissions `config-editor` holds, then with `[]`. Repeat with `{lab_manager_role_id}` | **403** each time (`Only a user whose role is at least 'Administrator' ...` / `'Lab Manager'`). `GET /roles/{id}/permissions` for both roles is unchanged; `admin` still sees **Users** and schema editing |
| 9 | Log in as the narrow user manager. `PATCH /users/{admin_id}` with a new password, a new email, or `active: false` | **403** each time (`Role 'Administrator' has permissions you do not hold: ...`). Administrator row unchanged |
| 10 | As the narrow user manager, `PATCH /users/{bench_user_id}` with the Lab Manager `role_id` | **403**. Bench user's role unchanged |
| 11 | As the narrow user manager, reset the password of a user whose role holds only `sample:read` | **200**. That user must change password at next login; their old session returns **401** |
| 12 | As `admin`, create a user, change a role, reset a password | All succeed as before |

### Pass/Fail Criteria

| Criteria | Pass | Fail |
|----------|------|------|
| `config:edit` alone cannot write users | ✓ | ✗ |
| `config:edit` cannot rename a role to or from a privileged role name | ✓ | ✗ |
| Role permission replacement never adds a permission the caller lacks | ✓ | ✗ |
| Role permission replacement never narrows a role whose name ranks above the caller | ✓ | ✗ |
| `user:manage` cannot act on an account with more access than the caller | ✓ | ✗ |
| `user:manage` cannot assign a role with more access than the caller | ✓ | ✗ |
| Administrator account administration still works | ✓ | ✗ |

### Test Result
- [ ] **PASS** - All criteria met
- [ ] **FAIL** - One or more criteria not met

**Notes**: _________________________________________________________

---

## Test Case 5: Step Accepted-Sample-Type Lists Stay Inside the Lab

### Test Case ID
TC-RBAC-STEP-TYPES-001

### Description
Verify that a process-definition step's accepted sample types can be read only with `experiment:manage`, only through the definition that owns the step, and that the table policy (migration `0124_step_types_policies`) hides the rows from client and no-permission sessions.

### Preconditions

| Item | Value |
|------|-------|
| **Process definitions** | Definition A with a LIMS Run step whose accepted types are set; Definition B with its own step |
| **Routing map** | One row whose chain starts with Definition A, so `GET /v1/routing-map` returns an `asked_for_step_id` |
| **Users** | `client`, `config-editor`, `lab-tech`, `admin` |

### Test Steps

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | As `client`, `GET /v1/routing-map` and copy an `asked_for_step_id` | **200** |
| 2 | As `client`, `GET /v1/eln-process-definitions/{A}/steps/{step}/accepted-sample-types`, then the same with `{B}` | **403** both times. No sample-type id in the body |
| 3 | As `config-editor`, repeat step 2 with `{A}` | **403** `Permission 'experiment:manage' required` |
| 4 | As `lab-tech`, repeat step 2 with `{A}` | **200** with the step's `sample_type_ids` |
| 5 | As `lab-tech`, `GET` with `{B}` and Definition A's step id | **404** `Process definition step not found` |
| 6 | As `lab-tech`, `PUT` the list with `{B}` and Definition A's step id | **404**. Definition A's list unchanged |
| 7 | As `config-editor`, save a routing-map row that chains Definition A | Save succeeds or refuses on handoff rules as before (the policy still lets `config:edit` read the lists) |
| 8 | In `psql`, `SET ROLE lims_app`, set `app.current_user_id` to a Client user, then `SELECT` from `eln_process_definition_step_accepted_sample_types` | 0 rows. Same with the setting blank. A Lab Technician id sees the rows |

### Pass/Fail Criteria

| Criteria | Pass | Fail |
|----------|------|------|
| Client and `config:edit`-only users cannot read the allow-list through the API | ✓ | ✗ |
| The step must belong to the definition in the path | ✓ | ✗ |
| Client, no-permission, and unset sessions cannot select or write the rows | ✓ | ✗ |
| Lab roles still read and replace the allow-list; routing-map saves still work | ✓ | ✗ |

### Test Result
- [ ] **PASS** - All criteria met
- [ ] **FAIL** - One or more criteria not met

**Notes**: _________________________________________________________

---

## Test Case 6: Analyte Instrument Synonyms Stay Inside the Lab

### Test Case ID
TC-RBAC-ANALYTE-ALIASES-001

### Description
Verify that analyte aliases (instrument / contract-lab column synonyms) are returned only to users whose stored role holds `config:edit`, `test:configure`, `analysis:manage`, or `result:enter`. Client portal and no-permission sessions still read the analyte catalog, but every `aliases` list is empty and `GET /analytes/{id}/aliases` is refused.

### Preconditions

| Item | Value |
|------|-------|
| **Analytes** | Analyte A (active) with alias `ALIAS-A`; Analyte B (inactive) with alias `ALIAS-B` |
| **Users** | `client`, `lab-tech`, `admin` |

### Test Steps

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | As `client`, `GET /analytes?page=1&size=100` and copy Analyte A's id | **200**. Every row has `aliases: []`. `ALIAS-A` is not in the body |
| 2 | As `client`, `GET /analytes?page=1&size=100&active=false`, then `GET /analytes/{A}` and `GET /analytes/{B}` | `aliases: []` on every row. Neither alias appears in any body |
| 3 | As `client`, `GET /analytes/{A}/aliases`, then `{B}` | **403** both times. No alias in the body |
| 4 | As `client`, send a token whose `permissions` claim lists `config:edit`, then repeat step 3 | **403**. Permissions come from the stored role, not the token |
| 5 | As `client`, `POST /analytes/{A}/aliases` and `DELETE /analytes/{A}/aliases/{alias_id}` | **403** both times. Alias rows unchanged |
| 6 | As `lab-tech`, `GET /analytes/{A}/aliases` and `GET /analytes/{A}` | **200**. `ALIAS-A` returned on both |
| 7 | As `admin`, open **Admin → Analytes**, edit Analyte A | The form lists `ALIAS-A`; add/remove still works |

### Pass/Fail Criteria

| Criteria | Pass | Fail |
|----------|------|------|
| Client and no-permission users never receive alias strings from any analyte read | ✓ | ✗ |
| A forged permission claim in the token does not unlock aliases | ✓ | ✗ |
| Lab roles and analyte administrators still read aliases | ✓ | ✗ |
| Alias create/delete stays on the configuration permissions | ✓ | ✗ |

### Test Result
- [ ] **PASS** - All criteria met
- [ ] **FAIL** - One or more criteria not met

**Notes**: _________________________________________________________

---

## Test Case 7: Lab Roles Read but Do Not Change Shared Process Definitions

### Test Case ID
TC-RBAC-PROCESS-DEF-CATALOG-001

### Description
Verify that every lab role can read and instantiate the shared process-definition catalog, but changing an existing definition (rename, description, deactivate, add step) needs `config:edit`, through the API and through the table policies (migration `0135_process_def_write_rls`).

### Preconditions

| Item | Value |
|------|-------|
| **Process definition** | Definition A created by `admin`, active, one step named `Extraction` |
| **Users** | `alice-tech` (Lab Technician, NovaBio client), `lab-tech` and `lab-manager` (System client), `client`, `admin` |

### Test Steps

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | As `alice-tech`, `GET /v1/eln-process-definitions` and `GET /v1/eln-process-definitions/{A}` | **200**. Definition A and its `Extraction` step are listed |
| 2 | As `alice-tech`, `PATCH /v1/eln-process-definitions/{A}` with a new `name`, then a new `description`, then `active: false` | **403** `Permission 'config:edit' required` each time. Definition A unchanged |
| 3 | As `alice-tech`, `POST /v1/eln-process-definitions/{A}/steps` with one of her own templates | **403**. Definition A still has only `Extraction` |
| 4 | Repeat steps 2–3 as `lab-tech` and as `lab-manager` | **403** each time. Definition A unchanged |
| 5 | As `alice-tech`, `POST /v1/eln-process-definitions/{A}/instantiate` | **201**. The new process has only the `Extraction` step |
| 6 | As `alice-tech`, `POST /v1/eln-process-definitions` with one step, then `POST /v1/eln-processes` with free-form `steps` | **201** both times. Later `PATCH` of her own definition is **403** |
| 7 | As `client`, `GET` and `PATCH /v1/eln-process-definitions/{A}` | **403** both times |
| 8 | As `admin`, `PATCH /v1/eln-process-definitions/{A}` with a new description, then add a step | **200** and **201** |
| 9 | In `psql`, `SET ROLE lims_app`, set `app.current_user_id` to `alice-tech`, then `UPDATE eln_process_definitions SET active = false WHERE id = '{A}'` and `INSERT` a step into Definition A | `UPDATE 0`. The `INSERT` fails with a row-level security error |

### Pass/Fail Criteria

| Criteria | Pass | Fail |
|----------|------|------|
| Every lab role can read and instantiate the catalog | ✓ | ✗ |
| Without `config:edit`, no lab role can rename, describe, deactivate, or add a step to an existing definition | ✓ | ✗ |
| The table policies refuse the same writes when the API is bypassed | ✓ | ✗ |
| Lab roles can still create new definitions and free-form processes | ✓ | ✗ |
| Administrator can still change the catalog | ✓ | ✗ |

### Test Result
- [ ] **PASS** - All criteria met
- [ ] **FAIL** - One or more criteria not met

**Notes**: _________________________________________________________

---

## Reference Documentation

### User Story US-12 (User Authentication)
- **As any** user
- **I want** to log in with username/password and verify email
- **So that** access is secure
- **Acceptance Criteria**:
  - No default access; admin grants roles/permissions
  - JWT token on login; last_login tracked
  - API: POST `/auth/login`, `/verify-email`

### User Story US-13 (Role-Based Access Control)
- **As an** Administrator
- **I want** to manage roles and granular permissions
- **So that** access is controlled
- **Acceptance Criteria**:
  - 13 permissions seeded via migrations (see Core Permissions below)
  - Roles: Admin (all), Lab Manager (review/manage/create), Lab Technician (create/enter/manage batches), Client (sample:read only)
  - API: CRUD `/roles`, `/permissions` (admin-only)
  - Note: `test:configure` is referenced in code but not yet in database; endpoints use `config:edit` as fallback

### User Story US-14 (Project and Client Data Isolation)
- **As a** Client
- **I want** to view only my projects/samples/results
- **So that** data privacy is maintained
- **Acceptance Criteria**:
  - Project_users junction for access grants
  - Filters: client_id on users; RLS in DB
  - API: All queries scoped by user context

### PRD Section 3.1 (Security and Auth)
- **RBAC**: 17 permissions (e.g., sample:create, result:enter, batch:manage)
- **User auth**: Username/password + email verification
- **Client isolation**: View own projects/samples only; project_users junction for access

### Technical Document (RLS Policies)
- **RLS Enabled Tables**: `samples`, `projects`, `tests`, `results`, `batches`, `client_projects`
- **RLS Functions**:
  - `is_admin()`: Checks if current user is Administrator
  - `has_project_access(project_uuid)`: Checks if user has access to project
    - **System client users** (`client_id = System_client_id`): Always returns TRUE (full access)
    - **Regular client users**: Checks if `user.client_id` matches `project.client_id`
    - **Lab technicians** (with System client): Full access via System client check
    - **Administrators**: Always returns TRUE
    - Falls back to `project_users` junction table for granular grants
- **RLS Policies**:
  - `samples_access`: `is_admin() OR has_project_access(project_id)`
  - `projects_access`: `is_admin() OR has_project_access(id)`
  - `tests_access`: Checks access via sample's project
  - `results_access`: Checks access via test → sample → project
  - `batches_access`: Checks access via batch_containers → containers → contents → samples → projects
  - `containers_access`: Checks access via contents → samples → projects
  - `client_projects_access`: 
    - **Administrators**: All client projects
    - **System client users** (lab employees): All active client projects (for sample creation workflows)
    - **Regular client users**: Client projects matching their `client_id`
- **SQLAlchemy RLS Implementation Note**: 
  - SQLAlchemy's `query.count()` wraps queries in subqueries which can break RLS evaluation
  - For Lab Technician/Manager roles accessing `client_projects`, the implementation uses `func.count()` directly instead of `query.count()` to avoid subquery wrapping
  - This ensures RLS policies are properly evaluated at the database level
- **Client Data Isolation**:
  - **System Client Users** (`client_id = '00000000-0000-0000-0000-000000000001'`): Full access to all data (lab employees)
  - **Regular Client Users**: Only data where `project.client_id = user.client_id`
  - **Administrators**: Full access regardless of client_id
  - **API Layer Validation**: Create/update operations validate `project.client_id` matches `user.client_id` (unless System/Admin)
  - **Frontend**: Conditionally adds `client_id` to query params for non-System clients (though RLS enforces this)
  - **Error Response**: `403 Forbidden` with message "Access denied: insufficient client permissions"
  
- **Samples Endpoint Access Control**:
  - The `GET /samples` endpoint relies entirely on RLS policies for access control
  - No Python-level filtering is applied - RLS automatically filters samples based on `has_project_access(project_id)`
  - **System client users** (lab employees): See all samples (full access)
  - **Client users**: See samples from projects where `project.client_id = user.client_id`
  - **Administrators**: See all samples
  - The session variable `app.current_user_id` is set via `set_current_user_id()` in `get_current_user()` dependency to enable RLS evaluation

### Schema
- **`role_permissions` junction table**:
  - `role_id`: UUID FK to `roles.id` (primary key)
  - `permission_id`: UUID FK to `permissions.id` (primary key)
  - Composite primary key: (role_id, permission_id)
- **`project_users` junction table**:
  - `project_id`: UUID FK to `projects.id` (primary key)
  - `user_id`: UUID FK to `users.id` (primary key)
  - `access_level`: UUID FK to `list_entries.id` (nullable)
  - `granted_at`: DateTime
  - `granted_by`: UUID FK to `users.id` (nullable)
  - Composite primary key: (project_id, user_id)
- **`users` table**:
  - `client_id`: UUID FK to `clients.id` (nullable)
  - `role_id`: UUID FK to `roles.id`
  - `password_hash`: String (bcrypt hashed)
  - `last_login`: DateTime (nullable)
  - `active`: Boolean
- **`roles` table**:
  - `name`: String (unique)
  - `description`: Text (nullable)
- **`permissions` table**:
  - `name`: String (unique)
  - `description`: Text (nullable)

### API Endpoints
- **POST `/auth/login`**: Authenticate user and return JWT token
  - Request: `{username, password}`
  - Response: `{access_token, token_type, user_id, username, email, role, permissions}`
- **GET `/auth/me`**: Get current user information (requires valid token)
- **POST `/samples`**: Create sample (requires `sample:create` permission)
- **GET `/samples`**: List samples (requires `sample:read` permission, filtered by RLS)
- **GET `/projects`**: List projects (requires `project:read` permission, filtered by RLS)

### Core Permissions (13 seeded in migration 0004)
```
user:manage, role:manage, config:edit, project:manage
sample:create, sample:read, sample:update
test:assign, test:update
result:enter, result:review
batch:manage, batch:read
```

### Role-Permission Matrix

| Permission | Administrator | Lab Manager | Lab Technician | Client |
|------------|--------------|-------------|----------------|--------|
| user:manage | ✓ | | | |
| role:manage | ✓ | | | |
| config:edit | ✓ | | | |
| project:manage | ✓ | ✓ | | |
| sample:create | ✓ | ✓ | ✓ | |
| sample:read | ✓ | ✓ | ✓ | ✓ |
| sample:update | ✓ | ✓ | ✓ | |
| test:assign | ✓ | ✓ | ✓ | |
| test:update | ✓ | ✓ | ✓ | |
| result:enter | ✓ | ✓ | ✓ | |
| result:review | ✓ | ✓ | | |
| batch:manage | ✓ | ✓ | ✓ | |
| batch:read | ✓ | ✓ | ✓ | |

---

## Test Execution Log

| Test Case | Tester | Date | Result | Notes |
|-----------|--------|------|--------|-------|
| TC-AUTH-LOGIN-001 | | | | |
| TC-RBAC-PERMISSION-002 | | | | |
| TC-RLS-CLIENT-ISOLATION-003 | | | | |
| TC-RLS-SYSTEM-CLIENT-004 | | | | |
| TC-FRONTEND-CLIENT-ISOLATION-005 | | | | |

---

## Appendix: Sample Test Data

### Seeded Users (from migration 0004)
- `admin` (Administrator, password: `DEV_SEED_ADMIN_PASSWORD`, all permissions)
- `lab-manager` (Lab Manager, password: `DEV_SEED_LAB_MANAGER_PASSWORD`, review/manage permissions)
- `lab-tech` (Lab Technician, password: `DEV_SEED_LAB_TECH_PASSWORD`, create/enter/manage permissions)

### Roles and Permissions Summary
| Role | Permissions |
|------|-------------|
| **Administrator** | All 13 permissions |
| **Lab Manager** | `project:manage`, `sample:create`, `sample:read`, `sample:update`, `test:assign`, `test:update`, `result:enter`, `result:review`, `batch:manage`, `batch:read` |
| **Lab Technician** | `sample:create`, `sample:read`, `sample:update`, `test:assign`, `test:update`, `result:enter`, `batch:manage`, `batch:read` |
| **Client** | `sample:read` only |

### Projects
- `Project Alpha` (`client_id` = Client Alpha UUID)
- `Project Beta` (`client_id` = Client Beta UUID)

### Samples
- `SAMPLE-ALPHA-001` (in Project Alpha, accessible to Client Alpha)
- `SAMPLE-BETA-001` (in Project Beta, not accessible to Client Alpha)

### Key Permissions for Testing
| Permission | Used For | Required By |
|------------|----------|-------------|
| `sample:create` | Creating samples | Receive (`/receive`) |
| `sample:read` | Viewing samples | All sample views |
| `sample:update` | Editing samples | Sample editing workflow |
| `config:edit` | Lists (`/admin/lists`), analyses. Custom Fields is not a configuration path; Schema mutate is `schema:edit` | Admin configuration |
| `result:enter` | Entering test results | Results entry workflow |
| `result:review` | Reviewing/approving results | Lab Manager review |
| `batch:manage` | Creating/managing batches | Batch workflow |
| `project:manage` | Managing projects | Project configuration |

