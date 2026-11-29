// App-state helpers: carry the version from a read into the next write.
//
//   const entry = await state.read(ref);                 // version 3
//   const next = await state.write(entry, newValue);     // If-Match: "3" -> version 4
//   await state.write(entry, other);                     // throws WorldConflictError (stale)
//   await state.create(ref, firstValue);                 // If-None-Match: * (create only)
import { unwrap, type WorldClient } from './client';

export type AppStateScope = 'shared' | 'me';

export interface AppStateRef {
  legacyId: string;
  appId: string;
  scope: AppStateScope;
  key: string;
}

/** A document as last seen. Pass it back to `write` to send its version. */
export interface AppStateEntry<V = unknown> {
  ref: AppStateRef;
  value: V;
  version: number;
  updatedAt: string;
}

export interface AppStateListItem {
  scope: AppStateScope;
  key: string;
  version: number;
  updatedAt: string;
}

const ifMatch = (version: number) => `"${version}"`;

export function createAppState(client: WorldClient) {
  const params = (r: AppStateRef) => ({
    app_id: r.appId,
    key: r.key,
    legacy_id: r.legacyId,
  });

  return {
    /** Documents the caller may read, without values. */
    async list(legacyId: string, appId: string): Promise<AppStateListItem[]> {
      const res = unwrap(
        await client.GET('/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state/', {
          params: { path: { legacy_id: legacyId, app_id: appId } },
        }),
      );
      return (res.data?.items ?? []).map((i) => ({
        scope: i.scope,
        key: i.key,
        version: i.version,
        updatedAt: i.updated_at,
      }));
    },

    /** Reads one document. A missing document throws `WorldApiError` (404). */
    async read<V = unknown>(ref: AppStateRef): Promise<AppStateEntry<V>> {
      const path = { path: params(ref) };
      const raw =
        ref.scope === 'shared'
          ? await client.GET(
              '/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state/shared/{key}',
              { params: path },
            )
          : await client.GET('/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state/me/{key}', {
              params: path,
            });
      const doc = unwrap(raw).data;
      return {
        ref,
        value: doc?.value as V,
        version: doc?.version ?? 0,
        updatedAt: doc?.updated_at ?? '',
      };
    },

    /**
     * Replaces a document you read earlier. Sends its version as `If-Match`;
     * if someone else wrote since, throws `WorldConflictError` (412). Returns
     * the entry at its new version, ready for the next write.
     */
    write<V>(entry: AppStateEntry<unknown>, value: V): Promise<AppStateEntry<V>> {
      return put(client, entry.ref, value, {
        'if-match': ifMatch(entry.version),
      });
    },

    /** Creates a document only if the key is free (`If-None-Match: *`); 412 if it exists. */
    create<V>(ref: AppStateRef, value: V): Promise<AppStateEntry<V>> {
      return put(client, ref, value, { 'if-none-match': '*' });
    },

    /** Replaces or creates with no precondition (last write wins). */
    overwrite<V>(ref: AppStateRef, value: V): Promise<AppStateEntry<V>> {
      return put(client, ref, value, {});
    },

    /** Removes a document. Deletes are unconditional in the contract. */
    async remove(ref: AppStateRef): Promise<void> {
      const p = { params: { path: params(ref) } };
      unwrap(
        ref.scope === 'shared'
          ? await client.DELETE(
              '/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state/shared/{key}',
              p,
            )
          : await client.DELETE(
              '/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state/me/{key}',
              p,
            ),
      );
    },
  };
}

export type AppState = ReturnType<typeof createAppState>;

async function put<V>(
  client: WorldClient,
  ref: AppStateRef,
  value: V,
  header: { 'if-match'?: string; 'if-none-match'?: string },
): Promise<AppStateEntry<V>> {
  const p = {
    params: {
      path: { app_id: ref.appId, key: ref.key, legacy_id: ref.legacyId },
      header,
    },
    body: { value },
  };
  const raw =
    ref.scope === 'shared'
      ? await client.PUT('/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state/shared/{key}', p)
      : await client.PUT('/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state/me/{key}', p);
  const meta = unwrap(raw).data;
  return {
    ref,
    value,
    version: meta?.version ?? 0,
    updatedAt: meta?.updated_at ?? '',
  };
}
