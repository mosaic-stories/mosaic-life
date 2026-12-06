/**
 * User-facing wording for the teller features that sit outside the edit page:
 * a named member removing their own name, and the legacy's "Told by" filter.
 * Kept in one place so the owner can review the copy together (task 8.2).
 */

export const REMOVE_MY_NAME_COPY = {
  action: 'Remove my name',
  dialogTitle: 'Remove my name',
  dialogBody:
    'Remove your name from this story? The story stays; it will just no longer say you told it.',
  cancel: 'Cancel',
  confirm: 'Remove my name',
  pending: 'Removing...',
  error: 'Could not remove your name. Please try again.',
} as const;

export const TELLER_FILTER_COPY = {
  label: 'Told by:',
  everyone: 'Everyone',
} as const;
