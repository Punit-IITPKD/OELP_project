import { useMutation, useQuery } from "@tanstack/react-query";
import { customFetch } from "./custom-fetch";

export type Phase10ResultSummary = {
  result_id: string;
  dataset_version: string;
  cutoff: string;
  contract_version: "1.4.0";
  model_id: string | null;
  status: "AVAILABLE" | "LIMITED" | "UNAVAILABLE" | "FAILED";
  sections: Array<Record<string, unknown>>;
  availability: Array<Record<string, unknown>>;
  section_artifact_counts: Record<string, number>;
};

export type Phase10ResultListItem = Phase10ResultSummary & {
  id: string;
  created_at: string;
};

export type Phase10CustomerResultsRequest = {
  output:
    | "purchase_clock"
    | "purchase_probability"
    | "stochastic_retention"
    | "purchase_window"
    | "median_purchase_date"
    | "conditional_spending"
    | "unconditional_revenue"
    | "next_order";
  horizon_days: number;
  currency?: string | null;
  customer_ids: string[];
  limit?: number;
  continuation?: {
    result_id: string;
    filter_digest: string;
    chunk: number;
    offset: number;
    signature: string;
  } | null;
};

export type Phase10CustomerResultPage = {
  result_id: string;
  rows: Array<{
    customer_id: string;
    output: Phase10CustomerResultsRequest["output"];
    horizon_days: number;
    currency: string | null;
    estimand: string;
    value: string | number | Record<string, unknown> | null;
    limitations: string[];
  }>;
  filtered_requested: number | null;
  total_population: number | null;
  page_delivered: number;
  overall_availability: Record<string, unknown>;
  continuation: Phase10CustomerResultsRequest["continuation"];
};

export const getListPhase10ResultsQueryKey = () => ["phase10", "results"] as const;
export const getGetPhase10ResultQueryKey = (resultId: string) => ["phase10", "result", resultId] as const;
export const getGetPhase10SectionQueryKey = (resultId: string, section: string) =>
  ["phase10", "result", resultId, "section", section] as const;

export function useListPhase10Results(options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: getListPhase10ResultsQueryKey(),
    queryFn: () => customFetch<{ results: Phase10ResultListItem[] }>("/api/platform/phase10/results"),
    enabled: options.enabled ?? true,
  });
}

export function useGetPhase10Result(resultId: string, options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: getGetPhase10ResultQueryKey(resultId),
    queryFn: () => customFetch<Phase10ResultSummary>(`/api/platform/phase10/results/${encodeURIComponent(resultId)}`),
    enabled: (options.enabled ?? true) && Boolean(resultId),
  });
}

export function useGetPhase10Section(resultId: string, section: string, options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: getGetPhase10SectionQueryKey(resultId, section),
    queryFn: () => customFetch<Record<string, unknown>>(
      `/api/platform/phase10/results/${encodeURIComponent(resultId)}/sections/${encodeURIComponent(section)}`,
    ),
    enabled: (options.enabled ?? true) && Boolean(resultId) && Boolean(section),
  });
}

export function useGetPhase10CustomerResults(resultId: string) {
  return useMutation({
    mutationFn: (payload: Phase10CustomerResultsRequest) => customFetch<Phase10CustomerResultPage>(
      `/api/platform/phase10/results/${encodeURIComponent(resultId)}/customers`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  });
}
