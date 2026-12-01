export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public retryable: boolean,
  ) {
    super(message);
  }
}
async function responseFor(
  path: string,
  init: RequestInit = {},
): Promise<Response> {
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: {
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...init.headers,
    },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new ApiError(
      response.status,
      body.error?.code ?? "HTTP_ERROR",
      body.error?.message ?? `请求失败（HTTP ${response.status}）`,
      body.error?.retryable ?? false,
    );
  }
  return response;
}
export async function request<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  return (await responseFor(path, init)).json() as Promise<T>;
}
export async function requestExport(
  runId: string,
  format: "md" | "json",
): Promise<Blob> {
  return (
    await responseFor(
      `/investigations/${encodeURIComponent(runId)}/export?format=${format}`,
    )
  ).blob();
}
