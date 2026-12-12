import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { stored } from './storage';
import { recordingKey, type Saved } from './useRecorder';

export function RecoveryOffer({ legacyId, userId }: { legacyId: string; userId: string }) {
  const [available, setAvailable] = useState(false);
  useEffect(() => {
    let active = true;
    void stored<Saved>(recordingKey(userId, legacyId))
      .then((item) => {
        if (active) setAvailable(Boolean(item?.count));
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [legacyId, userId]);
  return available ? (
    <Link
      className="block bg-amber-50 p-4 text-center underline"
      to={`/legacy/${legacyId}/capture/recording`}
    >
      Listen to the recording saved on this device
    </Link>
  ) : null;
}
