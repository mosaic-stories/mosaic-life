// Which of a story's attachments are its source pages, in reading order.
import type { WorldAttachmentWithMedia } from '@/sdk/world';

export function sourcePages(
  attachments: readonly WorldAttachmentWithMedia[] | undefined,
): WorldAttachmentWithMedia[] {
  return (attachments ?? [])
    .filter((entry) => entry.role === 'source')
    .sort((a, b) => a.position - b.position);
}
