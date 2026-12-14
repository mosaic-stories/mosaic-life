// Media and story attachments: start an upload, put the file, confirm it, then
// attach it to a story (or take it off again). Experimental, like the rest of
// the World API.
//
// The write order is `createMediaUpload` -> `putUpload` -> `confirmMediaUpload`
// -> `attachMedia`. A photo that belongs to a story only is created with
// `gallery: false` (the default), so it never lands in a legacy's gallery.
import { unwrap, WorldApiError, type WorldClient } from './client';
import type { components } from './schema';

/** A media item as the World API shows it; `content_path` is a stable address. */
export type WorldMedia = components['schemas']['WorldMedia'];
/** An upload the client may now PUT to, then confirm. */
export type WorldMediaUpload = components['schemas']['WorldMediaUpload'];
/** Body of `createMediaUpload`. */
export type WorldMediaUploadRequest = components['schemas']['WorldMediaUploadRequest'];
/** One attachment of a story, without its media. */
export type WorldAttachment = components['schemas']['WorldAttachment'];
/** One attachment of a story with its media item. */
export type WorldAttachmentWithMedia = components['schemas']['WorldAttachmentWithMedia'];
/** The media attached to one story, in position order. */
export type WorldAttachmentList = components['schemas']['WorldAttachmentList'];
/** Body of `attachMedia`. */
export type AttachmentWrite = components['schemas']['AttachmentWrite'];
export type AttachmentRole = AttachmentWrite['role'];

export interface CreateMediaUploadBody {
  filename: string;
  contentType: string;
  sizeBytes: number;
  /** Add the item to this legacy's gallery when confirmed. Default false. */
  gallery?: boolean;
  consent?: components['schemas']['Consent'];
}

/**
 * Start an upload for a legacy. Returns the media id and a presigned address to
 * `putUpload` to. Throws `WorldApiError`: 400 for a type or size that is not
 * allowed, 403 below `advocate` or for a non-member.
 */
export async function createMediaUpload(
  client: WorldClient,
  legacyId: string,
  body: CreateMediaUploadBody,
  signal?: AbortSignal,
): Promise<WorldMediaUpload> {
  const result = await startMediaUpload(client, legacyId, body, signal);
  if (!('upload_url' in result)) throw new Error('This file requires multipart upload');
  return result;
}

export async function startMediaUpload(
  client: WorldClient,
  legacyId: string,
  body: CreateMediaUploadBody,
  signal?: AbortSignal,
): Promise<WorldMediaUpload | components['schemas']['MultipartUpload']> {
  const res = unwrap(
    await client.POST('/api/world/v1/legacies/{legacy_id}/media/uploads', {
      params: { path: { legacy_id: legacyId } },
      body: {
        filename: body.filename,
        content_type: body.contentType,
        size_bytes: body.sizeBytes,
        gallery: body.gallery ?? false,
        ...(body.consent ? { consent: body.consent } : {}),
      },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * PUT the file to the presigned address from `createMediaUpload`, carrying
 * exactly the headers it returned. This is a plain `fetch` to storage, not a
 * World call: no credentials are sent, and the address is used as given.
 * Throws `WorldApiError` with the storage status when the PUT is refused.
 */
export async function putUpload(
  upload: Pick<WorldMediaUpload, 'upload_url' | 'upload_headers'>,
  file: Blob,
  signal?: AbortSignal,
): Promise<void> {
  const res = await globalThis.fetch(upload.upload_url, {
    method: 'PUT',
    body: file,
    headers: upload.upload_headers,
    credentials: 'omit',
    ...(signal ? { signal } : {}),
  });
  if (!res.ok) throw new WorldApiError(res.status, undefined, res.statusText);
}

export interface PutProgressOptions {
  /** Cancels the transfer. The returned promise then rejects with the signal's reason. */
  signal?: AbortSignal;
  /** Called as bytes go out, with a fraction from 0 to 1. */
  progress?: (fraction: number) => void;
}

/**
 * Like `putUpload`, but reports progress, which `fetch` cannot, so it uses
 * `XMLHttpRequest`. It sends exactly the headers `createMediaUpload` returned,
 * with no credentials, and asks for nothing in the response (no ETag: the
 * single-PUT photo path does not need one). Throws `WorldApiError` with the
 * storage status when the PUT is refused, and a plain `Error` when the
 * connection drops or times out.
 */
export function putUploadWithProgress(
  upload: Pick<WorldMediaUpload, 'upload_url' | 'upload_headers'>,
  file: Blob,
  options: PutProgressOptions = {},
): Promise<void> {
  const { signal, progress } = options;
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason);
      return;
    }
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    xhr.open('PUT', upload.upload_url);
    xhr.withCredentials = false;
    for (const [name, value] of Object.entries(upload.upload_headers)) {
      xhr.setRequestHeader(name, value);
    }
    xhr.upload.onprogress = (event) => {
      if (progress && event.lengthComputable && event.total > 0) {
        progress(Math.min(1, event.loaded / event.total));
      }
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        progress?.(1);
        resolve();
      } else {
        reject(new WorldApiError(xhr.status, undefined, xhr.statusText));
      }
    };
    xhr.onerror = () => reject(new Error('Upload interrupted'));
    xhr.ontimeout = () => reject(new Error('Upload timed out'));
    xhr.onabort = () => reject(signal?.reason ?? new DOMException('Upload cancelled', 'AbortError'));
    xhr.onloadend = () => signal?.removeEventListener('abort', abort);
    signal?.addEventListener('abort', abort, { once: true });
    xhr.send(file);
  });
}

/**
 * Confirm a stored upload. The server checks the stored size against the one
 * declared. Throws `WorldApiError`: 400 when the file is missing, oversize or
 * the wrong size (the item is removed), 404 for an upload that is not the
 * caller's or was started for another legacy.
 */
export async function confirmMediaUpload(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  signal?: AbortSignal,
): Promise<WorldMedia> {
  const res = unwrap(
    await client.POST('/api/world/v1/legacies/{legacy_id}/media/{media_id}/confirm', {
      params: { path: { legacy_id: legacyId, media_id: mediaId } },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * The media attached to a story, in position order, each with its role. Throws
 * `WorldApiError`: 403 for a non-member, 404 when the story is not in this
 * legacy or the caller may not read it.
 */
export async function listStoryAttachments(
  client: WorldClient,
  legacyId: string,
  storyId: string,
  signal?: AbortSignal,
): Promise<WorldAttachmentList> {
  const res = unwrap(
    await client.GET('/api/world/v1/legacies/{legacy_id}/stories/{story_id}/attachments', {
      params: { path: { legacy_id: legacyId, story_id: storyId } },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Attach a confirmed media item to a story. Attaching again updates the
 * attachment. Throws `WorldApiError`: 403 below `advocate`, 404 when the story
 * is not in this legacy, 422 when the attachment or the media is not acceptable.
 */
export async function attachMedia(
  client: WorldClient,
  legacyId: string,
  storyId: string,
  mediaId: string,
  body: AttachmentWrite,
  signal?: AbortSignal,
): Promise<WorldAttachment> {
  const res = unwrap(
    await client.PUT('/api/world/v1/legacies/{legacy_id}/stories/{story_id}/attachments/{media_id}', {
      params: { path: { legacy_id: legacyId, story_id: storyId, media_id: mediaId } },
      body,
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Take a media item off a story; the media itself stays. Throws
 * `WorldApiError`: 403 below `advocate`, 404 when the story is not in this
 * legacy or no such attachment exists.
 */
export async function detachMedia(
  client: WorldClient,
  legacyId: string,
  storyId: string,
  mediaId: string,
  signal?: AbortSignal,
): Promise<void> {
  unwrap(
    await client.DELETE('/api/world/v1/legacies/{legacy_id}/stories/{story_id}/attachments/{media_id}', {
      params: { path: { legacy_id: legacyId, story_id: storyId, media_id: mediaId } },
      ...(signal ? { signal } : {}),
    }),
  );
}

export async function getRecordingConsent(
  client: WorldClient,
  legacyId: string,
  signal?: AbortSignal,
) {
  const res = unwrap(await client.GET('/api/world/v1/legacies/{legacy_id}/recording-consent', {
    params: { path: { legacy_id: legacyId } },
    ...(signal ? { signal } : {}),
  }));
  if (!res.data) throw new Error('World API answered without a body');
  return res.data;
}

export async function getUploadProgress(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  signal?: AbortSignal,
) {
  const res = unwrap(await client.GET('/api/world/v1/legacies/{legacy_id}/media/{media_id}/upload', {
    params: { path: { legacy_id: legacyId, media_id: mediaId } },
    ...(signal ? { signal } : {}),
  }));
  if (!res.data) throw new Error('World API answered without a body');
  return res.data;
}

export async function signUploadParts(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  body: components['schemas']['SignParts'],
  signal?: AbortSignal,
) {
  const res = unwrap(await client.POST('/api/world/v1/legacies/{legacy_id}/media/{media_id}/upload/parts', {
    params: { path: { legacy_id: legacyId, media_id: mediaId } },
    body,
    ...(signal ? { signal } : {}),
  }));
  if (!res.data) throw new Error('World API answered without a body');
  return res.data;
}

export async function completeUpload(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  body: components['schemas']['CompleteParts'],
  signal?: AbortSignal,
) {
  const res = unwrap(await client.POST('/api/world/v1/legacies/{legacy_id}/media/{media_id}/upload/complete', {
    params: { path: { legacy_id: legacyId, media_id: mediaId } },
    body,
    ...(signal ? { signal } : {}),
  }));
  if (!res.data) throw new Error('World API answered without a body');
  return res.data;
}

export async function abortUpload(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  signal?: AbortSignal,
) {
  unwrap(await client.DELETE('/api/world/v1/legacies/{legacy_id}/media/{media_id}/upload', {
    params: { path: { legacy_id: legacyId, media_id: mediaId } },
    ...(signal ? { signal } : {}),
  }));
}
