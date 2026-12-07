import UserLink from '@/components/UserLink';
import type { StoryTeller } from '@/features/story/api/stories';

export interface StoryBylineProps {
  /** Who told the story; null or absent when the author did. */
  teller?: StoryTeller | null;
  authorName: string;
  authorUsername?: string | null;
  /** Used to drop the teller when it is the author's own person. */
  authorId?: string | null;
  authorAvatarUrl?: string | null;
  /** Show the author's avatar (author link only). */
  showAvatar?: boolean;
  /** Text placed before the author when there is no teller, e.g. "by". */
  authorOnlyPrefix?: string;
  className?: string;
  linkClassName?: string;
}

/** True when the teller is the story's author, so the byline should not name them twice. */
function isAuthorsOwnPerson(
  teller: StoryTeller,
  authorId?: string | null,
  authorUsername?: string | null,
): boolean {
  if (authorId && teller.user_id && teller.user_id === authorId) return true;
  return Boolean(authorUsername && teller.username && teller.username === authorUsername);
}

/**
 * The one place a story's byline is written: "Told by {teller} · added by
 * {author}", or the author alone when nobody else told it. Members link to
 * their profile; so does any other teller linked to an account (a subject, say).
 * A teller without a username is plain text.
 */
export default function StoryByline({
  teller,
  authorName,
  authorUsername,
  authorId,
  authorAvatarUrl,
  showAvatar = false,
  authorOnlyPrefix,
  className = '',
  linkClassName = '',
}: StoryBylineProps) {
  const author = authorUsername ? (
    <UserLink
      username={authorUsername}
      displayName={authorName}
      avatarUrl={authorAvatarUrl}
      showAvatar={showAvatar}
      className={linkClassName}
    />
  ) : (
    <span>{authorName}</span>
  );

  const showTeller = Boolean(teller) && !isAuthorsOwnPerson(teller!, authorId, authorUsername);

  if (!teller || !showTeller) {
    return (
      <span className={className} data-testid="story-byline">
        {authorOnlyPrefix ? `${authorOnlyPrefix} ` : null}
        {author}
      </span>
    );
  }

  const tellerNode =
    teller.username ? (
      <UserLink username={teller.username} displayName={teller.name} className={linkClassName} />
    ) : (
      <span>{teller.name}</span>
    );

  return (
    <span className={className} data-testid="story-byline">
      Told by {tellerNode} <span aria-hidden="true">&middot;</span> added by {author}
    </span>
  );
}
