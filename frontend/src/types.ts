export type InvestigationMode = "fixture" | "fixture_model" | "live";
export interface Snapshot {
  id: string;
  snapshot_id: string;
  title: string;
  dataset_kind: string;
  version: string;
  entity_count: number;
  assertion_count: number;
  report_count: number;
}
export interface Health {
  status: string;
  relate_version: string;
  storage_status: string;
  model_configured: boolean;
  model?: string;
  provider?: string;
}
export interface Entity {
  id: string;
  canonical_name: string;
  entity_type: string;
  aliases?: string[];
}
export interface Report {
  id: string;
  title: string;
  publisher?: string;
  source_url?: string;
  reporting_period?: string;
  retrieved_at?: string;
  sha256?: string;
  source_rights_note?: string;
  file_available?: boolean;
  text_source_available?: boolean;
}
export interface Evidence {
  id: string;
  quote: string;
  report_id: string;
  pdf_page_index?: number;
  print_page_label?: string;
  report?: Report;
  quote_match_status?: string;
  qualifier_text?: string;
  source_url?: string;
  locator?: { source_format?: string; text_start?: number; text_end?: number };
}
export interface Assertion {
  id: string;
  subject_id: string;
  object_id: string;
  predicate: string;
  equity_pct_decimal?: string | null;
  qualifier_text?: string;
  evidence_ids?: string[];
  observed_in_report_id?: string;
  review_status?: string;
  conflict_group_id?: string;
}
export interface Graph {
  entities: Entity[];
  assertions: Assertion[];
  evidence: Evidence[];
  truncated: boolean;
}
export interface Result extends Partial<Graph> {
  mode?: InvestigationMode;
  dataset_kind?: string;
  model_execution?: "deterministic" | "remote";
  outcome?: string;
  answer?: string;
  claims?: { text: string; assertion_ids: string[]; evidence_ids: string[] }[];
  paths?: { entity_ids: string[]; assertion_ids: string[] }[];
  gaps?: string[];
  warnings?: string[];
  usage?: { model_calls: number; tool_calls: number };
  candidates?: { name: string; entities: Entity[] }[];
  completed_at?: string;
  elapsed_ms?: number;
  model?: string;
  schema_version?: string;
}
export interface Run {
  run_id: string;
  status: string;
  revision: number;
  events: {
    time?: string;
    tool?: string;
    count?: number;
    duration_ms?: number;
    attempt?: number;
    assertion_ids?: string[];
    evidence_ids?: string[];
    message?: string;
    intent?: string;
    entities?: string[];
    predicates?: string[];
    direction?: string;
    max_depth?: number;
  }[];
  result: Result | null;
  partial_result?: Result;
  error?: { code: string; message: string; retryable: boolean };
  question?: string;
  mode?: InvestigationMode;
  snapshot_id?: string;
}
