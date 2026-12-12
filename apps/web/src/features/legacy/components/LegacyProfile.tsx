import { useState, useMemo, useCallback, useEffect } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Loader2, Lock } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { useLegacyWithFallback, useDeleteLegacy } from '@/features/legacy/hooks/useLegacies';
import { useStoriesWithFallback } from '@/features/story/hooks/useStories';
import { formatLegacyDates } from '@/features/legacy/api/legacies';
import { rewriteBackendUrlForDev } from '@/lib/url';
import MemberDrawer from '@/features/members/components/MemberDrawer';
import { useMemberProfile } from '@/features/members/hooks/useMemberProfile';
import { SEOHead, getLegacySchema } from '@/components/seo';
import type { LegacySchemaInput } from '@/components/seo';
import { useAuth } from '@/contexts/AuthContext';
import { RecoveryOffer } from '@/features/recording/RecoveryOffer';
import ProfileHeader from './ProfileHeader';
import InvitePromptCard from './InvitePromptCard';
import SectionNav from './SectionNav';
import type { SectionId } from './SectionNav';
import StoriesSection from './StoriesSection';
import OpenCapturesLine from '@/features/capture/components/OpenCapturesLine';
import MediaSection from './MediaSection';
import AISection from './AISection';
import KnowledgeSection from '@/features/knowledge/components/KnowledgeSection';
import DeleteLegacyDialog from './DeleteLegacyDialog';
import LegacyLinkPanel from '@/features/legacy-link/components/LegacyLinkPanel';
import LegacySidebar from './LegacySidebar';
import LegacyAccessRequestDialog from '@/features/legacy-access/components/LegacyAccessRequestDialog';

type PromptSeedMode = 'question' | undefined;

interface LegacyProfileProps {
  legacyId: string;
}

function resolveActiveSection(
  requestedSection: SectionId | null,
  canAccessAI: boolean,
  canViewDetails: boolean,
): SectionId {
  if (!requestedSection) return 'stories';
  if (requestedSection === 'ai' && !canAccessAI) return 'stories';
  if (requestedSection === 'details' && !canViewDetails) return 'stories';
  return requestedSection;
}

export default function LegacyProfile({ legacyId }: LegacyProfileProps) {
  const { user: authUser } = useAuth();
  const user = useMemo(() => {
    return authUser ? { name: authUser.name || authUser.email, email: authUser.email, avatarUrl: authUser.avatar_url } : null;
  }, [authUser]);
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const tabParam = searchParams.get('tab') as SectionId | null;
  const conversationParam = searchParams.get('conversation') || undefined;
  const seedParam = searchParams.get('seed');
  const promptSeedMode: PromptSeedMode =
    seedParam === 'question' ? seedParam : undefined;
  const [activeSection, setActiveSection] = useState<SectionId>(() => resolveActiveSection(tabParam, false, false));
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [showMemberDrawer, setShowMemberDrawer] = useState(false);
  const [showAccessRequestDialog, setShowAccessRequestDialog] = useState(false);

  // Use fallback hooks that try private endpoint first, then fall back to public
  const legacyQuery = useLegacyWithFallback(legacyId, !!user);
  const storiesQuery = useStoriesWithFallback(legacyId, !!user);
  const deleteLegacy = useDeleteLegacy();

  const legacy = legacyQuery.data;
  const legacyLoading = legacyQuery.isLoading;
  const legacyError = legacyQuery.error;
  const stories = storiesQuery.data;
  const storiesLoading = storiesQuery.isLoading;
  const storiesError = storiesQuery.error;

  // Find current user's membership and role
  const currentUserMember = useMemo(() => {
    if (!user || !legacy?.members) return null;
    return legacy.members.find(m => m.email === user.email);
  }, [user, legacy?.members]);

  const currentUserRole = currentUserMember?.role || 'admirer';
  const isMember = !!currentUserMember;
  const canAccessAI = isMember;
  const canViewDetails = isMember;
  const canManageLegacy = currentUserRole === 'creator';
  const canInviteMembers = isMember && currentUserRole !== 'admirer';
  // Questions are for those who can write stories: advocate and above.
  const canAnswerQuestions = isMember && currentUserRole !== 'admirer';
  // Capture, like questions, is for those who can write stories.
  const canCapture = canAnswerQuestions;
  const canRequestAccess = !!authUser && !isMember && legacy?.visibility === 'public';
  const _memberProfileQuery = useMemberProfile(legacyId, { enabled: isMember });

  useEffect(() => {
    setActiveSection(resolveActiveSection(tabParam, canAccessAI, canViewDetails));
  }, [tabParam, canAccessAI, canViewDetails]);

  const handleAddStory = useCallback(() => {
    navigate(`/legacy/${legacyId}/story/new`);
  }, [legacyId, navigate]);

  const handleDeleteLegacy = async () => {
    try {
      await deleteLegacy.mutateAsync(legacyId);
      navigate('/my/legacies');
    } catch (error) {
      console.error('Failed to delete legacy:', error);
    }
  };

  // Generate SEO data
  const profileImageUrl = legacy?.profile_image_url
    ? rewriteBackendUrlForDev(legacy.profile_image_url)
    : undefined;

  const seoSchema: LegacySchemaInput | null = legacy ? {
    id: legacy.id,
    name: legacy.name,
    biography: legacy.biography,
    profileImageUrl: profileImageUrl,
    birthDate: legacy.birth_date,
    deathDate: legacy.death_date,
    createdAt: legacy.created_at,
    updatedAt: legacy.updated_at,
  } : null;

  if (legacyLoading) {
    return (
      <div className="min-h-screen bg-theme-background flex items-center justify-center">
        <Loader2 className="size-8 animate-spin text-theme-primary" />
      </div>
    );
  }

  if (legacyError || !legacy) {
    const is404 = legacyError && 'status' in legacyError && (legacyError as unknown as { status: number }).status === 404;

    return (
      <div className="min-h-screen bg-theme-background flex items-center justify-center p-6">
        <Card className="p-8 max-w-md text-center space-y-4">
          <div className="size-16 rounded-full bg-neutral-100 flex items-center justify-center mx-auto">
            <Lock className="size-8 text-neutral-400" />
          </div>
          <div className="space-y-2">
            <h2 className="text-neutral-900">Legacy Not Found</h2>
            {is404 ? (
              <p className="text-sm text-neutral-600">
                This legacy doesn't exist or is private. If this is a private legacy, you may need to be invited by a member.
              </p>
            ) : (
              <p className="text-sm text-neutral-600">
                An error occurred while loading this legacy. Please try again.
              </p>
            )}
          </div>
          <div className="flex gap-3 justify-center pt-2">
            <Button variant="outline" onClick={() => navigate('/')}>
              Go Home
            </Button>
            <Button onClick={() => navigate('/my/legacies')}>
              All Legacies
            </Button>
          </div>
        </Card>
      </div>
    );
  }

  const dates = formatLegacyDates(legacy);
  const memberCount = legacy.members?.length || 0;
  const storyCount = stories?.length || 0;
  const creatorUsername = legacy.members?.find(
    (member) => member.user_id === legacy.created_by || member.role === 'creator'
  )?.username ?? null;
  const creatorIsCurrentUser = !!authUser && authUser.id === legacy.created_by;

  return (
    <div className="min-h-screen bg-theme-background transition-colors duration-300">
      {legacy && seoSchema && (
        <SEOHead
          title={legacy.name}
          description={legacy.biography ?? undefined}
          path={`/legacy/${legacyId}`}
          ogImage={profileImageUrl}
          ogType="profile"
          structuredData={getLegacySchema(seoSchema)}
        />
      )}

      <ProfileHeader
        legacy={legacy}
        dates={dates}
        legacyId={legacyId}
        isAuthenticated={!!authUser}
        canAddStory={isMember}
        canCapture={canCapture}
        canRequestAccess={canRequestAccess}
        canManageLegacy={canManageLegacy}
        onAddStory={handleAddStory}
        onRequestAccess={() => setShowAccessRequestDialog(true)}
        onShare={() => setShowMemberDrawer(true)}
        onEdit={() => navigate(`/legacy/${legacyId}/edit`)}
        onDelete={() => setShowDeleteDialog(true)}
      />

      {isMember && (
        <InvitePromptCard legacy={legacy} currentUserRole={currentUserRole} />
      )}

      {canCapture && authUser && <RecoveryOffer userId={authUser.id} legacyId={legacyId} />}
      <SectionNav
        activeSection={activeSection}
        onSectionChange={setActiveSection}
        showAIChat={canAccessAI}
        showDetails={canViewDetails}
        storyCount={storyCount}
        memberCount={memberCount}
        creatorName={legacy.creator_name}
        creatorUsername={creatorUsername}
        creatorIsCurrentUser={creatorIsCurrentUser}
        onMembersClick={() => setShowMemberDrawer(true)}
      />

      <div className={`max-w-7xl mx-auto px-4 sm:px-6 py-8 grid grid-cols-1 gap-9 ${activeSection !== 'media' ? 'lg:grid-cols-[1fr_320px]' : ''}`}>
        {/* Main content */}
        <main>
          {activeSection === 'stories' && canCapture && (
            <OpenCapturesLine legacyId={legacyId} />
          )}
          {activeSection === 'stories' && (
            <StoriesSection
              stories={stories}
              storiesLoading={storiesLoading}
              storiesError={storiesError}
              onStoryClick={(storyId) => navigate(`/legacy/${legacyId}/story/${storyId}`)}
              onAddStory={handleAddStory}
              canAddStory={isMember}
            />
          )}

          {activeSection === 'links' && (
            <LegacyLinkPanel
              legacyId={legacyId}
              personId={legacy.person_id}
              legacyName={legacy.name}
            />
          )}

          {activeSection === 'media' && (
            <MediaSection
              legacyId={legacyId}
              profileImageId={legacy.profile_image_id}
              backgroundImageId={legacy.background_image_id}
              isAuthenticated={!!user}
              canUploadMedia={isMember}
            />
          )}

          {activeSection === 'details' && canViewDetails && (
            <KnowledgeSection
              legacyId={legacyId}
              canAddStory={isMember}
              onAddStory={handleAddStory}
            />
          )}

          {activeSection === 'ai' && canAccessAI && (
            <AISection
              legacyId={legacyId}
              initialConversationId={conversationParam}
              initialSeedMode={promptSeedMode}
            />
          )}
        </main>

        {/* Sidebar */}
        {activeSection !== 'media' && (
          <LegacySidebar
            legacy={legacy}
            legacyId={legacyId}
            canManageLegacy={canManageLegacy}
            canInviteMembers={canInviteMembers}
            canAnswerQuestions={canAnswerQuestions}
            onMembersClick={() => setShowMemberDrawer(true)}
          />
        )}
      </div>

      <DeleteLegacyDialog
        open={showDeleteDialog}
        onOpenChange={setShowDeleteDialog}
        legacyName={legacy.name}
        isPending={deleteLegacy.isPending}
        onConfirm={handleDeleteLegacy}
      />

      <MemberDrawer
        legacyId={legacyId}
        isOpen={showMemberDrawer}
        onClose={() => setShowMemberDrawer(false)}
        currentUserRole={currentUserRole}
        visibility={legacy.visibility}
        isMember={isMember}
      />

      {legacy && (
        <LegacyAccessRequestDialog
          open={showAccessRequestDialog}
          onOpenChange={setShowAccessRequestDialog}
          legacyId={legacyId}
          legacyName={legacy.name}
        />
      )}
    </div>
  );
}
