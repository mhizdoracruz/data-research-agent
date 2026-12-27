/**
 * Phase C1: Strict TypeScript contracts mirroring the FastAPI B1–B5 Pydantic schemas
 * in api/main.py, api/discovery_explorer.py, api/data_preparation.py,
 * api/descriptive_stats.py, api/method_recommender.py, and api/report_exporter.py.
 */

// ---------------------------------------------------------------------------
// System & Structured API Errors
// ---------------------------------------------------------------------------

export interface HealthResponse {
  status: 'ok';
  service: string;
  timestamp_utc: string;
  engines: {
    discovery_explorer: 'ready';
    data_preparation: 'ready';
    descriptive_stats: 'ready';
    method_recommender: 'ready';
    report_exporter: 'ready';
  };
}

export interface ApiErrorDetail {
  code: string;
  message: string;
  details?: unknown;
}

export interface ApiErrorEnvelope {
  detail?: unknown;
  error?: ApiErrorDetail;
}

// ---------------------------------------------------------------------------
// Phase B1: Discovery, Schema Profiling & Exploration Sessions
// ---------------------------------------------------------------------------

export type SourceMode = 'warehouse_single' | 'warehouse_merged' | 'local_upload';

export type SemanticRole =
  | 'temporal'
  | 'numeric_continuous'
  | 'numeric_discrete'
  | 'categorical'
  | 'boolean'
  | 'identifier_or_text';

export interface CategoryFrequency {
  value: string;
  count: number;
  percentage: number;
}

export interface VariableProfile {
  name: string;
  pandas_dtype: string;
  semantic_role: SemanticRole;
  total_rows: number;
  non_null_count: number;
  missing_count: number;
  missing_pct: number;
  unique_count: number;
  sample_values: unknown[];
  top_categories: CategoryFrequency[];
  mean: number | null;
  std: number | null;
  min_val: number | null;
  q25: number | null;
  median: number | null;
  q75: number | null;
  max_val: number | null;
  zero_count: number | null;
  negative_count: number | null;
  iqr_outlier_count: number | null;
  earliest_timestamp: string | null;
  latest_timestamp: string | null;
  selected: boolean;
  exploration_notes: string[];
}

export interface DatasetVersionRecord {
  version_id: string;
  parent_version_id: string | null;
  created_at_utc: string;
  table_path: string;
  sha256_checksum: string;
  row_count: number;
  column_count: number;
  operation_summary: string;
  is_baseline: boolean;
}

export interface UserSelectionSpec {
  selected_columns: string[];
  category_filters?: Record<string, string[]>;
  min_year?: number | null;
  max_year?: number | null;
}

export interface DatasetSession {
  session_id: string;
  created_at_utc: string;
  updated_at_utc: string;
  source_mode: SourceMode;
  dataset_title: string;
  provenance_artifacts: Record<string, unknown>[];
  base_table_path: string;
  working_table_path: string;
  current_version_id: string | null;
  baseline_version_id: string | null;
  version_history: DatasetVersionRecord[];
  row_count: number;
  column_count: number;
  variable_profiles: VariableProfile[];
  active_selection: UserSelectionSpec;
  transformations: Record<string, unknown>[];
}

export interface DatasetPreviewPage {
  session_id: string;
  total_rows: number;
  total_columns: number;
  offset: number;
  limit: number;
  columns: string[];
  rows: Record<string, unknown>[];
}

// ---------------------------------------------------------------------------
// Phase B2: User-Approved Data Preparation & Immutable Versioning
// ---------------------------------------------------------------------------

export interface SessionVersionsResponse {
  session_id: string;
  current_version_id: string | null;
  baseline_version_id: string | null;
  total_versions: number;
  versions: DatasetVersionRecord[];
}

export interface DeduplicationRule {
  enabled: boolean;
  subset_columns?: string[] | null;
  keep?: 'first' | 'last';
}

export type FormatStrategy =
  | 'strip_whitespace'
  | 'lowercase'
  | 'uppercase'
  | 'titlecase'
  | 'to_numeric'
  | 'to_datetime_iso'
  | 'replace_values';

export interface FormatStandardizationRule {
  column: string;
  strategy: FormatStrategy;
  replace_map?: Record<string, unknown>;
}

export type MissingValueStrategy =
  | 'drop_rows'
  | 'impute_mean'
  | 'impute_median'
  | 'impute_mode'
  | 'impute_constant'
  | 'forward_fill'
  | 'backward_fill'
  | 'linear_interpolate';

export interface MissingValueRule {
  column: string;
  strategy: MissingValueStrategy;
  constant_value?: unknown;
  sort_by_column?: string | null;
  approve_row_order_interpolation?: boolean;
}

export type OutlierStrategy = 'winsorize_iqr' | 'remove_iqr_rows' | 'clip_bounds';

export interface OutlierRule {
  column: string;
  strategy: OutlierStrategy;
  iqr_multiplier?: number;
  min_bound?: number | null;
  max_bound?: number | null;
}

export interface CleaningPlanSpec {
  deduplication?: DeduplicationRule | null;
  format_rules?: FormatStandardizationRule[];
  missing_rules?: MissingValueRule[];
  outlier_rules?: OutlierRule[];
  reset_to_baseline?: boolean;
}

export interface RecommendationItem {
  rule_category: 'deduplication' | 'format' | 'missing_values' | 'outliers';
  target_column: string | null;
  recommended_strategy: string;
  confidence: 'high' | 'medium' | 'heuristic';
  evidence: string;
  rationale: string;
  assumptions: string;
  limitations: string;
}

export interface CleaningRecommendation {
  session_id: string;
  evaluated_version_id: string;
  requires_explicit_user_approval: boolean;
  duplicate_row_count: number;
  items: RecommendationItem[];
  suggested_plan: CleaningPlanSpec;
  rationale: string[];
}

export interface ColumnDiffSummary {
  column: string;
  nulls_before: number;
  nulls_after: number;
  dtype_before: string;
  dtype_after: string;
  imputed_cells: number;
  converted_cells: number;
  invalidated_cells: number;
  modified_cells: number;
  unique_changed_cells: number;
  action_summary: string;
}

export interface BeforeAfterDiff {
  input_version_id: string;
  output_version_id: string;
  input_sha256: string;
  output_sha256: string;
  execution_order: string[];
  rows_before: number;
  rows_after: number;
  rows_removed: number;
  retained_rows: number;
  columns_before: number;
  columns_after: number;
  schema_preserved: boolean;
  schema_notes: string[];
  total_nulls_before: number;
  total_nulls_after: number;
  duplicate_rows_removed: number;
  total_unique_changed_cells: number;
  total_imputed_cells: number;
  total_converted_cells: number;
  total_invalidated_cells: number;
  total_modified_cells: number;
  column_diffs: ColumnDiffSummary[];
  applied_steps: string[];
}

export interface PreparationResult {
  session: DatasetSession;
  version_record: DatasetVersionRecord;
  diff: BeforeAfterDiff;
}

export interface RollbackVersionRequest {
  target_version_id: string;
}

// ---------------------------------------------------------------------------
// Phase B3: Exploratory & Descriptive Statistics
// ---------------------------------------------------------------------------

export interface CrossTabRequest {
  row_variable: string;
  col_variable: string;
  value_variable?: string | null;
  agg_func?: 'count' | 'mean' | 'sum' | 'median';
  normalize?: 'none' | 'index' | 'columns' | 'all';
}

export interface CrossTabResult {
  row_variable: string;
  col_variable: string;
  value_variable: string | null;
  agg_func: string;
  normalize: string;
  valid_observations: number;
  excluded_observations: number;
  col_headers: string[];
  rows: Record<string, unknown>[];
}

export interface CorrelationMatrixSpec {
  method: 'pearson' | 'spearman';
  variables: string[];
  matrix: (number | null)[][];
  pairwise_n_matrix: number[][];
}

export interface DescriptiveAnalysisProvenance {
  session_id: string;
  dataset_title: string;
  source_mode: string;
  dataset_version_id: string;
  dataset_table_path: string;
  dataset_sha256: string;
  sha256_verified: boolean;
  row_count_analyzed: number;
  column_count_analyzed: number;
  engine_version: string;
}

export interface DescriptiveAnalysisRequest {
  selected_variables?: string[] | null;
  crosstab?: CrossTabRequest | null;
  top_n_categories?: number;
  include_charts?: boolean;
  max_plot_points?: number;
}

export interface FrequencyRow {
  category: string;
  count: number;
  pct: number;
  total_pct: number;
  cumulative_pct: number;
}

export interface FrequencyTable {
  column: string;
  total_rows: number;
  total_valid: number;
  missing: number;
  unique_categories: number;
  displayed_categories: number;
  truncated_categories: number;
  mode_value: string | null;
  rows: FrequencyRow[];
}

export interface NumericSummaryStats {
  column: string;
  total_rows: number;
  count: number;
  missing: number;
  non_numeric_coerced: number;
  mean: number;
  std: number;
  variance: number;
  std_error: number;
  min_val: number;
  q25: number;
  median: number;
  q75: number;
  max_val: number;
  iqr: number;
  skewness: number | null;
  kurtosis: number | null;
  cv_pct: number | null;
}

export type PlotlyChartType =
  | 'time_series'
  | 'histogram'
  | 'box'
  | 'bar_frequency'
  | 'grouped_bar'
  | 'heatmap';

export interface PlotlyChartSpec {
  chart_id: string;
  chart_type: PlotlyChartType;
  title: string;
  subtitle: string;
  variables_used: string[];
  downsampled: boolean;
  original_point_count: number | null;
  plotted_point_count: number | null;
  data: Record<string, unknown>[];
  layout: Record<string, unknown>;
}

export interface StatisticalWarning {
  code: string;
  severity: 'info' | 'warning';
  variable: string | null;
  message: string;
}

export interface DescriptiveAnalysisResult {
  session_id: string;
  generated_at_utc: string;
  provenance: DescriptiveAnalysisProvenance;
  row_count: number;
  analyzed_columns: string[];
  numeric_summaries: NumericSummaryStats[];
  frequency_tables: FrequencyTable[];
  crosstab: CrossTabResult | null;
  pearson_correlation: CorrelationMatrixSpec | null;
  spearman_correlation: CorrelationMatrixSpec | null;
  charts: PlotlyChartSpec[];
  warnings: StatisticalWarning[];
}

// ---------------------------------------------------------------------------
// Phase B4: Inferential Method Recommendations & User-Controlled Execution
// ---------------------------------------------------------------------------

export type StatisticalMethodId =
  | 'time_series_trend_and_breaks'
  | 'ols_multiple_regression'
  | 'correlation_analysis'
  | 'group_comparison_parametric'
  | 'group_comparison_nonparametric'
  | 'categorical_association';

export type MethodCategory =
  | 'Time Series & Econometrics'
  | 'Regression'
  | 'Bivariate Association'
  | 'Group Comparison';

export type MethodSuitability = 'recommended' | 'applicable' | 'caution';

export interface InferentialAnalysisProvenance {
  session_id: string;
  dataset_title: string;
  source_mode: string;
  dataset_version_id: string;
  dataset_table_path: string;
  dataset_sha256: string;
  sha256_verified: boolean;
  row_count_loaded: number;
  engine_version: string;
}

export interface MethodExecutionSpec {
  method_id: StatisticalMethodId;
  parameters: Record<string, unknown>;
}

export interface MethodRecommendation {
  method_id: StatisticalMethodId;
  title: string;
  category: MethodCategory;
  suitability: MethodSuitability;
  suggested_parameters: Record<string, unknown>;
  rationale: string;
  assumptions: string[];
  limitations: string;
}

export interface MethodRecommendationResponse {
  session_id: string;
  evaluated_version_id: string;
  research_question: string;
  requires_user_selection: boolean;
  recommendations: MethodRecommendation[];
}

export interface MethodResult {
  method_id: StatisticalMethodId;
  title: string;
  parameters_used: Record<string, unknown>;
  sample_size_used: number;
  alpha: number;
  headline_finding: string;
  summary_metrics: Record<string, unknown>;
  result_table: Record<string, unknown>[];
  assumption_warnings: string[];
  interpretation: string;
  chart: PlotlyChartSpec | null;
}

export interface StatisticalExecutionRequest {
  selected_methods: MethodExecutionSpec[];
  alpha?: number;
}

export interface StatisticalExecutionResponse {
  session_id: string;
  provenance: InferentialAnalysisProvenance;
  executed_at_utc: string;
  alpha: number;
  results: MethodResult[];
}

// ---------------------------------------------------------------------------
// Phase B5: Reproducible Report Export & Artifact Downloads
// ---------------------------------------------------------------------------

export type ExportFormat = 'markdown' | 'html' | 'docx' | 'json' | 'zip';

export interface ReportProvenanceSummary {
  session_id: string;
  dataset_title: string;
  source_mode: string;
  active_version_id: string;
  active_table_path: string;
  active_table_sha256: string;
  sha256_verified: boolean;
  lineage_versions_verified: number;
  row_count: number;
  column_count: number;
  selected_variables: string[];
  includes_b3_descriptive: boolean;
  includes_b4_inferential: boolean;
  b3_executed_at_utc: string | null;
  b4_executed_at_utc: string | null;
  exporter_version: string;
}

export interface ExportReportApiRequest {
  report_title: string;
  author_name?: string;
  research_question?: string;
  executive_notes?: string;
  formats: ExportFormat[];
  include_dataset_snapshot_in_zip?: boolean;
  descriptive_results?: DescriptiveAnalysisResult | null;
  inferential_results?: StatisticalExecutionResponse | null;
}

export interface ApiExportedArtifactRecord {
  artifact_id: string;
  format: ExportFormat;
  filename: string;
  size_bytes: number;
  sha256_checksum: string;
  download_url: string;
}

export interface ApiReportExportResponse {
  session_id: string;
  export_id: string;
  generated_at_utc: string;
  report_title: string;
  provenance: ReportProvenanceSummary;
  artifacts: ApiExportedArtifactRecord[];
  warnings: string[];
}

// ---------------------------------------------------------------------------
// Live Warehouse Discovery & Import Types (v1.1)
// ---------------------------------------------------------------------------

export interface RankingBreakdown {
  total_score: number;
  topic_score: number;
  variable_score: number;
  geography_score: number;
  temporal_score: number;
  quality_credibility_score: number;
  explanation: string;
}

export interface WarehouseDatasetOption {
  candidate_id: string;
  provider_key: string;
  warehouse_name: string;
  source_classification:
    | 'official_api'
    | 'official_institutional_repository'
    | 'academic_journal_repository'
    | 'open_dataset_repository'
    | 'commercial_aggregator'
    | 'general_informational_website';
  qualification:
    | 'direct_api_endpoint'
    | 'direct_tabular_file'
    | 'verified_repository_endpoint'
    | 'unverified_landing_page_downgraded'
    | 'rejected_non_dataset';
  publisher: string;
  license_info: string;
  license_verification:
    | 'explicit_api_license'
    | 'domain_policy_inferred'
    | 'unverified_check_source';
  title: string;
  description: string;
  variables_preview: string[];
  detected_format: string;
  format_support:
    | 'tabular_supported'
    | 'structured_json_supported'
    | 'geospatial_unsupported'
    | 'scientific_binary_unsupported'
    | 'document_or_webpage_rejected'
    | 'unknown_format';
  source_url: string;
  coverage_start_year: number | null;
  coverage_end_year: number | null;
  verified_observation_count: number | null;
  coverage_note: string;
  ranking: RankingBreakdown | null;
  metadata: Record<string, unknown>;
}

export interface GeographyResolution {
  status: 'explicit_location' | 'global_scope' | 'ambiguous' | 'unspecified';
  iso3: string | null;
  location_name: string | null;
  latitude: number | null;
  longitude: number | null;
  resolution_method: string;
  clarification_needed: boolean;
  clarification_options: string[];
}

export interface ProviderError {
  provider_key: string;
  warehouse_name: string;
  error_category: string;
  message: string;
}

export interface ProviderExecutionDiagnostic {
  provider_key: string;
  warehouse_name: string;
  status: 'success' | 'partial_or_warning' | 'failed' | 'skipped';
  duration_seconds: number;
  candidates_returned: number;
  candidates_rejected: number;
  error: ProviderError | null;
}

export interface WarehouseDiscoverRequest {
  topic: string;
  country_iso3?: string | null;
  latitude?: number | null;
  longitude?: number | null;
}

export interface DiscoveryResponse {
  research_question: string;
  requirements: Record<string, unknown>;
  geography: GeographyResolution;
  grouped_warehouses: Record<string, WarehouseDatasetOption[]>;
  ranked_candidates: WarehouseDatasetOption[];
  qualification_diagnostics: Record<string, unknown>[];
  provider_diagnostics: ProviderExecutionDiagnostic[];
  provider_errors: ProviderError[];
}

export interface CreateWarehouseSessionRequest {
  selected_candidates: WarehouseDatasetOption[];
  custom_title?: string | null;
}

// ---------------------------------------------------------------------------
// Live Warehouse Discovery & Import Types (v1.1)
// ---------------------------------------------------------------------------

export interface RankingBreakdown {
  total_score: number;
  topic_score: number;
  variable_score: number;
  geography_score: number;
  temporal_score: number;
  quality_credibility_score: number;
  explanation: string;
}

export interface WarehouseDatasetOption {
  candidate_id: string;
  provider_key: string;
  warehouse_name: string;
  source_classification:
    | 'official_api'
    | 'official_institutional_repository'
    | 'academic_journal_repository'
    | 'open_dataset_repository'
    | 'commercial_aggregator'
    | 'general_informational_website';
  qualification:
    | 'direct_api_endpoint'
    | 'direct_tabular_file'
    | 'verified_repository_endpoint'
    | 'unverified_landing_page_downgraded'
    | 'rejected_non_dataset';
  publisher: string;
  license_info: string;
  license_verification:
    | 'explicit_api_license'
    | 'domain_policy_inferred'
    | 'unverified_check_source';
  title: string;
  description: string;
  variables_preview: string[];
  detected_format: string;
  format_support:
    | 'tabular_supported'
    | 'structured_json_supported'
    | 'geospatial_unsupported'
    | 'scientific_binary_unsupported'
    | 'document_or_webpage_rejected'
    | 'unknown_format';
  source_url: string;
  coverage_start_year: number | null;
  coverage_end_year: number | null;
  verified_observation_count: number | null;
  coverage_note: string;
  ranking: RankingBreakdown | null;
  metadata: Record<string, unknown>;
}

export interface GeographyResolution {
  status: 'explicit_location' | 'global_scope' | 'ambiguous' | 'unspecified';
  iso3: string | null;
  location_name: string | null;
  latitude: number | null;
  longitude: number | null;
  resolution_method: string;
  clarification_needed: boolean;
  clarification_options: string[];
}

export interface ProviderError {
  provider_key: string;
  warehouse_name: string;
  error_category: string;
  message: string;
}

export interface ProviderExecutionDiagnostic {
  provider_key: string;
  warehouse_name: string;
  status: 'success' | 'partial_or_warning' | 'failed' | 'skipped';
  duration_seconds: number;
  candidates_returned: number;
  candidates_rejected: number;
  error: ProviderError | null;
}

export interface WarehouseDiscoverRequest {
  topic: string;
  country_iso3?: string | null;
  latitude?: number | null;
  longitude?: number | null;
}

export interface DiscoveryResponse {
  research_question: string;
  requirements: Record<string, unknown>;
  geography: GeographyResolution;
  grouped_warehouses: Record<string, WarehouseDatasetOption[]>;
  ranked_candidates: WarehouseDatasetOption[];
  qualification_diagnostics: Record<string, unknown>[];
  provider_diagnostics: ProviderExecutionDiagnostic[];
  provider_errors: ProviderError[];
}

export interface CreateWarehouseSessionRequest {
  selected_candidates: WarehouseDatasetOption[];
  custom_title?: string | null;
}
