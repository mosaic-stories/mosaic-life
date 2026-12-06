import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { useRemoveMyTellerName } from '@/features/story/hooks/useStories';
import { REMOVE_MY_NAME_COPY } from './tellerNameCopy';

export interface RemoveMyNameControlProps {
  storyId: string;
}

/**
 * A quiet action for the member a story names as its teller (and who is not
 * its author): confirm in a small dialog, then clear their own name.
 */
export default function RemoveMyNameControl({ storyId }: RemoveMyNameControlProps) {
  const [open, setOpen] = useState(false);
  const [failed, setFailed] = useState(false);
  const removeName = useRemoveMyTellerName();

  const handleConfirm = () => {
    setFailed(false);
    removeName.mutate(
      { storyId },
      {
        onSuccess: () => setOpen(false),
        onError: () => setFailed(true),
      },
    );
  };

  return (
    <>
      <button
        type="button"
        onClick={() => {
          setFailed(false);
          setOpen(true);
        }}
        className="text-xs text-neutral-400 underline-offset-2 hover:text-neutral-600 hover:underline"
      >
        {REMOVE_MY_NAME_COPY.action}
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{REMOVE_MY_NAME_COPY.dialogTitle}</DialogTitle>
            <DialogDescription>{REMOVE_MY_NAME_COPY.dialogBody}</DialogDescription>
          </DialogHeader>
          {failed && (
            <p role="alert" className="text-sm text-red-700">
              {REMOVE_MY_NAME_COPY.error}
            </p>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)} disabled={removeName.isPending}>
              {REMOVE_MY_NAME_COPY.cancel}
            </Button>
            <Button onClick={handleConfirm} disabled={removeName.isPending}>
              {removeName.isPending ? (
                <>
                  <Loader2 className="size-4 mr-2 animate-spin" />
                  {REMOVE_MY_NAME_COPY.pending}
                </>
              ) : (
                REMOVE_MY_NAME_COPY.confirm
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
