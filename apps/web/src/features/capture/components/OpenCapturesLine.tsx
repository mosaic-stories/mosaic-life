// One quiet line above a legacy's stories when the member has pages still being
// read (or waiting). Shows nothing when there are none. The list is the
// caller's own, so no one else ever sees it.
import { Link } from 'react-router-dom';
import type { WorldCapture } from '@/sdk/world';
import { useOpenCaptures } from '../hooks/useCaptures';

export interface OpenCapturesLineProps {
  legacyId: string;
  /** Pass false to make no request (a viewer who cannot capture). */
  enabled?: boolean;
}

const READING = new Set<WorldCapture['status']>(['pending', 'working']);

export function describeOpenCaptures(captures: WorldCapture[]): string {
  if (captures.length === 1) {
    const [only] = captures as [WorldCapture];
    if (only.kind === 'recording') {
      if (READING.has(only.status)) return 'Your recording is being prepared';
      return only.status === 'failed' ? "We couldn't prepare your recording" : 'A recording is waiting';
    }
    if (READING.has(only.status)) return 'A page is being read';
    if (only.status === 'failed') return "A page couldn't be read";
    return 'A page is waiting';
  }
  if (captures.some(c => c.kind === 'recording')) return captures.length + ' drafts are in progress';
  return captures.every((c) => READING.has(c.status))
    ? `${captures.length} pages are being read`
    : `${captures.length} pages are waiting`;
}

export default function OpenCapturesLine({ legacyId, enabled = true }: OpenCapturesLineProps) {
  const { data } = useOpenCaptures(legacyId, { enabled });
  // Ready captures have a draft already; the list should not hold them.
  const open = (data?.captures ?? []).filter((c) => c.status !== 'ready');
  if (!enabled || open.length === 0) return null;
  const newest = open[0] as WorldCapture;

  return (
    <p role="status" className="mb-4 text-sm text-neutral-600" data-testid="open-captures-line">
      {describeOpenCaptures(open)}.{' '}
      <Link
        to={`/legacy/${legacyId}/capture/${newest.id}`}
        className="font-medium text-theme-primary underline-offset-2 hover:underline"
      >
        {"See how it's going"}
      </Link>
    </p>
  );
}
