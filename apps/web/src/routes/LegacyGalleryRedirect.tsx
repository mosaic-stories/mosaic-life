import { Navigate, useParams } from 'react-router-dom';
import { legacyMediaPath } from '@/lib/navigation';

/** The old gallery URL now opens the legacy page's Media section. */
export default function LegacyGalleryRedirect() {
  const { legacyId = '' } = useParams<{ legacyId: string }>();
  return <Navigate to={legacyMediaPath(legacyId)} replace />;
}
