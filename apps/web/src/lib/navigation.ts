import {
  LayoutDashboard,
  BookOpen,
  FileText,
  Image,
  MessageCircle,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

export interface NavItem {
  label: string;
  path: string;
  icon: LucideIcon;
}

/** Where the My Mosaic link and the home redirect lead. */
export const MY_MOSAIC_HOME = '/my/overview';

export const MY_MOSAIC_ITEMS: NavItem[] = [
  { label: 'Overview', path: MY_MOSAIC_HOME, icon: LayoutDashboard },
  { label: 'Legacies', path: '/my/legacies', icon: BookOpen },
  { label: 'Stories', path: '/my/stories', icon: FileText },
  { label: 'Media', path: '/my/media', icon: Image },
  { label: 'Conversations', path: '/my/conversations', icon: MessageCircle },
];

/** The legacy page's Media section; the target for media items and the old gallery URL. */
export function legacyMediaPath(legacyId: string): string {
  return `/legacy/${legacyId}?tab=media`;
}

/** The legacy page's People & Places section, as every member opens it; the target for a waiting-details entry. */
export function legacyDetailsPath(legacyId: string, waitingDetailIds?: string[]): string {
  const params = new URLSearchParams({ tab: 'details' });
  if (waitingDetailIds?.length) params.set('waiting', waitingDetailIds.join(','));
  return `/legacy/${legacyId}?${params.toString()}`;
}

/** True for `/my` and anything under `/my/`. */
export function isMyMosaicPath(pathname: string): boolean {
  return pathname === '/my' || pathname.startsWith('/my/');
}
