import { useState } from 'react';
import { ChevronDown, CircleHelp } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import type { WorldVisiblePerson } from '@/sdk/world';
import type { TellerChoice, TellerConfirmation } from '@/features/story/api/stories';
import TellerPrivacyHelp from './TellerPrivacyHelp';
import {
  CONFIRMATION_LEGEND,
  CONFIRM_CANCEL,
  CONFIRM_SAVE,
  SOMEONE_ELSE_NAME_LABEL,
  SOMEONE_ELSE_NAME_PLACEHOLDER,
  SOMEONE_ELSE_TITLE,
  TOLD_BY_LABEL,
  TOLD_BY_LOADING,
  TOLD_BY_SOMEONE_ELSE,
  TOLD_BY_YOU,
  confirmTitle,
  confirmationChoices,
} from '../tellerCopy';

export interface TellerControlProps {
  legacyId: string;
  people: WorldVisiblePerson[];
  loading: boolean;
  /** Name of the teller now set; null reads "Told by you". */
  currentName: string | null;
  /** The author chose someone (or null for "Told by you"); `name` is what to show. */
  onChoose: (choice: TellerChoice | null, name: string | null) => void;
  /** The server's reason the last teller save was refused, if any. */
  error: string | null;
}

/** A listed person who needs the author's confirmation before being named. */
interface PendingPerson {
  choice: Exclude<TellerChoice, { kind: 'new' } | { kind: 'member' }>;
  name: string;
}

export function needsConfirmation(person: WorldVisiblePerson): boolean {
  return person.kind === 'person' || (person.kind === 'subject' && !person.user_id);
}

export function choiceFor(person: WorldVisiblePerson, legacyId: string): TellerChoice | null {
  if (person.kind === 'subject') return { kind: 'subject', legacy_id: legacyId };
  if (person.kind === 'member') {
    return person.user_id ? { kind: 'member', user_id: person.user_id } : null;
  }
  return person.person_id ? { kind: 'person', person_id: person.person_id } : null;
}

/** The "knows their words are kept here / has died" choice before naming someone without an account. */
export function ConfirmationFieldset({
  name,
  value,
  onChange,
  groupName = 'teller-confirmation',
}: {
  name: string;
  value: TellerConfirmation | null;
  onChange: (value: TellerConfirmation) => void;
  groupName?: string;
}) {
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium">{CONFIRMATION_LEGEND}</legend>
      {confirmationChoices(name).map((choice) => (
        <label key={choice.value} className="flex items-start gap-2 text-sm">
          <input
            type="radio"
            name={groupName}
            value={choice.value}
            checked={value === choice.value}
            onChange={() => onChange(choice.value)}
            className="mt-0.5"
          />
          <span>{choice.label}</span>
        </label>
      ))}
    </fieldset>
  );
}

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  /** Ask for a name (someone new) or show a fixed one. */
  fixedName: string | null;
  onCancel: () => void;
  onSubmit: (name: string, confirmation: TellerConfirmation) => void;
}

export function ConfirmDialog({ open, title, fixedName, onCancel, onSubmit }: ConfirmDialogProps) {
  const [typedName, setTypedName] = useState('');
  const [confirmation, setConfirmation] = useState<TellerConfirmation | null>(null);
  const name = fixedName ?? typedName.trim();
  const canSave = Boolean(name) && confirmation !== null;

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onCancel()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className="sr-only">{CONFIRMATION_LEGEND}</DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (canSave && confirmation) onSubmit(name, confirmation);
          }}
        >
          {fixedName === null && (
            <div className="space-y-1.5">
              <label htmlFor="teller-name" className="text-sm font-medium">
                {SOMEONE_ELSE_NAME_LABEL}
              </label>
              <Input
                id="teller-name"
                value={typedName}
                onChange={(e) => setTypedName(e.target.value)}
                placeholder={SOMEONE_ELSE_NAME_PLACEHOLDER}
                autoComplete="off"
              />
            </div>
          )}
          <ConfirmationFieldset name={name} value={confirmation} onChange={setConfirmation} />
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onCancel}>
              {CONFIRM_CANCEL}
            </Button>
            <Button type="submit" disabled={!canSave}>
              {CONFIRM_SAVE}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/**
 * "Told by" on the edit page: who told the story when it was not the author.
 * Opening the menu changes nothing; only a choice (and, for a person without an
 * account, its confirmation) calls `onChoose`.
 */
export default function TellerControl({
  legacyId,
  people,
  loading,
  currentName,
  onChoose,
  error,
}: TellerControlProps) {
  const [pending, setPending] = useState<PendingPerson | null>(null);
  const [someoneElse, setSomeoneElse] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);

  const label = loading ? TOLD_BY_LOADING : currentName ? `${TOLD_BY_LABEL} ${currentName}` : TOLD_BY_YOU;

  const handlePick = (person: WorldVisiblePerson) => {
    const choice = choiceFor(person, legacyId);
    if (!choice) return;
    if (needsConfirmation(person) && (choice.kind === 'subject' || choice.kind === 'person')) {
      setPending({ choice, name: person.name });
      return;
    }
    onChoose(choice, person.name);
  };

  return (
    <div className="space-y-2" data-testid="teller-control">
      <div className="flex flex-wrap items-center gap-2">
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="min-h-11 gap-2 rounded-full text-xs"
              disabled={loading}
            >
              {label}
              <ChevronDown className="size-3.5" aria-hidden="true" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            <DropdownMenuItem onSelect={() => onChoose(null, null)}>{TOLD_BY_YOU}</DropdownMenuItem>
            {people.map((person) => (
              <DropdownMenuItem
                key={`${person.kind}:${person.user_id ?? person.person_id ?? person.name}`}
                onSelect={() => handlePick(person)}
              >
                {person.name}
              </DropdownMenuItem>
            ))}
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => setSomeoneElse(true)}>
              {TOLD_BY_SOMEONE_ELSE}
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="size-9 text-neutral-500"
          aria-label="About naming someone"
          aria-expanded={helpOpen}
          onClick={() => setHelpOpen((open) => !open)}
        >
          <CircleHelp className="size-4" aria-hidden="true" />
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {helpOpen && <TellerPrivacyHelp className="rounded-md border border-neutral-200 p-3" />}

      {pending && (
        <ConfirmDialog
          open
          title={confirmTitle(pending.name)}
          fixedName={pending.name}
          onCancel={() => setPending(null)}
          onSubmit={(_name, confirmation) => {
            onChoose({ ...pending.choice, confirmation }, pending.name);
            setPending(null);
          }}
        />
      )}
      {someoneElse && (
        <ConfirmDialog
          open
          title={SOMEONE_ELSE_TITLE}
          fixedName={null}
          onCancel={() => setSomeoneElse(false)}
          onSubmit={(name, confirmation) => {
            onChoose({ kind: 'new', name, confirmation }, name);
            setSomeoneElse(false);
          }}
        />
      )}
    </div>
  );
}
