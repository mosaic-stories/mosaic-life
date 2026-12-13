// "Who wrote this?" on the capture page. The pages of a letter were written by
// the legacy's subject, by the member adding them, or by someone else, and the
// draft should say so. It reuses story-told-by's person list, confirmation
// wording and confirmation dialog; nothing is sent from here, the page reads
// the result and puts it on `createCapture` when "Read these pages" is pressed.
import { useEffect, useMemo, useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import type { WorldVisiblePerson } from '@/sdk/world';
import type { TellerChoice, TellerConfirmation } from '@/features/story/api/stories';
import { usePeople } from '@/features/story/hooks/usePeople';
import {
  ConfirmDialog,
  ConfirmationFieldset,
  choiceFor,
  needsConfirmation,
} from '@/features/story/components/TellerControl';
import { confirmTitle } from '@/features/story/tellerCopy';
import {
  WRITER_ME,
  WRITER_LEGEND,
  WRITER_LOADING,
  WRITER_NEW_PERSON,
  WRITER_NEW_PERSON_TITLE,
  WRITER_PICK_SOMEONE,
  WRITER_SOMEONE_ELSE,
} from '../writerCopy';

/** What the control has decided. `ready` is false while a needed choice or confirmation is missing. */
export interface WriterValue {
  ready: boolean;
  /** The `teller` for `createCapture`; `null` means the member wrote it. */
  teller: TellerChoice | null;
}

export interface WriterChoiceProps {
  legacyId: string;
  disabled?: boolean;
  onChange: (value: WriterValue) => void;
}

type Mode = 'subject' | 'me' | 'other';

interface Other {
  choice: TellerChoice;
  name: string;
}

export default function WriterChoice({ legacyId, disabled = false, onChange }: WriterChoiceProps) {
  const peopleQuery = usePeople(legacyId);
  const people = useMemo(() => peopleQuery.data ?? [], [peopleQuery.data]);
  const loading = peopleQuery.isLoading;
  const subject = people.find((p) => p.kind === 'subject') ?? null;

  const [picked, setPicked] = useState<Mode | null>(null);
  const [subjectConfirmation, setSubjectConfirmation] = useState<TellerConfirmation | null>(null);
  const [other, setOther] = useState<Other | null>(null);
  const [pending, setPending] = useState<{ person: WorldVisiblePerson; choice: TellerChoice } | null>(
    null,
  );
  const [adding, setAdding] = useState(false);

  // Untouched, the subject is the default; with no subject (or none yet) it is "Me".
  let mode: Mode = picked ?? 'subject';
  if (mode === 'subject' && !subject) mode = 'me';

  const subjectNeedsConfirmation = subject !== null && needsConfirmation(subject);

  const value = useMemo<WriterValue>(() => {
    if (loading) return { ready: false, teller: null };
    if (mode === 'me') return { ready: true, teller: null };
    if (mode === 'other') return { ready: other !== null, teller: other?.choice ?? null };
    // The subject. One without an account must be confirmed before they are named.
    const base: TellerChoice = { kind: 'subject', legacy_id: legacyId };
    if (!subjectNeedsConfirmation) return { ready: true, teller: base };
    if (subjectConfirmation === null) return { ready: false, teller: null };
    return { ready: true, teller: { ...base, confirmation: subjectConfirmation } };
  }, [loading, mode, other, legacyId, subjectNeedsConfirmation, subjectConfirmation]);

  useEffect(() => {
    onChange(value);
  }, [value, onChange]);

  const choosePerson = (person: WorldVisiblePerson) => {
    const choice = choiceFor(person, legacyId);
    if (!choice) return;
    if (needsConfirmation(person)) {
      setPending({ person, choice });
      return;
    }
    setOther({ choice, name: person.name });
  };

  const others = people.filter((p) => p.kind !== 'subject');
  const radio = 'mt-0.5';
  const row = 'flex items-start gap-2 text-sm';

  return (
    <fieldset className="mt-6 space-y-3" disabled={disabled} data-testid="writer-choice">
      <legend className="text-sm font-medium text-neutral-900">{WRITER_LEGEND}</legend>
      {loading && <p className="text-sm text-neutral-500">{WRITER_LOADING}</p>}

      {!loading && subject && (
        <div className="space-y-3">
          <label className={row}>
            <input
              type="radio"
              name="capture-writer"
              className={radio}
              checked={mode === 'subject'}
              onChange={() => setPicked('subject')}
            />
            <span>{subject.name}</span>
          </label>
          {mode === 'subject' && subjectNeedsConfirmation && (
            <div className="ml-6">
              <ConfirmationFieldset
                name={subject.name}
                value={subjectConfirmation}
                onChange={setSubjectConfirmation}
                groupName="capture-writer-confirmation"
              />
            </div>
          )}
        </div>
      )}

      {!loading && (
        <>
          <label className={row}>
            <input
              type="radio"
              name="capture-writer"
              className={radio}
              checked={mode === 'me'}
              onChange={() => setPicked('me')}
            />
            <span>{WRITER_ME}</span>
          </label>
          <div className="space-y-2">
            <label className={row}>
              <input
                type="radio"
                name="capture-writer"
                className={radio}
                checked={mode === 'other'}
                onChange={() => setPicked('other')}
              />
              <span>{WRITER_SOMEONE_ELSE}</span>
            </label>
            {mode === 'other' && (
              <div className="ml-6">
                <DropdownMenu modal={false}>
                  <DropdownMenuTrigger asChild>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="min-h-11 gap-2 rounded-full text-xs"
                      disabled={disabled}
                    >
                      {other ? other.name : WRITER_PICK_SOMEONE}
                      <ChevronDown className="size-3.5" aria-hidden="true" />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start">
                    {others.map((person) => (
                      <DropdownMenuItem
                        key={`${person.kind}:${person.user_id ?? person.person_id ?? person.name}`}
                        onSelect={() => choosePerson(person)}
                      >
                        {person.name}
                      </DropdownMenuItem>
                    ))}
                    {others.length > 0 && <DropdownMenuSeparator />}
                    <DropdownMenuItem onSelect={() => setAdding(true)}>
                      {WRITER_NEW_PERSON}
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
            )}
          </div>
        </>
      )}

      {pending && (
        <ConfirmDialog
          open
          title={confirmTitle(pending.person.name)}
          fixedName={pending.person.name}
          onCancel={() => setPending(null)}
          onSubmit={(_name, confirmation) => {
            if (pending.choice.kind === 'subject' || pending.choice.kind === 'person') {
              setOther({ choice: { ...pending.choice, confirmation }, name: pending.person.name });
            }
            setPending(null);
          }}
        />
      )}
      {adding && (
        <ConfirmDialog
          open
          title={WRITER_NEW_PERSON_TITLE}
          fixedName={null}
          onCancel={() => setAdding(false)}
          onSubmit={(name, confirmation) => {
            setOther({ choice: { kind: 'new', name, confirmation }, name });
            setAdding(false);
          }}
        />
      )}
    </fieldset>
  );
}
