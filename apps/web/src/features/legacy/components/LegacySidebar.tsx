import { useNavigate } from 'react-router-dom';
import { PenLine, Plus, Calendar } from 'lucide-react';
import UserLink from '@/components/UserLink';
import { QuestionCard } from '@/features/questions';
import type { Legacy, LegacyMember } from '@/features/legacy/api/legacies';
import SidebarSection from './SidebarSection';

interface LegacySidebarProps {
  legacy: Legacy;
  legacyId: string;
  canManageLegacy?: boolean;
  canInviteMembers?: boolean;
  /** Advocate and above: the question card is shown, and only then is it asked for. */
  canAnswerQuestions?: boolean;
  onMembersClick: () => void;
}

export default function LegacySidebar({
  legacy,
  legacyId,
  canManageLegacy = true,
  canInviteMembers = true,
  canAnswerQuestions = false,
  onMembersClick,
}: LegacySidebarProps) {
  const navigate = useNavigate();
  const members = legacy.members ?? [];

  return (
    <aside className="space-y-5">
      {/* About / Timeline / Members card */}
      <div className="bg-white rounded-2xl border border-stone-200 p-5">
        {/* About */}
        <SidebarSection title="About">
          {legacy.biography ? (
            <p className="text-sm text-neutral-600 leading-relaxed mb-3">
              {legacy.biography}
            </p>
          ) : (
            <p className="text-sm text-neutral-400 italic mb-3">
              Add a biography to tell their story
            </p>
          )}
          {canManageLegacy && (
            <button
              onClick={() => navigate(`/legacy/${legacyId}/edit`)}
              className="text-sm font-medium text-theme-primary hover:text-theme-primary-dark transition-colors flex items-center gap-1"
            >
              Edit biography <PenLine size={12} />
            </button>
          )}
        </SidebarSection>

        {/* Life Timeline (stub) */}
        <SidebarSection title="Life Timeline" defaultOpen={false}>
          <div className="flex items-center gap-3 py-2">
            <div className="flex flex-col items-center">
              <div className="size-2 rounded-full bg-neutral-300" />
              <div className="w-px h-6 bg-stone-200" />
              <div className="size-2 rounded-full bg-neutral-300" />
            </div>
            <div>
              <p className="text-sm text-neutral-400 italic">
                Add life events to build a timeline
              </p>
              {canManageLegacy && (
                <button
                  onClick={() => navigate(`/legacy/${legacyId}/edit`)}
                  className="text-xs font-medium text-theme-primary hover:text-theme-primary-dark transition-colors mt-1 flex items-center gap-1"
                >
                  <Calendar size={11} /> Add events
                </button>
              )}
            </div>
          </div>
        </SidebarSection>

        {/* Members */}
        <SidebarSection title="Members">
          <div className="flex flex-col gap-2.5">
            {members.map((member) => (
              <MemberRow key={member.user_id} member={member} />
            ))}
            {canInviteMembers && (
              <button
                onClick={onMembersClick}
                className="flex items-center gap-1.5 py-2 text-sm font-medium text-theme-primary hover:text-theme-primary-dark transition-colors"
              >
                <Plus size={14} /> Invite someone
              </button>
            )}
          </div>
        </SidebarSection>
      </div>

      {canAnswerQuestions && (
        <QuestionCard legacyId={legacyId} legacyName={legacy.name} />
      )}
    </aside>
  );
}

function MemberRow({ member }: { member: LegacyMember }) {
  const roleLabel = member.role === 'creator' ? 'Creator' : 'Member';

  return (
    <div className="flex items-center gap-2.5">
      <UserLink
        username={member.username}
        displayName={member.name || member.email}
        avatarUrl={member.avatar_url}
        showAvatar
        avatarClassName="size-8"
        className="min-w-0 flex-1 text-sm font-medium text-neutral-800"
        nameClassName="truncate"
      />
      <div className="ml-auto shrink-0">
        <div className="text-[11px] text-neutral-400">{roleLabel}</div>
      </div>
    </div>
  );
}
