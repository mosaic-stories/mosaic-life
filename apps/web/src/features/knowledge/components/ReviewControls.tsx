import { Button } from '@/components/ui/button';
import type { KnowledgeNode, ReviewAction } from '@/features/knowledge/api/knowledge';
import { identityClaim } from './describe';

export interface ReviewControlsProps {
  node: KnowledgeNode;
  /** Called with the action to apply to the detail. */
  onReview: (node: KnowledgeNode, action: ReviewAction) => void;
}

/**
 * "Looks right" / "Not right" for a detail in the main list. A button that
 * reflects the member's current mark is pressed; pressing it again takes the
 * mark back. Labels name the detail so each control is unambiguous when read
 * on its own.
 */
export function ReviewControls({ node, onReview }: ReviewControlsProps) {
  const mark = identityClaim(node)?.my_mark ?? null;
  return (
    <div className="flex flex-wrap gap-2" role="group" aria-label={`Review ${node.name}`}>
      <Button
        type="button"
        variant="outline"
        size="sm"
        aria-label={`Looks right: ${node.name}`}
        aria-pressed={mark === 'confirm'}
        onClick={() => onReview(node, mark === 'confirm' ? 'withdraw' : 'confirm')}
      >
        Looks right
      </Button>
      <Button
        type="button"
        variant="outline"
        size="sm"
        aria-label={`Not right: ${node.name}`}
        aria-pressed={mark === 'dispute'}
        onClick={() => onReview(node, mark === 'dispute' ? 'withdraw' : 'dispute')}
      >
        Not right
      </Button>
    </div>
  );
}

/** The single control for a detail in the "Marked as not right" group. */
export function WithdrawControl({ node, onReview }: ReviewControlsProps) {
  // Only a mark the member made themselves can be taken back by them.
  if (identityClaim(node)?.my_mark !== 'dispute') return null;
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      aria-label={`Withdraw mark: ${node.name}`}
      onClick={() => onReview(node, 'withdraw')}
    >
      Withdraw mark
    </Button>
  );
}
