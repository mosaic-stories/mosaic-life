// The words on the "Told by" control. One place so the owner can review the copy
// together (story-told-by task 8.2).
import type { TellerConfirmation } from '@/features/story/api/stories';

export const TOLD_BY_LABEL = 'Told by';
export const TOLD_BY_YOU = 'Told by you';
export const TOLD_BY_SOMEONE_ELSE = 'Someone else…';
export const TOLD_BY_LOADING = 'Loading people…';

export const SOMEONE_ELSE_TITLE = 'Who told this story?';
export const SOMEONE_ELSE_NAME_LABEL = 'Name';
export const SOMEONE_ELSE_NAME_PLACEHOLDER = 'Their name';

export const CONFIRMATION_LEGEND = 'Before you name them';
export const CONFIRM_SAVE = 'Name them';
export const CONFIRM_CANCEL = 'Cancel';

/** Confirmation for naming a person who has no account (design D4). */
export function confirmationChoices(name: string): { value: TellerConfirmation; label: string }[] {
  const who = name.trim() || 'They';
  return [
    { value: 'knows', label: `${who} knows their words are being kept here` },
    { value: 'deceased', label: `${who} has died` },
  ];
}

export function confirmTitle(name: string): string {
  return `Name ${name} as the teller?`;
}
