import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import type { LegacyVisibility } from '@/features/legacy/api/legacies';

interface SubjectDiscoveryControlProps {
  legacyName: string;
  visibility: LegacyVisibility;
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  disabled?: boolean;
}

/**
 * The creator's opt-in that lets other families match a private legacy's
 * subject when they create a legacy for the same person. It shares the
 * subject's name and years only (story-told-by design D5).
 */
export default function SubjectDiscoveryControl({
  legacyName,
  visibility,
  checked,
  onCheckedChange,
  disabled = false,
}: SubjectDiscoveryControlProps) {
  const name = legacyName.trim() || 'this person';
  const isPublic = visibility === 'public';

  return (
    <div className="space-y-2">
      <div className="flex items-start justify-between gap-4">
        <div className="space-y-1">
          <Label htmlFor="subjectDiscovery">Let other families find {name}</Label>
          <p id="subjectDiscoveryHelp" className="text-xs text-neutral-500">
            When someone starts a legacy for the same person, they can see {name}'s name and
            birth and death years as a possible match. They cannot see any stories, photos or
            files, and they do not join this legacy. You can turn this off at any time.
          </p>
          {isPublic && (
            <p className="text-xs text-neutral-500">
              Public legacies can already be found this way.
            </p>
          )}
        </div>
        <Switch
          id="subjectDiscovery"
          aria-describedby="subjectDiscoveryHelp"
          checked={isPublic || checked}
          onCheckedChange={onCheckedChange}
          disabled={disabled || isPublic}
        />
      </div>
    </div>
  );
}
