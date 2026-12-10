/**
 * Turn a FastAPI/axios error into a string safe for a React text node.
 * Validation 422 bodies are arrays of { type, loc, msg, input, ctx }.
 * Render the messages as text, once each, without the loc prefix or the
 * pydantic "Value error," prefix. Refusals that carry detail.message show
 * that sentence.
 */
const readableMessage = (msg: unknown): string | null => {
  if (typeof msg !== 'string') return null;
  const stripped = msg.replace(/^Value error,\s*/i, '').trim();
  return stripped === '' ? null : stripped;
};

type ApiErrorShape = {
  message?: string;
  response?: {
    status?: number;
    data?: {
      detail?: unknown;
      message?: string;
    };
  };
};

const objectDetailText = (detail: object): string | null => {
  const record = detail as { message?: unknown; errors?: unknown };
  if (typeof record.message !== 'string') return null;
  const extra =
    Array.isArray(record.errors) && record.errors.length
      ? ` ${record.errors.slice(0, 3).join('; ')}`
      : '';
  return `${record.message}${extra}`;
};

export const apiErrorText = (err: unknown, fallback: string): string => {
  const error = err as ApiErrorShape;
  const detail = error?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const seen = new Set<string>();
    const parts: string[] = [];
    detail.forEach((item: unknown) => {
      const text =
        typeof item === 'string'
          ? item
          : readableMessage(
              item !== null && typeof item === 'object' && 'msg' in item
                ? (item as { msg?: unknown }).msg
                : undefined
            );
      if (text === null || seen.has(text)) return;
      seen.add(text);
      parts.push(text);
    });
    return parts.join('; ') || fallback;
  }
  if (detail && typeof detail === 'object') {
    const text = objectDetailText(detail);
    if (text !== null) return text;
    try {
      return JSON.stringify(detail);
    } catch {
      return fallback;
    }
  }
  if (typeof error?.message === 'string' && error.message) return error.message;
  return fallback;
};
