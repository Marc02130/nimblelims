import axios, { AxiosInstance, AxiosResponse } from 'axios';
import { isPublicAuthPath } from './publicAuthPath';
import { apiErrorText } from '../utils/apiErrorText';

// Use nginx proxy at /api/ which forwards to backend:8000
// This avoids CORS issues and works in Docker
const API_BASE_URL = process.env.REACT_APP_API_URL || '/api';

// System client ID constant (matches backend)
const SYSTEM_CLIENT_ID = '00000000-0000-0000-0000-000000000001';

/**
 * Helper function to conditionally add client_id to query params.
 * For non-System clients, adds client_id filter (backend RLS will also enforce this).
 * For System clients and Admins, relies entirely on backend RLS (no client_id filter).
 * 
 * @param filters - Existing filters object
 * @param userClientId - Current user's client_id
 * @param userRole - Current user's role
 * @returns Filters object with client_id added if needed
 */
export function addClientFilterIfNeeded(
  filters: Record<string, string | undefined> = {},
  userClientId?: string,
  userRole?: string
): Record<string, string | undefined> {
  // Admins and System client users see all data (rely on RLS)
  if (userRole === 'Administrator' || userClientId === SYSTEM_CLIENT_ID) {
    return filters;
  }
  
  // Regular client users: add client_id filter (though RLS will also enforce this)
  // This is optional but can help with UI clarity and performance hints
  if (userClientId) {
    // Only add if not already present (don't override explicit filters)
    if (!filters.client_id) {
      filters.client_id = userClientId;
    }
  }
  
  return filters;
}

// Types for eligible samples with prioritization
// Optional fields are nullable in the API (Pydantic Optional -> JSON null).
export interface EligibleSample {
  id: string;
  name: string;
  description?: string | null;
  due_date?: string | null;
  received_date?: string | null;
  date_sampled?: string | null;
  sample_type: string;
  status: string;
  matrix: string;
  project_id: string;
  qc_type?: string | null;
  // Prioritization fields
  days_until_expiration?: number | null;
  days_until_due?: number | null;
  is_expired: boolean;
  is_overdue: boolean;
  expiration_warning?: string | null;
  // Analysis context
  shelf_life?: number | null;
  // Project context
  project_name?: string | null;
  project_due_date?: string | null;
  effective_due_date?: string | null;
}

export interface EligibleSamplesResponse {
  samples: EligibleSample[];
  total: number;
  page: number;
  size: number;
  pages: number;
  warnings: string[];
}

/** aliquot: same type, same sample. derivative: type change, new child sample. pool: combine. */
export type AliquotOperation = 'aliquot' | 'derivative' | 'pool';
export type TransitionOperation = 'aliquot' | 'derivative' | 'pool';
export type AliquotMethod =
  | 'aliquot_by_volume'
  | 'aliquot_by_target_amount'
  | 'aliquot_by_target_concentration'
  | 'aliquot_n_way_equal_split'
  | 'pool_by_volume_per_source'
  | 'pool_equal_volume_each'
  | 'pool_by_target_amount_per_source'
  | 'pool_consolidate_remaining';

export interface SampleTypeOption {
  id: string;
  name: string;
}

export interface DestSampleTypeOptionsResponse {
  source_sample_type: SampleTypeOption;
  operation: AliquotOperation;
  options: SampleTypeOption[];
}

// Types for batch compatibility validation with expiration warnings
export interface ExpiredSampleWarning {
  sample_id: string;
  sample_name: string;
  days_expired: number;
  expiration_date: string;
}

export interface ExpiringSoonSampleWarning {
  sample_id: string;
  sample_name: string;
  days_until_expiration: number;
  expiration_date: string;
}

export interface BatchCompatibilityWarning {
  type: 'expired_samples' | 'expiring_soon';
  message: string;
  samples: ExpiredSampleWarning[] | ExpiringSoonSampleWarning[];
}

/** Dry-run promote-on-publish plan (GET /v1/lims-runs/{id}/promotion/preview). */
export interface PromotionPreviewItem {
  action: 'create' | 'update' | 'conflict' | 'skip' | string;
  sample_id?: string | null;
  test_id?: string | null;
  analyte_id?: string | null;
  analyte_name?: string | null;
  raw_result?: string | null;
  replicate?: number;
  column_key?: string | null;
  match_via?: string | null;
  message?: string | null;
  lims_run_data_id?: string | null;
}

export interface PromotionPreview {
  run_id: string;
  analysis_id?: string | null;
  will_promote: boolean;
  create_count: number;
  update_count: number;
  conflict_count: number;
  held_count?: number;
  skip_count: number;
  unresolved_columns: string[];
  missing_sample_rows: number;
  errors: string[];
  items: PromotionPreviewItem[];
  items_truncated?: boolean;
}

export interface BatchCompatibilityResult {
  compatible: boolean;
  error?: string;
  details?: {
    projects: string[];
    common_analyses?: string[];
    analyses?: string[];
    suggestion?: string;
  };
  warnings?: BatchCompatibilityWarning[];
}

/** Read a non-httpOnly cookie (CSRF double-submit). */
function readCookie(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const escaped = name.replace(/([.$?*|{}()[\]\\/+^])/g, '\\$1');
  const match = document.cookie.match(new RegExp(`(?:^|; )${escaped}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

const CSRF_COOKIE = 'nimble_csrf';
const CSRF_HEADER = 'X-CSRF-Token';
const MUTATING = new Set(['post', 'put', 'patch', 'delete']);

/** Axios may hand us AxiosHeaders (.set/.delete) or a plain header object. */
type MutableHeaders = {
  set?: (name: string, value: string) => void;
  delete?: (name: string) => void;
};

type UnwrappedAnalyses<T> =
  T extends readonly unknown[]
    ? T
    : T extends { analyses?: infer A }
      ? A extends readonly unknown[]
        ? A
        : []
      : [];

export class ApiService {
  private api: AxiosInstance;

  constructor() {
    // P4 / S10: cookie session via credentials; no localStorage JWT
    this.api = axios.create({
      baseURL: API_BASE_URL,
      withCredentials: true,
      headers: {
        'Content-Type': 'application/json',
      },
    });

    // Request interceptor: CSRF for cookie auth + multipart FormData handling
    this.api.interceptors.request.use(
      (config) => {
        const method = (config.method || 'get').toLowerCase();
        if (MUTATING.has(method)) {
          const csrf = readCookie(CSRF_COOKIE);
          if (csrf) {
            const headers = config.headers as MutableHeaders | undefined;
            if (config.headers && typeof headers?.set === 'function') {
              headers.set(CSRF_HEADER, csrf);
            } else if (config.headers) {
              (config.headers as Record<string, unknown>)[CSRF_HEADER] = csrf;
            }
          }
        }
        // Default Content-Type is application/json. For FormData the browser must set
        // multipart/form-data WITH boundary — otherwise FastAPI returns 422 on File/Form.
        if (typeof FormData !== 'undefined' && config.data instanceof FormData) {
          const headers = config.headers as MutableHeaders | undefined;
          if (config.headers && typeof headers?.set === 'function') {
            (headers as { delete: (name: string) => void }).delete('Content-Type');
          } else if (config.headers) {
            const rawHeaders = config.headers as Record<string, unknown>;
            delete rawHeaders['Content-Type'];
            delete rawHeaders['content-type'];
          }
        }
        return config;
      },
      (error) => {
        return Promise.reject(error);
      }
    );

    // Response interceptor for error handling
    this.api.interceptors.response.use(
      (response) => response,
      (error) => {
        // Don't auto-redirect on 401 during login - let the login page handle it
        if (error.response?.status === 401 && !error.config?.url?.includes('/auth/login')) {
          // Clear legacy token if present (migration from pre-P4)
          try {
            localStorage.removeItem('token');
          } catch {
            /* ignore */
          }
          if (!isPublicAuthPath(window.location.pathname)) {
            window.location.href = '/login';
          }
        }
        // Q7: constrained session until password change — let UI handle (no logout)
        if (
          error.response?.status === 403 &&
          error.response?.data?.detail?.code === 'password_change_required'
        ) {
          return Promise.reject(error);
        }
        return Promise.reject(error);
      }
    );
  }

  /**
   * @deprecated P4 cookie AuthN — SPA must not stash JWTs. Kept as no-op for tests.
   */
  setAuthToken(_token: string | null) {
    // Intentionally empty: auth is httpOnly cookie + credentials
  }

  // Auth endpoints
  async requestPasswordReset(email: string) {
    const response: AxiosResponse = await this.api.post('/auth/password-reset', { email });
    return response.data;
  }

  async confirmPasswordReset(token: string, newPassword: string) {
    const response: AxiosResponse = await this.api.post('/auth/password-reset/confirm', {
      token,
      new_password: newPassword,
    });
    return response.data;
  }

  async login(username: string, password: string) {
    const response: AxiosResponse = await this.api.post('/auth/login', {
      username,
      password,
    });
    // Drop any legacy localStorage JWT — cookie is SoT for SPA
    try {
      localStorage.removeItem('token');
    } catch {
      /* ignore */
    }
    return response.data;
  }

  async changePassword(currentPassword: string, newPassword: string) {
    const response: AxiosResponse = await this.api.post('/auth/change-password', {
      current_password: currentPassword,
      new_password: newPassword,
    });
    try {
      localStorage.removeItem('token');
    } catch {
      /* ignore */
    }
    return response.data;
  }

  async logout() {
    try {
      await this.api.post('/auth/logout');
    } catch {
      // Still clear client state even if logout request fails
    }
    try {
      localStorage.removeItem('token');
    } catch {
      /* ignore */
    }
  }

  async getCurrentUser() {
    const response: AxiosResponse = await this.api.get('/auth/me');
    return response.data;
  }

  async updateLabSettings(body: { timezone: string }) {
    const response: AxiosResponse = await this.api.patch('/v1/lab-settings', body);
    return response.data;
  }

  // Sample endpoints
  async getSamples(filters?: Record<string, string | undefined>) {
    const response: AxiosResponse = await this.api.get('/samples', {
      params: filters,
    });
    // API returns SampleListResponse with {samples, total, page, size, pages}
    // Extract the samples array for the frontend
    return response.data.samples || response.data;
  }

  async getSample(id: string) {
    const response: AxiosResponse = await this.api.get(`/samples/${id}`);
    return response.data;
  }

  async createSample(sampleData: unknown) {
    const response: AxiosResponse = await this.api.post('/samples', sampleData);
    return response.data;
  }

  /**
   * Atomic receive CORE: one txn Sample + 1..N Containers + Contents.
   * Non-empty analysis_ids are refused (422). Work assignment is after receive.
   */
  async receiveSample(receiveData: {
    container_barcode: string;
    additional_container_barcodes?: string[];
    sample_type: string;
    project_id: string;
    container_type_id: string;
    analysis_ids?: string[];
    temperature?: number | null;
    client_sample_id?: string | null;
    date_sampled?: string | null;
    volume_ul?: number | null;
    receipt_condition?: string | null;
    thaw_count?: number | null;
    extra_fields?: Record<string, unknown> | null;
  }) {
    const response: AxiosResponse = await this.api.post('/samples/receive', receiveData);
    return response.data;
  }

  async updateSample(id: string, sampleData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/samples/${id}`, sampleData);
    return response.data;
  }

  /**
   * Get eligible samples with prioritization based on expiration and due dates.
   * 
   * Returns samples sorted by:
   * 1. days_until_expiration ASC NULLS LAST (most urgent first)
   * 2. days_until_due ASC NULLS LAST (earliest due first)
   * 
   * @param filters - Optional filters for eligible samples
   * @param filters.test_ids - Comma-separated analysis IDs to filter by
   * @param filters.project_id - Filter by specific project
   * @param filters.include_expired - If true, includes expired samples (default: false)
   * @param filters.page - Page number (default: 1)
   * @param filters.size - Page size (default: 10)
   */
  async getEligibleSamples(filters?: {
    test_ids?: string;
    project_id?: string;
    include_expired?: boolean;
    page?: number;
    size?: number;
  }): Promise<EligibleSamplesResponse> {
    const response: AxiosResponse = await this.api.get('/samples/eligible', {
      params: filters,
    });
    return response.data;
  }

  // Test endpoints
  async getTests(filters?: { sample_id?: string; status?: string }) {
    const response: AxiosResponse = await this.api.get('/tests', {
      params: filters,
    });
    return response.data;
  }

  async getTest(id: string) {
    const response: AxiosResponse = await this.api.get(`/tests/${id}`);
    return response.data;
  }

  async getTestsByBatch(batchId: string) {
    const response: AxiosResponse = await this.api.get(`/batches/${batchId}/tests`);
    return response.data;
  }

  async createTest(testData: unknown) {
    const response: AxiosResponse = await this.api.post('/tests', testData);
    return response.data;
  }

  async updateTest(id: string, testData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/tests/${id}`, testData);
    return response.data;
  }

  // Container endpoints
  async getContainers(filters?: { type_id?: string; parent_container_id?: string; project_ids?: string[] }) {
    const params: {
      type_id?: string;
      parent_container_id?: string;
      project_ids?: string | string[];
    } = { ...filters };
    // Handle project_ids array for cross-project queries
    if (filters?.project_ids && Array.isArray(filters.project_ids)) {
      params.project_ids = filters.project_ids.join(',');
    }
    const response: AxiosResponse = await this.api.get('/containers', {
      params,
    });
    return response.data;
  }

  async getContainer(id: string) {
    const response: AxiosResponse = await this.api.get(`/containers/${id}`);
    return response.data;
  }

  async createContainer(containerData: unknown) {
    const response: AxiosResponse = await this.api.post('/containers', containerData);
    return response.data;
  }

  async updateContainer(id: string, containerData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/containers/${id}`, containerData);
    return response.data;
  }

  // Contents endpoints
  async createContent(containerId: string, contentData: unknown) {
    const response: AxiosResponse = await this.api.post(`/containers/${containerId}/contents`, contentData);
    return response.data;
  }

  async updateContent(containerId: string, sampleId: string, contentData: { amount?: number; concentration?: number; concentration_units?: string; amount_units?: string }) {
    const response: AxiosResponse = await this.api.patch(
      `/containers/${containerId}/contents/${sampleId}`,
      contentData,
    );
    return response.data;
  }

  async getAskedFor(filters?: {
    sample_id?: string;
    project_id?: string;
    analysis_id?: string;
    status?: string;
  }) {
    const response: AxiosResponse = await this.api.get('/v1/asked-for', { params: filters });
    return response.data;
  }

  async createAskedFor(data: {
    sample_ids: string[];
    analysis_id: string;
    tat_days: number;
    params?: Record<string, unknown>;
  }) {
    const response: AxiosResponse = await this.api.post('/v1/asked-for', data);
    return response.data;
  }

  async cancelAskedFor(id: string) {
    const response: AxiosResponse = await this.api.post(`/v1/asked-for/${id}/cancel`);
    return response.data;
  }

  async routeAskedFor(id: string, routing_map_id?: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/asked-for/${id}/route`,
      routing_map_id ? { routing_map_id } : {}
    );
    return response.data;
  }

  async routeAskedForBatch(asked_for_ids: string[], routing_map_id?: string) {
    const response: AxiosResponse = await this.api.post('/v1/asked-for/route', {
      asked_for_ids,
      routing_map_id,
    });
    return response.data;
  }

  async getRoutingMap(filters?: {
    analysis_id?: string;
    sample_type_id?: string;
    active_only?: boolean;
  }) {
    const response: AxiosResponse = await this.api.get('/v1/routing-map', { params: filters });
    return response.data;
  }

  async createRoutingMap(data: {
    analysis_id?: string;
    asked_for_step_id?: string;
    tat_min: number;
    tat_max: number;
    process_definition_ids: string[];
    active?: boolean;
  }) {
    const response: AxiosResponse = await this.api.post('/v1/routing-map', data);
    return response.data;
  }

  async updateRoutingMap(
    id: string,
    data: {
      tat_min?: number;
      tat_max?: number;
      process_definition_ids?: string[];
      active?: boolean;
    }
  ) {
    const response: AxiosResponse = await this.api.patch(`/v1/routing-map/${id}`, data);
    return response.data;
  }

  async deleteRoutingMap(id: string) {
    await this.api.delete(`/v1/routing-map/${id}`);
  }

  async getSchemaTables() {
    const response: AxiosResponse = await this.api.get('/v1/schema/tables');
    return response.data;
  }

  async createSchemaTable(data: { display_name: string; physical_name?: string }) {
    const response: AxiosResponse = await this.api.post('/v1/schema/tables', data);
    return response.data;
  }

  async deprecateSchemaTable(id: string) {
    const response: AxiosResponse = await this.api.post(`/v1/schema/tables/${id}/deprecate`);
    return response.data;
  }

  async dropSchemaTable(id: string) {
    await this.api.post(`/v1/schema/tables/${id}/drop`, { confirm: true });
  }

  async getSchemaColumns(table_id: string) {
    const response: AxiosResponse = await this.api.get('/v1/schema/columns', {
      params: { table_id },
    });
    return response.data;
  }

  async createSchemaColumn(data: {
    table_id: string;
    display_name: string;
    data_type: string;
    nullable?: boolean;
    list_id?: string;
    sop_hint?: string;
    sort_order?: number;
  }) {
    const response: AxiosResponse = await this.api.post('/v1/schema/columns', data);
    return response.data;
  }

  async deprecateSchemaColumn(id: string) {
    const response: AxiosResponse = await this.api.post(`/v1/schema/columns/${id}/deprecate`);
    return response.data;
  }

  async dropSchemaColumn(id: string) {
    await this.api.post(`/v1/schema/columns/${id}/drop`, { confirm: true });
  }

  async getSchemaLayout(role_id: string, screen_key: string) {
    const response: AxiosResponse = await this.api.get('/v1/schema/layouts', {
      params: { role_id, screen_key },
    });
    return response.data;
  }

  async putSchemaLayout(data: {
    role_id: string;
    screen_key: string;
    fields: Array<{ column_id: string; section?: string; sort_order: number }>;
  }) {
    const response: AxiosResponse = await this.api.put('/v1/schema/layouts', data);
    return response.data;
  }

  async getSchemaPrivileges(filters?: { role_id?: string; table_id?: string }) {
    const response: AxiosResponse = await this.api.get('/v1/schema/privileges', {
      params: filters,
    });
    return response.data;
  }

  async putSchemaPrivileges(
    items: Array<{
      role_id: string;
      table_id: string;
      column_id?: string | null;
      access: string;
    }>
  ) {
    const response: AxiosResponse = await this.api.put('/v1/schema/privileges', items);
    return response.data;
  }

  async getSchemaTableLinks(table_id: string) {
    const response: AxiosResponse = await this.api.get(`/v1/schema/tables/${table_id}/links`);
    return response.data;
  }

  async getSchemaRelations(filters?: { table_id?: string }) {
    const response: AxiosResponse = await this.api.get('/v1/schema/relations', {
      params: filters,
    });
    return response.data;
  }

  async createSchemaRelation(data: {
    display_name: string;
    from_table_id: string;
    to_table_id: string;
    fk_column_id: string;
    cardinality: 'one_to_many' | 'one_to_one';
  }) {
    const response: AxiosResponse = await this.api.post('/v1/schema/relations', data);
    return response.data;
  }

  async deleteSchemaRelation(id: string) {
    await this.api.delete(`/v1/schema/relations/${id}`);
  }

  async getSchemaRuntime(screen_key: string) {
    const response: AxiosResponse = await this.api.get('/v1/schema/runtime', {
      params: { screen_key },
    });
    return response.data;
  }

  async getWorkOrders(filters?: { status?: string; sample_id?: string }) {
    const response: AxiosResponse = await this.api.get('/v1/work-orders', { params: filters });
    return response.data;
  }

  async startWorkOrder(id: string) {
    const response: AxiosResponse = await this.api.post(`/v1/work-orders/${id}/start`);
    return response.data;
  }

  async getStepAcceptedSampleTypes(definitionId: string, stepId: string) {
    const response: AxiosResponse = await this.api.get(
      `/v1/eln-process-definitions/${definitionId}/steps/${stepId}/accepted-sample-types`
    );
    return response.data;
  }

  async putStepAcceptedSampleTypes(
    definitionId: string,
    stepId: string,
    sample_type_ids: string[]
  ) {
    const response: AxiosResponse = await this.api.put(
      `/v1/eln-process-definitions/${definitionId}/steps/${stepId}/accepted-sample-types`,
      { sample_type_ids }
    );
    return response.data;
  }

  async getAnalysisParamDefs(analysisId: string) {
    const response: AxiosResponse = await this.api.get(`/analyses/${analysisId}/param-defs`);
    return response.data;
  }

  // Analysis endpoints
  async getAnalyses(filters?: { search?: string; active?: boolean; page?: number; size?: number }) {
    const response: AxiosResponse = await this.api.get('/analyses', {
      params: filters,
    });
    // API returns AnalysisListResponse with {analyses, total, page, size, pages}
    return response.data;
  }

  /**
   * Normalize getAnalyses() payload to a plain list.
   * Backend returns { analyses, total, page, size, pages }; some callers still expect an array.
   */
  static unwrapAnalysesList<T>(response: T): UnwrappedAnalyses<T> {
    if (!response) return [] as UnwrappedAnalyses<T>;
    if (Array.isArray(response)) return response as UnwrappedAnalyses<T>;
    if (
      typeof response === 'object' &&
      response !== null &&
      'analyses' in response &&
      Array.isArray((response as { analyses?: unknown }).analyses)
    ) {
      return (response as { analyses: UnwrappedAnalyses<T> }).analyses;
    }
    return [] as UnwrappedAnalyses<T>;
  }

  /**
   * Turn FastAPI/axios errors into a string safe for React text nodes.
   * Validation 422 bodies are arrays of { type, loc, msg, input, ctx }.
   */
  static formatError(err: unknown, fallback: string): string {
    return apiErrorText(err, fallback);
  }

  async getAnalysis(id: string) {
    const response: AxiosResponse = await this.api.get(`/analyses/${id}`);
    return response.data;
  }

  async createAnalysis(analysisData: unknown) {
    const response: AxiosResponse = await this.api.post('/analyses', analysisData);
    return response.data;
  }

  async updateAnalysis(id: string, analysisData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/analyses/${id}`, analysisData);
    return response.data;
  }

  async deleteAnalysis(id: string) {
    const response: AxiosResponse = await this.api.delete(`/analyses/${id}`);
    return response.data;
  }

  async getAnalysisAnalytes(analysisId: string) {
    const response: AxiosResponse = await this.api.get(`/analyses/${analysisId}/analytes`);
    return response.data;
  }

  async getCalculationActivationReview(analysisId: string, analyteId: string) {
    const response: AxiosResponse = await this.api.get(
      `/v1/analyses/${analysisId}/analytes/${analyteId}/calculation-config/activation-review`
    );
    return response.data;
  }

  async issueCalculationConfirmToken(analysisId: string, analyteId: string, reviewHash: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/analyses/${analysisId}/analytes/${analyteId}/calculation-config/activation-token`,
      { review_hash: reviewHash }
    );
    return response.data;
  }

  async activateCalculationConfig(analysisId: string, analyteId: string, confirmToken: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/analyses/${analysisId}/analytes/${analyteId}/calculation-config/activate`,
      { confirm_token: confirmToken }
    );
    return response.data;
  }

  async updateAnalysisAnalytes(analysisId: string, analyteIds: string[]) {
    const response: AxiosResponse = await this.api.put(`/analyses/${analysisId}/analytes`, {
      analyte_ids: analyteIds,
    });
    return response.data;
  }

  async linkAnalytesToAnalysis(analysisId: string, analyteIds: string[]) {
    const response: AxiosResponse = await this.api.post(`/analyses/${analysisId}/analytes`, {
      analyte_ids: analyteIds,
    });
    return response.data;
  }

  async unlinkAnalyteFromAnalysis(analysisId: string, analyteId: string) {
    const response: AxiosResponse = await this.api.delete(`/analyses/${analysisId}/analytes/${analyteId}`);
    return response.data;
  }

  // Analysis-Analyte junction endpoints (for configuring rules)
  async getAnalysisAnalyteRules(analysisId: string) {
    const response: AxiosResponse = await this.api.get(`/analyses/${analysisId}/analyte-rules`);
    return response.data;
  }

  async createAnalysisAnalyteRule(analysisId: string, ruleData: unknown) {
    const response: AxiosResponse = await this.api.post(`/analyses/${analysisId}/analyte-rules`, ruleData);
    return response.data;
  }

  async updateAnalysisAnalyteRule(analysisId: string, analyteId: string, ruleData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/analyses/${analysisId}/analyte-rules/${analyteId}`, ruleData);
    return response.data;
  }

  async deleteAnalysisAnalyteRule(analysisId: string, analyteId: string) {
    const response: AxiosResponse = await this.api.delete(`/analyses/${analysisId}/analyte-rules/${analyteId}`);
    return response.data;
  }

  // List endpoints for dropdowns
  async getListEntries(listName: string) {
    const response: AxiosResponse = await this.api.get(`/lists/${listName}/entries`);
    return response.data;
  }

  // Units endpoints
  async getUnits() {
    const response: AxiosResponse = await this.api.get('/units');
    return response.data;
  }

  async createUnit(unitData: unknown) {
    const response: AxiosResponse = await this.api.post('/units', unitData);
    return response.data;
  }

  async updateUnit(id: string, unitData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/units/${id}`, unitData);
    return response.data;
  }

  async deleteUnit(id: string) {
    const response: AxiosResponse = await this.api.delete(`/units/${id}`);
    return response.data;
  }

  async setBaseUnit(id: string) {
    const response: AxiosResponse = await this.api.post(`/units/${id}/base`);
    return response.data;
  }

  // Reagent tracking: vendors, reagents, lots, and the lot used on a run.
  // No delete: retire with active false; a lot's quantity_remaining can go to 0.
  async getVendors(params?: { search?: string; active?: boolean }) {
    const response: AxiosResponse = await this.api.get('/v1/vendors', { params });
    return response.data;
  }

  async createVendor(data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.post('/v1/vendors', data);
    return response.data;
  }

  async updateVendor(id: string, data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.patch(`/v1/vendors/${id}`, data);
    return response.data;
  }

  async getReagents(params?: {
    search?: string;
    vendor_id?: string;
    active?: boolean;
    include_inactive?: boolean;
  }) {
    const response: AxiosResponse = await this.api.get('/v1/reagents', { params });
    return response.data;
  }

  async createReagent(data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.post('/v1/reagents', data);
    return response.data;
  }

  async updateReagent(id: string, data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.patch(`/v1/reagents/${id}`, data);
    return response.data;
  }

  async getReagentVendors(params?: { reagent_id?: string; vendor_id?: string; active?: boolean }) {
    const response: AxiosResponse = await this.api.get('/v1/reagent-vendors', { params });
    return response.data;
  }

  async createReagentVendor(data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.post('/v1/reagent-vendors', data);
    return response.data;
  }

  async updateReagentVendor(id: string, data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.patch(`/v1/reagent-vendors/${id}`, data);
    return response.data;
  }

  async getReagentLots(params?: { reagent_id?: string; search?: string; active?: boolean; usable?: boolean }) {
    const response: AxiosResponse = await this.api.get('/v1/reagent-lots', { params });
    return response.data;
  }

  async createReagentLot(data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.post('/v1/reagent-lots', data);
    return response.data;
  }

  async updateReagentLot(id: string, data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.patch(`/v1/reagent-lots/${id}`, data);
    return response.data;
  }

  async addExperimentReagent(experimentId: string, reagentId: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/experiments/${experimentId}/reagents`,
      { reagent_id: reagentId },
    );
    return response.data;
  }

  async setExperimentReagentActive(experimentId: string, reagentId: string, active: boolean) {
    const response: AxiosResponse = await this.api.patch(
      `/v1/experiments/${experimentId}/reagents`,
      { reagent_id: reagentId, active },
    );
    return response.data;
  }

  async getReagentUses(params?: { lims_run_id?: string; experiment_id?: string; reagent_lot_id?: string }) {
    const response: AxiosResponse = await this.api.get('/v1/reagent-uses', { params });
    return response.data;
  }

  async recordReagentUse(data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.post('/v1/reagent-uses', data);
    return response.data;
  }

  async voidReagentUse(id: string) {
    const response: AxiosResponse = await this.api.patch(`/v1/reagent-uses/${id}`, { active: false });
    return response.data;
  }

  // Instrument types / instruments / CRO sources (data-parsers P0)
  async getInstrumentTypes(params?: { search?: string; active?: boolean }) {
    const response: AxiosResponse = await this.api.get('/v1/instrument-types', { params });
    return response.data;
  }

  async createInstrumentType(data: {
    name: string;
    description?: string;
    active?: boolean;
  }) {
    const response: AxiosResponse = await this.api.post('/v1/instrument-types', data);
    return response.data;
  }

  async updateInstrumentType(
    id: string,
    data: Partial<{
      name: string;
      description?: string;
      active?: boolean;
      reason?: string;
    }>
  ) {
    const response: AxiosResponse = await this.api.patch(`/v1/instrument-types/${id}`, data);
    return response.data;
  }

  async getInstruments(params?: {
    search?: string;
    instrument_type_id?: string;
    status?: string;
    active?: boolean;
    eligible?: boolean;
  }) {
    const response: AxiosResponse = await this.api.get('/v1/instruments', { params });
    return response.data;
  }

  async getInstrumentEligibility(id: string) {
    const response: AxiosResponse = await this.api.get(`/v1/instruments/${id}/eligibility`);
    return response.data;
  }

  async createInstrument(data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.post('/v1/instruments', data);
    return response.data;
  }

  async updateInstrument(id: string, data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.patch(`/v1/instruments/${id}`, data);
    return response.data;
  }

  async getCroSources(params?: { search?: string; active?: boolean }) {
    const response: AxiosResponse = await this.api.get('/v1/cro-sources', { params });
    return response.data;
  }

  async createCroSource(data: {
    name: string;
    description?: string;
    client_id?: string | null;
    active?: boolean;
  }) {
    const response: AxiosResponse = await this.api.post('/v1/cro-sources', data);
    return response.data;
  }

  async updateCroSource(
    id: string,
    data: Partial<{
      name: string;
      description?: string;
      client_id?: string | null;
      active?: boolean;
    }>
  ) {
    const response: AxiosResponse = await this.api.patch(`/v1/cro-sources/${id}`, data);
    return response.data;
  }

  async getInstrumentMaintenanceSchedules(params?: { instrument_id?: string; include_inactive?: boolean }) {
    const response: AxiosResponse = await this.api.get('/v1/instrument-maintenance-schedules', { params });
    return response.data;
  }

  async createInstrumentMaintenanceSchedule(data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.post('/v1/instrument-maintenance-schedules', data);
    return response.data;
  }

  async updateInstrumentMaintenanceSchedule(id: string, data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.patch(`/v1/instrument-maintenance-schedules/${id}`, data);
    return response.data;
  }

  async setInstrumentScheduleFirstDue(id: string, nextDue: string, reason: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/instrument-maintenance-schedules/${id}/first-due`,
      { next_due: nextDue, reason }
    );
    return response.data;
  }

  async getInstrumentMaintenanceEvents(params?: {
    instrument_id?: string;
    schedule_id?: string;
    include_voided?: boolean;
  }) {
    const response: AxiosResponse = await this.api.get('/v1/instrument-maintenance-events', { params });
    return response.data;
  }

  async createInstrumentMaintenanceEvent(data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.post('/v1/instrument-maintenance-events', data);
    return response.data;
  }

  async updateInstrumentMaintenanceEvent(id: string, data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.patch(`/v1/instrument-maintenance-events/${id}`, data);
    return response.data;
  }

  async getInstrumentDowntime(params?: {
    instrument_id?: string;
    open_only?: boolean;
    include_inactive?: boolean;
  }) {
    const response: AxiosResponse = await this.api.get('/v1/instrument-downtime', { params });
    return response.data;
  }

  async createInstrumentDowntime(data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.post('/v1/instrument-downtime', data);
    return response.data;
  }

  async updateInstrumentDowntime(id: string, data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.patch(`/v1/instrument-downtime/${id}`, data);
    return response.data;
  }

  async addExperimentInstrument(experimentId: string, instrumentId: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/experiments/${experimentId}/instruments`,
      { instrument_id: instrumentId },
    );
    return response.data;
  }

  async setExperimentInstrumentActive(experimentId: string, instrumentId: string, active: boolean) {
    const response: AxiosResponse = await this.api.patch(
      `/v1/experiments/${experimentId}/instruments`,
      { instrument_id: instrumentId, active },
    );
    return response.data;
  }

  async getInstrumentUses(params?: { lims_run_id?: string; experiment_id?: string; instrument_id?: string }) {
    const response: AxiosResponse = await this.api.get('/v1/instrument-uses', { params });
    return response.data;
  }

  async recordInstrumentUse(data: Record<string, unknown>) {
    const response: AxiosResponse = await this.api.post('/v1/instrument-uses', data);
    return response.data;
  }

  async voidInstrumentUse(id: string) {
    const response: AxiosResponse = await this.api.patch(`/v1/instrument-uses/${id}`, { active: false });
    return response.data;
  }

  // Data parsers (P1)
  async getDataParsers(params?: {
    active_only?: boolean;
    instrument_id?: string;
    cro_source_id?: string;
    analysis_id?: string;
    version_group_id?: string;
  }) {
    const response: AxiosResponse = await this.api.get('/v1/data-parsers', { params });
    return response.data;
  }

  async getDataParser(id: string) {
    const response: AxiosResponse = await this.api.get(`/v1/data-parsers/${id}`);
    return response.data;
  }

  async createDataParser(data: unknown) {
    const response: AxiosResponse = await this.api.post('/v1/data-parsers', data);
    return response.data;
  }

  async activateDataParser(id: string) {
    const response: AxiosResponse = await this.api.post(`/v1/data-parsers/${id}/activate`);
    return response.data;
  }

  async createDataParserVersion(versionGroupId: string, data: unknown) {
    const response: AxiosResponse = await this.api.post(
      `/v1/data-parsers/groups/${versionGroupId}/versions`,
      data
    );
    return response.data;
  }

  async testDataParserConfig(parserConfig: unknown, files: File[]) {
    const form = new FormData();
    form.append('parser_config', JSON.stringify(parserConfig));
    // Same field name repeated — FastAPI List[UploadFile] = File(...)
    files.forEach((f) => form.append('files', f));
    const response: AxiosResponse = await this.api.post('/v1/data-parsers/test', form);
    return response.data;
  }

  async importLimsRunFile(
    runId: string,
    file: File,
    meta: { instrument_id?: string; cro_source_id?: string; parser_id?: string }
  ) {
    const form = new FormData();
    form.append('file', file);
    if (meta.instrument_id) form.append('instrument_id', meta.instrument_id);
    if (meta.cro_source_id) form.append('cro_source_id', meta.cro_source_id);
    if (meta.parser_id) form.append('parser_id', meta.parser_id);
    const response: AxiosResponse = await this.api.post(
      `/v1/lims-runs/${runId}/import-file`,
      form
    );
    return response.data;
  }

  async getLimsRunImports(runId: string) {
    const response: AxiosResponse = await this.api.get(`/v1/lims-runs/${runId}/imports`);
    return response.data;
  }

  // Container types endpoints
  async getContainerTypes() {
    const response: AxiosResponse = await this.api.get('/containers/types');
    return response.data;
  }

  async createContainerType(containerTypeData: unknown) {
    const response: AxiosResponse = await this.api.post('/containers/types', containerTypeData);
    return response.data;
  }

  async updateContainerType(id: string, containerTypeData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/containers/types/${id}`, containerTypeData);
    return response.data;
  }

  async deleteContainerType(id: string) {
    const response: AxiosResponse = await this.api.delete(`/containers/types/${id}`);
    return response.data;
  }

  // Lists endpoints (admin CRUD)
  async getLists() {
    const response: AxiosResponse = await this.api.get('/lists');
    return response.data;
  }

  async createList(listData: unknown) {
    const response: AxiosResponse = await this.api.post('/lists', listData);
    return response.data;
  }

  async updateList(id: string, listData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/lists/${id}`, listData);
    return response.data;
  }

  async deleteList(id: string) {
    const response: AxiosResponse = await this.api.delete(`/lists/${id}`);
    return response.data;
  }

  async createListEntry(listName: string, entryData: unknown) {
    const response: AxiosResponse = await this.api.post(`/lists/${listName}/entries`, entryData);
    return response.data;
  }

  async updateListEntry(listName: string, entryId: string, entryData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/lists/${listName}/entries/${entryId}`, entryData);
    return response.data;
  }

  async deleteListEntry(listName: string, entryId: string) {
    const response: AxiosResponse = await this.api.delete(`/lists/${listName}/entries/${entryId}`);
    return response.data;
  }

  // Project endpoints
  async getProjects(filters?: { status?: string; client_id?: string; page?: number; size?: number }) {
    const response: AxiosResponse = await this.api.get('/projects', {
      params: filters,
    });
    // API returns ProjectListResponse with {projects, total, page, size, pages}
    // Return the full response for pagination support
    return response.data;
  }

  async getProject(id: string) {
    const response: AxiosResponse = await this.api.get(`/projects/${id}`);
    return response.data;
  }

  async createProject(projectData: {
    name: string;
    description?: string;
    start_date: string;
    client_id: string;
    client_project_id?: string;
    status: string;
    custom_attributes?: Record<string, unknown>;
  }) {
    const response: AxiosResponse = await this.api.post('/projects', projectData);
    return response.data;
  }

  async updateProject(id: string, projectData: {
    name?: string;
    description?: string;
    start_date?: string;
    client_id?: string;
    client_project_id?: string;
    status?: string;
    custom_attributes?: Record<string, unknown>;
    active?: boolean;
  }) {
    const response: AxiosResponse = await this.api.patch(`/projects/${id}`, projectData);
    return response.data;
  }

  async deleteProject(id: string) {
    const response: AxiosResponse = await this.api.delete(`/projects/${id}`);
    return response.data;
  }

  // Aliquot/Derivative endpoints
  async createAliquot(aliquotData: unknown) {
    const response: AxiosResponse = await this.api.post('/aliquots', aliquotData);
    return response.data;
  }

  async createDerivative(derivativeData: unknown) {
    const response: AxiosResponse = await this.api.post('/aliquots/derivative', derivativeData);
    return response.data;
  }

  // Batch endpoints
  async getBatches(filters?: { status?: string; type?: string }) {
    const response: AxiosResponse = await this.api.get('/batches', {
      params: filters,
    });
    // API returns BatchListResponse with {batches, total, page, size, pages}
    // Extract the batches array for the frontend
    return response.data.batches || response.data;
  }

  async getBatch(batchId: string) {
    const response: AxiosResponse = await this.api.get(`/batches/${batchId}`);
    return response.data;
  }

  async createBatch(batchData: unknown) {
    const response: AxiosResponse = await this.api.post('/batches', batchData);
    return response.data;
  }

  async validateBatchCompatibility(data: { container_ids: string[] }): Promise<BatchCompatibilityResult> {
    const response: AxiosResponse = await this.api.post('/batches/validate-compatibility', data);
    return response.data;
  }

  async updateBatch(id: string, batchData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/batches/${id}`, batchData);
    return response.data;
  }

  async getBatchContainers(batchId: string) {
    const response: AxiosResponse = await this.api.get(`/batches/${batchId}/containers`);
    return response.data;
  }

  async addContainerToBatch(batchId: string, containerData: unknown) {
    const response: AxiosResponse = await this.api.post(`/batches/${batchId}/containers`, containerData);
    return response.data;
  }

  async removeContainerFromBatch(batchId: string, containerId: string) {
    const response: AxiosResponse = await this.api.delete(`/batches/${batchId}/containers/${containerId}`);
    return response.data;
  }

  // Results endpoints
  async getResults(filters?: { batch_id?: string; test_id?: string; analyte_id?: string }) {
    const response: AxiosResponse = await this.api.get('/results', {
      params: filters,
    });
    return response.data;
  }

  async createResult(resultData: unknown) {
    const response: AxiosResponse = await this.api.post('/results', resultData);
    return response.data;
  }

  async updateResult(id: string, resultData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/results/${id}`, resultData);
    return response.data;
  }

  async getBatchResults(batchId: string, testId?: string) {
    const response: AxiosResponse = await this.api.get(`/batches/${batchId}/results`, {
      params: { test_id: testId },
    });
    return response.data;
  }

  async enterBatchResults(batchId: string, resultsData: unknown) {
    // US-28: Batch Results Entry endpoint
    const response: AxiosResponse = await this.api.post(`/results/batch`, resultsData);
    return response.data;
  }

  // Analyte endpoints
  async getAnalytes(filters?: { search?: string; active?: boolean; page?: number; size?: number }) {
    const response: AxiosResponse = await this.api.get('/analytes', {
      params: filters,
    });
    // API returns AnalyteListResponse with {analytes, total, page, size, pages}
    // Extract array for consistency with other list endpoints (samples, batches, etc.)
    return response.data?.analytes || response.data || [];
  }

  async getAnalyte(id: string) {
    const response: AxiosResponse = await this.api.get(`/analytes/${id}`);
    return response.data;
  }

  async createAnalyte(analyteData: unknown) {
    const response: AxiosResponse = await this.api.post('/analytes', analyteData);
    return response.data;
  }

  async updateAnalyte(id: string, analyteData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/analytes/${id}`, analyteData);
    return response.data;
  }

  async getAnalyteAliases(analyteId: string) {
    const response: AxiosResponse = await this.api.get(`/analytes/${analyteId}/aliases`);
    return response.data;
  }

  async addAnalyteAlias(analyteId: string, alias: string) {
    const response: AxiosResponse = await this.api.post(`/analytes/${analyteId}/aliases`, {
      alias,
    });
    return response.data;
  }

  async deleteAnalyteAlias(analyteId: string, aliasId: string) {
    await this.api.delete(`/analytes/${analyteId}/aliases/${aliasId}`);
  }

  async deleteAnalyte(id: string) {
    const response: AxiosResponse = await this.api.delete(`/analytes/${id}`);
    return response.data;
  }

  // Test Battery endpoints
  async getTestBatteries(filters?: { name?: string; page?: number; size?: number }) {
    const response: AxiosResponse = await this.api.get('/test-batteries', {
      params: filters,
    });
    return response.data;
  }

  async getTestBattery(id: string) {
    const response: AxiosResponse = await this.api.get(`/test-batteries/${id}`);
    return response.data;
  }

  async createTestBattery(batteryData: { name: string; description?: string }) {
    const response: AxiosResponse = await this.api.post('/test-batteries', batteryData);
    return response.data;
  }

  async updateTestBattery(id: string, batteryData: { name?: string; description?: string; active?: boolean }) {
    const response: AxiosResponse = await this.api.patch(`/test-batteries/${id}`, batteryData);
    return response.data;
  }

  async deleteTestBattery(id: string) {
    const response: AxiosResponse = await this.api.delete(`/test-batteries/${id}`);
    return response.data;
  }

  async getBatteryAnalyses(batteryId: string) {
    const response: AxiosResponse = await this.api.get(`/test-batteries/${batteryId}/analyses`);
    return response.data;
  }

  async addAnalysisToBattery(batteryId: string, analysisData: { analysis_id: string; sequence: number; optional: boolean }) {
    const response: AxiosResponse = await this.api.post(`/test-batteries/${batteryId}/analyses`, analysisData);
    return response.data;
  }

  async updateBatteryAnalysis(batteryId: string, analysisId: string, analysisData: { sequence?: number; optional?: boolean }) {
    const response: AxiosResponse = await this.api.patch(`/test-batteries/${batteryId}/analyses/${analysisId}`, analysisData);
    return response.data;
  }

  async removeAnalysisFromBattery(batteryId: string, analysisId: string) {
    const response: AxiosResponse = await this.api.delete(`/test-batteries/${batteryId}/analyses/${analysisId}`);
    return response.data;
  }

  // Users endpoints (admin CRUD)
  async getUsers(filters?: { role_id?: string; client_id?: string; include_inactive?: boolean }) {
    const response: AxiosResponse = await this.api.get('/users', {
      params: filters,
    });
    return response.data;
  }

  async createUser(userData: unknown) {
    const response: AxiosResponse = await this.api.post('/users', userData);
    return response.data;
  }

  async updateUser(id: string, userData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/users/${id}`, userData);
    return response.data;
  }

  async deleteUser(id: string) {
    const response: AxiosResponse = await this.api.delete(`/users/${id}`);
    return response.data;
  }

  // Roles endpoints
  async getRoles() {
    const response: AxiosResponse = await this.api.get('/roles');
    return response.data;
  }

  async createRole(roleData: unknown) {
    const response: AxiosResponse = await this.api.post('/roles', roleData);
    return response.data;
  }

  async updateRole(id: string, roleData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/roles/${id}`, roleData);
    return response.data;
  }

  async deleteRole(id: string) {
    const response: AxiosResponse = await this.api.delete(`/roles/${id}`);
    return response.data;
  }

  async getRolePermissions(roleId: string) {
    const response: AxiosResponse = await this.api.get(`/roles/${roleId}/permissions`);
    return response.data;
  }

  async updateRolePermissions(roleId: string, permissionIds: string[]) {
    const response: AxiosResponse = await this.api.put(`/roles/${roleId}/permissions`, {
      permission_ids: permissionIds,
    });
    return response.data;
  }

  // Permissions endpoints
  async getPermissions() {
    const response: AxiosResponse = await this.api.get('/permissions');
    return response.data;
  }

  async createPermission(permissionData: unknown) {
    const response: AxiosResponse = await this.api.post('/permissions', permissionData);
    return response.data;
  }

  async updatePermission(id: string, permissionData: unknown) {
    const response: AxiosResponse = await this.api.patch(`/permissions/${id}`, permissionData);
    return response.data;
  }

  async deletePermission(id: string) {
    const response: AxiosResponse = await this.api.delete(`/permissions/${id}`);
    return response.data;
  }

  // Clients endpoints
  async getClients(filters?: { name?: string; active?: boolean }) {
    const response: AxiosResponse = await this.api.get('/clients', {
      params: filters,
    });
    return response.data;
  }

  async createClient(clientData: {
    name: string;
    description?: string;
    abbreviation?: string;
    billing_info?: Record<string, unknown>;
  }) {
    const response: AxiosResponse = await this.api.post('/clients', clientData);
    return response.data;
  }

  async updateClient(id: string, clientData: {
    name?: string;
    description?: string;
    abbreviation?: string;
    billing_info?: Record<string, unknown>;
    active?: boolean;
  }) {
    const response: AxiosResponse = await this.api.patch(`/clients/${id}`, clientData);
    return response.data;
  }

  async deleteClient(id: string) {
    // Soft delete via active=false
    const response: AxiosResponse = await this.api.delete(`/clients/${id}`);
    return response.data;
  }

  // Client Projects endpoints
  async getClientProjects(filters?: { client_id?: string; page?: number; size?: number }) {
    const response: AxiosResponse = await this.api.get('/client-projects', {
      params: filters,
    });
    return response.data;
  }

  async getClientProject(id: string) {
    const response: AxiosResponse = await this.api.get(`/client-projects/${id}`);
    return response.data;
  }

  async createClientProject(clientProjectData: {
    name: string;
    description?: string;
    client_id: string;
  }) {
    const response: AxiosResponse = await this.api.post('/client-projects', clientProjectData);
    return response.data;
  }

  async updateClientProject(id: string, clientProjectData: {
    name?: string;
    description?: string;
    active?: boolean;
  }) {
    const response: AxiosResponse = await this.api.patch(`/client-projects/${id}`, clientProjectData);
    return response.data;
  }

  async deleteClientProject(id: string) {
    const response: AxiosResponse = await this.api.delete(`/client-projects/${id}`);
    return response.data;
  }

  // FieldDefinitions (new modeled fields system)
  async getFieldDefinitions(filters?: {
    entity_type?: string;
    active?: boolean;
    page?: number;
    size?: number;
  }) {
    const response: AxiosResponse = await this.api.get('/admin/fields', {
      params: filters,
    });
    return response.data;
  }

  async getFieldDefinition(id: string) {
    const response: AxiosResponse = await this.api.get(`/admin/fields/${id}`);
    return response.data;
  }

  async createFieldDefinition(fieldData: {
    entity_type: string;
    name: string;
    display_name?: string;
    data_type: 'text' | 'number' | 'date' | 'boolean' | 'list';
    source_list_id?: string;
    is_required?: boolean;
    validation_rules?: Record<string, unknown>;
    description?: string;
    active?: boolean;
    is_materialized_column?: boolean;
    column_name?: string;
  }) {
    const response: AxiosResponse = await this.api.post('/admin/fields', fieldData);
    return response.data;
  }

  async updateFieldDefinition(
    id: string,
    fieldData: {
      entity_type?: string;
      name?: string;
      display_name?: string;
      data_type?: 'text' | 'number' | 'date' | 'boolean' | 'list';
      source_list_id?: string;
      is_required?: boolean;
      validation_rules?: Record<string, unknown>;
      description?: string;
      active?: boolean;
    }
  ) {
    const response: AxiosResponse = await this.api.patch(`/admin/fields/${id}`, fieldData);
    return response.data;
  }

  async deleteFieldDefinition(id: string) {
    const response: AxiosResponse = await this.api.delete(`/admin/fields/${id}`);
    return response.data;
  }

  // Custom Attributes config loading (used by forms for runtime custom fields)
  // Note: Admin management UI deleted (replaced by FieldDefinitions)
  async getCustomAttributeConfigs(filters?: {
    entity_type?: string;
    active?: boolean;
    page?: number;
    size?: number;
  }) {
    const response: AxiosResponse = await this.api.get('/admin/custom-attributes', {
      params: filters,
    });
    return response.data;
  }

  // Name Templates (used by forms for name generation)
  // Note: Admin management UI deleted
  async getNameTemplates(filters?: {
    entity_type?: string;
    active?: boolean;
    page?: number;
    size?: number;
  }) {
    const response: AxiosResponse = await this.api.get('/admin/name-templates', {
      params: filters,
    });
    return response.data;
  }

  async getNameTemplatesPreview(entity_type: string, client_id?: string, reference_date?: string) {
    const response: AxiosResponse = await this.api.get('/admin/name-templates/preview', {
      params: { entity_type, client_id, reference_date },
    });
    return response.data;
  }

  // Workflow templates (admin) and execute
  async getWorkflowTemplates(params?: { active?: boolean }) {
    const response: AxiosResponse = await this.api.get('/admin/workflow-templates', { params });
    return response.data;
  }

  async getWorkflowTemplate(id: string) {
    const response: AxiosResponse = await this.api.get(`/admin/workflow-templates/${id}`);
    return response.data;
  }

  async createWorkflowTemplate(data: {
    name: string;
    description?: string;
    active?: boolean;
    template_definition: Record<string, unknown>;
  }) {
    const response: AxiosResponse = await this.api.post('/admin/workflow-templates', data);
    return response.data;
  }

  async updateWorkflowTemplate(
    id: string,
    data: { name?: string; description?: string; active?: boolean; template_definition?: Record<string, unknown> }
  ) {
    const response: AxiosResponse = await this.api.patch(`/admin/workflow-templates/${id}`, data);
    return response.data;
  }

  async deleteWorkflowTemplate(id: string) {
    const response: AxiosResponse = await this.api.delete(`/admin/workflow-templates/${id}`);
    return response.data;
  }

  async executeWorkflow(templateId: string, body?: { name?: string; context?: Record<string, unknown> }) {
    const response: AxiosResponse = await this.api.post(`/workflows/execute/${templateId}`, body ?? {});
    return response.data;
  }

  async getGeneratedNamePreview(entity_type: string, client_id?: string, reference_date?: string) {
    try {
      const response: AxiosResponse = await this.api.get('/admin/name-templates/preview', {
        params: { entity_type, client_id, reference_date },
      });
      return response.data.preview;
    } catch (err) {
      // If endpoint doesn't exist, return null
      return null;
    }
  }

  /** Set the next value for an entity type's name sequence (e.g. sample, project). Requires config:edit. */
  async setSequenceStart(entity_type: string, start_value: number) {
    const response: AxiosResponse = await this.api.post(
      `/admin/sequences/${encodeURIComponent(entity_type)}/start`,
      { start_value }
    );
    return response.data;
  }

  // Help endpoints
  async getHelp(filters?: {
    role?: string;
    section?: string;
    page?: number;
    size?: number;
  }) {
    const config: {
      params?: {
        role?: string;
        section?: string;
        page?: number;
        size?: number;
      };
    } = {};
    if (filters && Object.keys(filters).length > 0) {
      config.params = filters;
      // Normalize role to slug format if provided (e.g., 'Lab Technician' -> 'lab-technician', 'Lab Manager' -> 'lab-manager')
      if (config.params.role) {
        config.params.role = config.params.role.toLowerCase().replace(' ', '-');
      }
    }
    const response: AxiosResponse = await this.api.get('/help', config);
    return response.data;
  }

  async getContextualHelp(section: string) {
    const response: AxiosResponse = await this.api.get('/help/contextual', {
      params: { section },
    });
    return response.data;
  }

  // Experiment endpoints (v1 API)
  async getExperiments(params?: {
    experiment_template_id?: string;
    status_id?: string;
    active?: boolean;
    mine?: boolean;
    page?: number;
    size?: number;
  }) {
    const response: AxiosResponse = await this.api.get('v1/experiments', { params });
    return response.data;
  }

  async getExperiment(id: string) {
    const response: AxiosResponse = await this.api.get(`v1/experiments/${id}`);
    return response.data;
  }

  async createExperiment(data: {
    name: string;
    description?: string;
    experiment_template_id?: string;
    status_id?: string;
    started_at?: string;
    completed_at?: string;
    custom_attributes?: Record<string, unknown>;
  }) {
    const response: AxiosResponse = await this.api.post('v1/experiments', data);
    return response.data;
  }

  async updateExperiment(id: string, data: {
    name?: string;
    description?: string;
    active?: boolean;
    experiment_template_id?: string;
    status_id?: string;
    started_at?: string;
    completed_at?: string;
    custom_attributes?: Record<string, unknown>;
  }) {
    const response: AxiosResponse = await this.api.patch(`v1/experiments/${id}`, data);
    return response.data;
  }

  async getExperimentLineage(id: string) {
    const response: AxiosResponse = await this.api.get(`v1/experiments/${id}/lineage`);
    return response.data;
  }

  async getSampleExperiments(sampleId: string) {
    const response: AxiosResponse = await this.api.get(`v1/experiments/by-sample/${sampleId}`);
    return response.data;
  }

  async linkSampleToExperiment(experimentId: string, data: {
    sample_id: string;
    role_in_experiment_id?: string;
    processing_conditions?: Record<string, unknown>;
    replicate_number?: number;
    test_id?: string;
    result_id?: string;
    custom_attributes?: Record<string, unknown>;
  }) {
    const response: AxiosResponse = await this.api.post(`v1/experiments/${experimentId}/samples`, data);
    return response.data;
  }

  /** Resolve plate/tube barcode or client_sample_id; optional process_id for eligibility (#24). */
  async resolveExperimentScan(barcode: string, opts?: { process_id?: string }) {
    const response: AxiosResponse = await this.api.post('v1/experiments/resolve-scan', {
      barcode,
      process_id: opts?.process_id,
    });
    return response.data as {
      barcode: string;
      match_type: 'container' | 'sample' | 'none';
      container_id?: string;
      container_name?: string;
      samples: Array<{
        sample_id: string;
        client_sample_id?: string;
        sample_name?: string;
        container_id?: string;
        container_name?: string;
        eligible?: boolean;
        ineligible_reason?: string;
      }>;
      total: number;
      eligible_total?: number;
    };
  }

  /** Link cohort samples and start experiment (locks cohort; Decision #24 gates). */
  async startExperiment(experimentId: string, data: { sample_ids: string[]; set_started_at?: boolean }) {
    const response: AxiosResponse = await this.api.post(`v1/experiments/${experimentId}/start`, data);
    return response.data as {
      experiment: unknown;
      linked_count: number;
      already_linked_count: number;
      cohort_locked: boolean;
      process_samples_updated?: number;
    };
  }

  async addExperimentDetailStep(experimentId: string, data: {
    detail_type: string;
    content?: Record<string, unknown>;
    sort_order?: number;
  }) {
    const response: AxiosResponse = await this.api.post(`v1/experiments/${experimentId}/details`, data);
    return response.data;
  }

  async linkExperiments(experimentId: string, linkedExperimentId: string) {
    const response: AxiosResponse = await this.api.post(`v1/experiments/${experimentId}/links`, {
      linked_experiment_id: linkedExperimentId,
    });
    return response.data;
  }

  // Experiment templates (v1 API)
  async getExperimentTemplates(params?: {
    active?: boolean;
    include_inactive?: boolean;
    page?: number;
    size?: number;
  }) {
    const response: AxiosResponse = await this.api.get('v1/experiment-templates', { params });
    return response.data;
  }

  async getExperimentTemplate(id: string) {
    const response: AxiosResponse = await this.api.get(`v1/experiment-templates/${id}`);
    return response.data;
  }

  async createExperimentTemplate(data: {
    name: string;
    description?: string;
    lifecycle_type?: string;
    template_definition?: Record<string, unknown>;
    custom_attributes?: Record<string, unknown>;
  }) {
    const response: AxiosResponse = await this.api.post('v1/experiment-templates', data);
    return response.data;
  }

  async updateExperimentTemplate(id: string, data: {
    name?: string;
    description?: string;
    active?: boolean;
    lifecycle_type?: string;
    template_definition?: Record<string, unknown>;
    custom_attributes?: Record<string, unknown>;
  }) {
    const response: AxiosResponse = await this.api.patch(`v1/experiment-templates/${id}`, data);
    return response.data;
  }

  async deleteExperimentTemplate(id: string) {
    await this.api.delete(`v1/experiment-templates/${id}`);
  }

  // ELN Processes (Phase 1–3) — definitions + instances + typed steps
  async getElnProcesses(params?: {
    active?: boolean;
    mine?: boolean;
    page?: number;
    size?: number;
  }) {
    const response: AxiosResponse = await this.api.get('v1/eln-processes', { params });
    return response.data;
  }

  async getElnProcess(id: string) {
    const response: AxiosResponse = await this.api.get(`v1/eln-processes/${id}`);
    return response.data;
  }

  async createElnProcess(data: {
    name: string;
    description?: string;
    status_id?: string;
    process_definition_id?: string;
    steps?: Array<{
      experiment_template_id: string;
      step_kind?: 'eln_experiment' | 'lims_run';
      execution_mode?: 'eln_experiment' | 'lims_run';
      name?: string;
      sort_order?: number;
    }>;
  }) {
    const response: AxiosResponse = await this.api.post('v1/eln-processes', data);
    return response.data;
  }

  async updateElnProcess(id: string, data: {
    name?: string;
    description?: string;
    active?: boolean;
    status_id?: string;
  }) {
    const response: AxiosResponse = await this.api.patch(`v1/eln-processes/${id}`, data);
    return response.data;
  }

  async deleteElnProcess(id: string) {
    await this.api.delete(`v1/eln-processes/${id}`);
  }

  async getElnProcessSteps(processId: string) {
    const response: AxiosResponse = await this.api.get(`v1/eln-processes/${processId}/steps`);
    return response.data;
  }

  async addElnProcessStep(processId: string, data: {
    experiment_template_id: string;
    step_kind?: 'eln_experiment' | 'lims_run';
    execution_mode?: 'eln_experiment' | 'lims_run';
    name?: string;
    sort_order?: number;
  }) {
    const response: AxiosResponse = await this.api.post(
      `v1/eln-processes/${processId}/steps`,
      data,
    );
    return response.data;
  }

  async updateElnProcessStep(
    processId: string,
    stepId: string,
    data: {
      name?: string;
      experiment_template_id?: string;
      experiment_id?: string;
      current_lims_run_id?: string;
      sort_order?: number;
      step_kind?: string;
      execution_mode?: string;
    },
  ) {
    const response: AxiosResponse = await this.api.patch(
      `v1/eln-processes/${processId}/steps/${stepId}`,
      data,
    );
    return response.data;
  }

  async removeElnProcessStep(processId: string, stepId: string) {
    await this.api.delete(`v1/eln-processes/${processId}/steps/${stepId}`);
  }

  async reorderElnProcessSteps(processId: string, stepIds: string[]) {
    const response: AxiosResponse = await this.api.post(
      `v1/eln-processes/${processId}/steps/reorder`,
      { step_ids: stepIds },
    );
    return response.data;
  }

  /** Start/materialize a step (Experiment or lazy LimsRun); sample_ids start cohort (Decision #24). */
  async startElnProcessStep(
    processId: string,
    stepId: string,
    data?: { name?: string; force_new?: boolean; sample_ids?: string[] },
  ) {
    const response: AxiosResponse = await this.api.post(
      `v1/eln-processes/${processId}/steps/${stepId}/start`,
      data ?? {},
    );
    return response.data;
  }

  /** @deprecated Prefer startElnProcessStep */
  async instantiateElnProcessStep(
    processId: string,
    stepId: string,
    data?: { name?: string; force_new?: boolean; sample_ids?: string[] },
  ) {
    return this.startElnProcessStep(processId, stepId, data);
  }

  async getElnProcessStepEligibleSamples(processId: string, stepId: string) {
    const response: AxiosResponse = await this.api.get(
      `v1/eln-processes/${processId}/steps/${stepId}/eligible-samples`,
    );
    return response.data;
  }

  async getCohortEligibleSamples() {
    const response: AxiosResponse = await this.api.get('v1/experiments/cohort-eligible-samples');
    return response.data;
  }

  async getElnProcessSamples(
    processId: string,
    params?: { current_step_id?: string; sample_status?: string },
  ) {
    const response: AxiosResponse = await this.api.get(
      `v1/eln-processes/${processId}/samples`,
      { params },
    );
    return response.data;
  }

  async assignElnProcessSamples(
    processId: string,
    data: { sample_ids: string[]; set_to_first_step?: boolean },
  ) {
    const response: AxiosResponse = await this.api.post(
      `v1/eln-processes/${processId}/samples`,
      data,
    );
    return response.data;
  }

  async removeElnProcessSample(processId: string, sampleId: string) {
    await this.api.delete(`v1/eln-processes/${processId}/samples/${sampleId}`);
  }

  async setElnProcessSampleStep(
    processId: string,
    sampleId: string,
    data: { step_id?: string | null; status?: string },
  ) {
    const response: AxiosResponse = await this.api.patch(
      `v1/eln-processes/${processId}/samples/${sampleId}/step`,
      data,
    );
    return response.data;
  }

  async advanceElnProcessSample(processId: string, sampleId: string) {
    const response: AxiosResponse = await this.api.post(
      `v1/eln-processes/${processId}/samples/${sampleId}/advance`,
    );
    return response.data;
  }

  // ELN Process Definitions (Phase 3)
  async getElnProcessDefinitions(params?: {
    active?: boolean;
    page?: number;
    size?: number;
  }) {
    const response: AxiosResponse = await this.api.get('v1/eln-process-definitions', {
      params,
    });
    return response.data;
  }

  async getElnProcessDefinition(id: string) {
    const response: AxiosResponse = await this.api.get(`v1/eln-process-definitions/${id}`);
    return response.data;
  }

  async createElnProcessDefinition(data: {
    name: string;
    description?: string;
    steps?: Array<{
      experiment_template_id?: string;
      analysis_id?: string;
      step_kind?: 'eln_experiment' | 'lims_run';
      execution_mode?: 'eln_experiment' | 'lims_run';
      name?: string;
      sort_order?: number;
    }>;
  }) {
    const response: AxiosResponse = await this.api.post('v1/eln-process-definitions', data);
    return response.data;
  }

  async updateElnProcessDefinition(
    id: string,
    data: { name?: string; description?: string; active?: boolean },
  ) {
    const response: AxiosResponse = await this.api.patch(
      `v1/eln-process-definitions/${id}`,
      data,
    );
    return response.data;
  }

  async addElnProcessDefinitionStep(
    definitionId: string,
    data: {
      experiment_template_id?: string;
      analysis_id?: string;
      step_kind?: 'eln_experiment' | 'lims_run';
      execution_mode?: 'eln_experiment' | 'lims_run';
      name?: string;
      sort_order?: number;
    },
  ) {
    const response: AxiosResponse = await this.api.post(
      `v1/eln-process-definitions/${definitionId}/steps`,
      data,
    );
    return response.data;
  }

  async instantiateFromElnProcessDefinition(
    definitionId: string,
    data?: {
      name?: string;
      description?: string;
      sample_ids?: string[];
      set_to_first_step?: boolean;
    },
  ) {
    const response: AxiosResponse = await this.api.post(
      `v1/eln-process-definitions/${definitionId}/instantiate`,
      data ?? {},
    );
    return response.data;
  }

  /** Sample-scoped process journey (Decision #7) */
  async getSampleJourney(sampleId: string) {
    const response: AxiosResponse = await this.api.get(`v1/samples/${sampleId}/journey`);
    return response.data;
  }

  // Experiment Entries (Phase 2)
  async getExperimentEntries(
    experimentId: string,
    params?: { active?: boolean; include_values?: boolean },
  ) {
    const response: AxiosResponse = await this.api.get(
      `v1/experiments/${experimentId}/entries`,
      { params },
    );
    return response.data;
  }

  async createExperimentEntry(
    experimentId: string,
    data: {
      entry_type: string;
      name: string;
      description?: string;
      predefined_entry_key?: string;
      sort_order?: number;
      config?: Record<string, unknown>;
      process_step_id?: string;
      fields?: Array<{
        field_definition_id: string;
        sort_order?: number;
        visible?: boolean;
        write_back_target?: string;
      }>;
    },
  ) {
    const response: AxiosResponse = await this.api.post(
      `v1/experiments/${experimentId}/entries`,
      { ...data, experiment_id: experimentId },
    );
    return response.data;
  }

  async instantiateExperimentEntries(
    experimentId: string,
    data?: { process_step_id?: string; skip_if_exists?: boolean },
  ) {
    const response: AxiosResponse = await this.api.post(
      `v1/experiments/${experimentId}/entries/instantiate`,
      data ?? {},
    );
    return response.data;
  }

  async getEntry(entryId: string) {
    const response: AxiosResponse = await this.api.get(`v1/entries/${entryId}`);
    return response.data;
  }

  async updateEntry(
    entryId: string,
    data: {
      name?: string;
      description?: string;
      active?: boolean;
      sort_order?: number;
      config?: Record<string, unknown>;
    },
  ) {
    const response: AxiosResponse = await this.api.patch(`v1/entries/${entryId}`, data);
    return response.data;
  }

  async deleteEntry(entryId: string) {
    await this.api.delete(`v1/entries/${entryId}`);
  }

  async getEntryValues(entryId: string, params?: { sample_id?: string }) {
    const response: AxiosResponse = await this.api.get(`v1/entries/${entryId}/values`, {
      params,
    });
    return response.data;
  }

  async upsertEntryValues(
    entryId: string,
    values: Array<{
      field_definition_id: string;
      sample_id?: string;
      row_key?: string;
      value_text?: string;
      value_number?: number;
      value_list_entry_id?: string;
      value_date?: string;
      value_boolean?: boolean;
      value_json?: unknown;
      apply_write_back?: boolean;
    }>,
  ) {
    const response: AxiosResponse = await this.api.put(`v1/entries/${entryId}/values`, {
      values,
    });
    return response.data;
  }

  async deleteEntryRow(entryId: string, rowKey: string) {
    const response: AxiosResponse = await this.api.delete(
      `v1/entries/${entryId}/rows/${encodeURIComponent(rowKey)}`,
    );
    return response.data;
  }

  async getEntryGrid(entryId: string) {
    const response: AxiosResponse = await this.api.get(`v1/entries/${entryId}/grid`);
    return response.data;
  }

  async exportEntry(entryId: string, format: 'json' | 'csv' = 'json') {
    const response: AxiosResponse = await this.api.get(`v1/entries/${entryId}/export`, {
      params: { format },
      responseType: format === 'csv' ? 'blob' : 'json',
    });
    return response.data;
  }

  async submitEntry(entryId: string) {
    const response: AxiosResponse = await this.api.post(`v1/entries/${entryId}/submit`);
    return response.data;
  }

  async getAliquotMethods() {
    const response: AxiosResponse = await this.api.get('v1/entries/aliquot-methods');
    return response.data;
  }

  async getAliquotPlan(entryId: string) {
    const response: AxiosResponse = await this.api.get(`v1/entries/${entryId}/aliquot-plan`);
    return response.data;
  }

  async getDestSampleTypes(
    sourceSampleId: string,
    operation: AliquotOperation,
  ): Promise<DestSampleTypeOptionsResponse> {
    const response: AxiosResponse<DestSampleTypeOptionsResponse> = await this.api.get(
      'v1/entries/dest-sample-types',
      {
        params: {
          source_sample_id: sourceSampleId,
          operation,
        },
      },
    );
    return response.data;
  }

  async getSampleTypeTransitions(operation?: TransitionOperation) {
    const response: AxiosResponse = await this.api.get(
      'v1/sample-type-transitions',
      { params: operation ? { operation } : undefined },
    );
    return response.data;
  }

  async createSampleTypeTransition(data: {
    source_sample_type: string;
    operation: TransitionOperation;
    allowed_dest_sample_type: string;
    active?: boolean;
  }) {
    const response: AxiosResponse = await this.api.post(
      'v1/sample-type-transitions',
      data,
    );
    return response.data;
  }

  async updateSampleTypeTransition(
    id: string,
    data: {
      source_sample_type?: string;
      operation?: TransitionOperation;
      allowed_dest_sample_type?: string;
      active?: boolean;
    },
  ) {
    const response: AxiosResponse = await this.api.patch(
      `v1/sample-type-transitions/${id}`,
      data,
    );
    return response.data;
  }

  async deleteSampleTypeTransition(id: string) {
    await this.api.delete(`v1/sample-type-transitions/${id}`);
  }

  async saveAliquotPlan(
    entryId: string,
    data: {
      method: AliquotMethod;
      default_dest_sample_type: string | null;
      default_dest_container_type: string | null;
      lines: Array<Record<string, unknown>>;
    },
  ) {
    const response: AxiosResponse = await this.api.put(
      `v1/entries/${entryId}/aliquot-plan`,
      data,
    );
    return response.data;
  }

  async executeAliquotPlan(
    entryId: string,
    data?: { dry_run?: boolean; lines?: Array<Record<string, unknown>> },
  ) {
    const response: AxiosResponse = await this.api.post(`v1/entries/${entryId}/execute`, data || {});
    return response.data;
  }

  // SOP parse jobs (v1 API)
  async createSopParseJob(sopFile: File, instrumentFile: File) {
    const form = new FormData();
    form.append('sop_file', sopFile);
    form.append('instrument_file', instrumentFile);
    const response: AxiosResponse = await this.api.post('v1/sop-parse', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data as { id: string; status: string };
  }

  async getSopParseJob(jobId: string) {
    const response: AxiosResponse = await this.api.get(`v1/sop-parse/${jobId}`);
    return response.data as { id: string; status: string; result?: Record<string, unknown> };
  }

  async applySopParseJob(jobId: string) {
    const response: AxiosResponse = await this.api.post(`v1/sop-parse/${jobId}/apply`);
    return response.data as { job_id: string; experiment_template_id: string };
  }

  // Admin Help CRUD endpoints
  async createHelpEntry(data: {
    section: string;
    content: string;
    role_filter: string | null;
  }) {
    const response: AxiosResponse = await this.api.post('/help/admin/help', data);
    return response.data;
  }

  async updateHelpEntry(
    id: string,
    data: {
      section?: string;
      content?: string;
      role_filter?: string | null;
      active?: boolean;
    }
  ) {
    const response: AxiosResponse = await this.api.patch(`/help/admin/help/${id}`, data);
    return response.data;
  }

  async deleteHelpEntry(id: string) {
    const response: AxiosResponse = await this.api.delete(`/help/admin/help/${id}`);
    return response.data;
  }

  // ── Experiment Runs ────────────────────────────────────────────────────────

  async getLimsRuns(params?: {
    template_id?: string;
    status?: string;
    mine?: boolean;
    page?: number;
    size?: number;
  }) {
    const response: AxiosResponse = await this.api.get('/v1/lims-runs', { params });
    return response.data;
  }

  async getLimsRun(id: string) {
    const response: AxiosResponse = await this.api.get(`/v1/lims-runs/${id}`);
    return response.data;
  }

  async createLimsRun(data: {
    name: string;
    description?: string;
    experiment_template_id: string;
    analysis_id?: string | null;
  }) {
    const response: AxiosResponse = await this.api.post('/v1/lims-runs', data);
    return response.data;
  }

  async updateLimsRun(
    id: string,
    data: {
      name?: string;
      description?: string;
      analysis_id?: string | null;
      clear_analysis?: boolean;
    },
  ) {
    const response: AxiosResponse = await this.api.patch(`/v1/lims-runs/${id}`, data);
    return response.data;
  }

  async orderLimsRun(id: string) {
    const response: AxiosResponse = await this.api.patch(`/v1/lims-runs/${id}/order`);
    return response.data;
  }

  async startLimsRun(
    id: string,
    body?: {
      sample_ids?: string[];
      instrument_type_id?: string;
      acknowledge_no_analysis?: boolean;
    },
  ) {
    const response: AxiosResponse = await this.api.patch(
      `/v1/lims-runs/${id}/start`,
      body ?? {},
    );
    return response.data;
  }

  async setLimsRunCohort(id: string, sampleIds: string[]) {
    const response: AxiosResponse = await this.api.put(`/v1/lims-runs/${id}/cohort`, {
      sample_ids: sampleIds,
    });
    return response.data;
  }

  async markResultsReceived(id: string) {
    const response: AxiosResponse = await this.api.patch(`/v1/lims-runs/${id}/results-received`);
    return response.data;
  }

  async reviewLimsRun(id: string, notes?: string) {
    const response: AxiosResponse = await this.api.patch(`/v1/lims-runs/${id}/review`, { notes });
    return response.data;
  }

  async publishLimsRun(id: string) {
    const response: AxiosResponse = await this.api.patch(`/v1/lims-runs/${id}/complete`);
    return response.data;
  }

  /** Dry-run of promote-on-publish (creates/updates/conflicts). */
  async getLimsRunPromotionPreview(id: string): Promise<PromotionPreview> {
    const response: AxiosResponse<PromotionPreview> = await this.api.get(
      `/v1/lims-runs/${id}/promotion/preview`,
    );
    return response.data;
  }

  async cancelLimsRun(id: string) {
    const response: AxiosResponse = await this.api.patch(`/v1/lims-runs/${id}/cancel`);
    return response.data;
  }

  async substituteLimsRunInstrumentType(
    id: string,
    data: { instrument_type_id: string; reason: string },
  ) {
    const response: AxiosResponse = await this.api.post(
      `/v1/lims-runs/${id}/substitute-instrument-type`,
      data,
    );
    return response.data;
  }

  async failLimsRun(id: string, reason: string) {
    const response: AxiosResponse = await this.api.post(`/v1/lims-runs/${id}/fail`, { reason });
    return response.data;
  }

  async createLimsRunRerun(id: string, name?: string) {
    const response: AxiosResponse = await this.api.post(`/v1/lims-runs/${id}/rerun`, name ? { name } : {});
    return response.data;
  }

  async getLimsRunValueChoices(id: string) {
    const response: AxiosResponse = await this.api.get(`/v1/lims-runs/${id}/value-choices`);
    return response.data;
  }

  async acceptLimsRunValue(
    id: string,
    body: {
      sample_id: string;
      analyte_id: string;
      replicate: number;
      accepted_lims_run_id: string;
      reason: string;
      override_failed?: boolean;
    }
  ) {
    const response: AxiosResponse = await this.api.post(`/v1/lims-runs/${id}/value-choices`, body);
    return response.data;
  }

  async getLimsRunData(id: string, params?: { page?: number; size?: number }) {
    const response: AxiosResponse = await this.api.get(`/v1/lims-runs/${id}/data`, { params });
    return response.data;
  }

  // ── Dose Response ──────────────────────────────────────────────────────────

  async triggerDoseResponseFit(runId: string) {
    const response: AxiosResponse = await this.api.post(`/v1/lims-runs/${runId}/dose-response/fit`);
    return response.data;
  }

  async triggerDoseResponseRefit(runId: string, sampleId: string) {
    const response: AxiosResponse = await this.api.post(`/v1/lims-runs/${runId}/dose-response/refit/${sampleId}`);
    return response.data;
  }

  async getDoseResponseSummary(runId: string) {
    const response: AxiosResponse = await this.api.get(`/v1/lims-runs/${runId}/dose-response/summary`);
    return response.data;
  }

  async getDoseResponseResults(
    runId: string,
    params: { category?: string; review_status?: string; page?: number; size?: number }
  ) {
    const response: AxiosResponse = await this.api.get(
      `/v1/lims-runs/${runId}/dose-response/results`,
      { params }
    );
    return response.data;
  }

  async getDoseResponseResult(runId: string, resultId: string) {
    const response: AxiosResponse = await this.api.get(
      `/v1/lims-runs/${runId}/dose-response/results/${resultId}`
    );
    return response.data;
  }

  async reviewDoseResponseResult(runId: string, resultId: string, reviewStatus: string, notes?: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/lims-runs/${runId}/dose-response/results/${resultId}/review`,
      { status: reviewStatus, notes }
    );
    return response.data;
  }

  async batchReviewDoseResponse(runId: string, category: string, reviewStatus: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/lims-runs/${runId}/dose-response/results/batch-review`,
      { category, status: reviewStatus }
    );
    return response.data;
  }

  async excludeDataPoint(dataId: string, reason?: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/lims-runs/data/${dataId}/exclude`,
      { reason }
    );
    return response.data;
  }

  async unexcludeDataPoint(dataId: string) {
    const response: AxiosResponse = await this.api.delete(
      `/v1/lims-runs/data/${dataId}/exclude`
    );
    return response.data;
  }

  async getConfiguringAgentSettings() {
    const response: AxiosResponse = await this.api.get('/v1/configuring-agent/settings');
    return response.data;
  }

  async saveConfiguringAgentSettings(provider: string, model: string | null) {
    const response: AxiosResponse = await this.api.put('/v1/configuring-agent/settings', {
      provider,
      model,
    });
    return response.data;
  }

  async setConfiguringAgentKey(apiKey: string) {
    const response: AxiosResponse = await this.api.put('/v1/configuring-agent/settings/key', {
      api_key: apiKey,
    });
    return response.data;
  }

  async clearConfiguringAgentKey() {
    const response: AxiosResponse = await this.api.delete('/v1/configuring-agent/settings/key');
    return response.data;
  }

  async getConfiguringAgentModels(provider: string) {
    const response: AxiosResponse = await this.api.get('/v1/configuring-agent/models', {
      params: { provider },
    });
    return response.data;
  }

  async getConfigurations() {
    const response: AxiosResponse = await this.api.get('/v1/configuring-agent/configurations');
    return response.data;
  }

  async createConfiguration(name: string, description?: string) {
    const response: AxiosResponse = await this.api.post('/v1/configuring-agent/configurations', {
      name,
      description: description || null,
    });
    return response.data;
  }

  async getConfiguration(id: string) {
    const response: AxiosResponse = await this.api.get(`/v1/configuring-agent/configurations/${id}`);
    return response.data;
  }

  async uploadConfigurationDocument(configurationId: string, file: File) {
    const form = new FormData();
    form.append('file', file);
    const response: AxiosResponse = await this.api.post(
      `/v1/configuring-agent/configurations/${configurationId}/documents`,
      form
    );
    return response.data;
  }

  async startConfigurationRun(configurationId: string, goalNote?: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/configuring-agent/configurations/${configurationId}/runs`,
      { goal_note: goalNote || null }
    );
    return response.data;
  }

  async getConfigurationRun(runId: string) {
    const response: AxiosResponse = await this.api.get(`/v1/configuring-agent/runs/${runId}`);
    return response.data;
  }

  async acceptConfigurationStep(runId: string, stepId: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/configuring-agent/runs/${runId}/steps/${stepId}/accept`
    );
    return response.data;
  }

  async skipConfigurationStep(runId: string, stepId: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/configuring-agent/runs/${runId}/steps/${stepId}/skip`
    );
    return response.data;
  }

  async redoConfigurationStep(runId: string, stepId: string, feedback: string) {
    const response: AxiosResponse = await this.api.post(
      `/v1/configuring-agent/runs/${runId}/steps/${stepId}/redo`,
      { feedback }
    );
    return response.data;
  }

  async includeConfigurationStep(runId: string, stepId: string, include: boolean) {
    const response: AxiosResponse = await this.api.post(
      `/v1/configuring-agent/runs/${runId}/steps/${stepId}/include`,
      { include }
    );
    return response.data;
  }

  async applyConfigurationRun(runId: string, secondConfirm = false) {
    const response: AxiosResponse = await this.api.post(
      `/v1/configuring-agent/runs/${runId}/apply`,
      { second_confirm: secondConfirm }
    );
    return response.data;
  }
}

export const apiService = new ApiService();
