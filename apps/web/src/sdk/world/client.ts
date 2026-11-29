// World API client: a typed fetch client over the generated `paths`, plus the
// pieces every caller needs (ETag, 304 as "not modified", typed errors).
//
// This directory imports nothing from the rest of the app and is the only code
// that names a World API path. A new operation in the contract needs no edit
// here: regenerate `schema.d.ts` and call it through `client.GET/PUT/...`.
import createClient, { type Client, type Middleware } from 'openapi-fetch';
import type { paths } from './schema';

export type WorldClient = Client<paths>;

export interface WorldClientOptions {
  /** Origin to call. Defaults to the page origin, i.e. same-origin relative URLs. */
  baseUrl?: string;
  /** Override `fetch` (tests, SSR). Defaults to the global `fetch`. */
  fetch?: typeof globalThis.fetch;
  /** Called on every 401 so the app can drop its session. */
  onUnauthorized?: () => void;
}

/** A non-2xx, non-304 response. `body` is the parsed JSON error, or text. */
export class WorldApiError<E = unknown> extends Error {
  constructor(
    public readonly status: number,
    public readonly body: E | undefined,
    public readonly statusText: string = '',
  ) {
    super(`World API error: ${status} ${statusText}`.trim());
    this.name = 'WorldApiError';
  }
}

/** 412: an `If-Match` version was stale, or `If-None-Match: *` found a document. */
export class WorldConflictError<E = unknown> extends WorldApiError<E> {
  constructor(body: E | undefined, statusText?: string) {
    super(412, body, statusText);
    this.name = 'WorldConflictError';
  }
}

/** The outcome of a call that did not fail. */
export type WorldResponse<D> =
  | { notModified: false; status: number; data: D; etag: string | null }
  /** 304 answer to `If-None-Match`; keep what you already hold. */
  | { notModified: true; status: 304; data?: undefined; etag: string | null };

type RawResult<D, E> =
  { data: D; error?: never; response: Response } | { data?: never; error: E; response: Response };

/**
 * Turns an openapi-fetch result into a `WorldResponse`, exposing the ETag,
 * treating 304 as `notModified`, and throwing `WorldConflictError` (412) or
 * `WorldApiError` (anything else) for failures.
 */
export function unwrap<D, E>(result: RawResult<D, E>): WorldResponse<D> {
  const { response } = result;
  const etag = response.headers.get('ETag');
  if (response.status === 304) {
    return { notModified: true, status: 304, etag };
  }
  if (response.ok) {
    return {
      notModified: false,
      status: response.status,
      data: result.data as D,
      etag,
    };
  }
  const body = result.error === '' ? undefined : result.error;
  if (response.status === 412) {
    throw new WorldConflictError(body, response.statusText);
  }
  throw new WorldApiError(response.status, body, response.statusText);
}

export function createWorldClient(options: WorldClientOptions = {}): WorldClient {
  const origin = typeof globalThis.location === 'object' ? globalThis.location.origin : '';
  const client = createClient<paths>({
    baseUrl: options.baseUrl ?? origin,
    // The session cookie is the credential; there is no CSRF header today
    // (lib/api/client.ts sends none), so none is sent here.
    credentials: 'include',
    headers: { Accept: 'application/json' },
    ...(options.fetch ? { fetch: options.fetch } : {}),
  });
  if (options.onUnauthorized) {
    const onUnauthorized = options.onUnauthorized;
    const middleware: Middleware = {
      onResponse({ response }) {
        if (response.status === 401) onUnauthorized();
      },
    };
    client.use(middleware);
  }
  return client;
}
