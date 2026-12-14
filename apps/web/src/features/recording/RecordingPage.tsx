import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Mic, Upload } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useAuth } from '@/contexts/AuthContext';
import { useCreateCapture } from '@/features/capture/hooks/useCaptures';
import { worldClient } from '@/features/knowledge/worldClient';
import { usePeople } from '@/features/story/hooks/usePeople';
import { choiceFor } from '@/features/story/components/TellerControl';
import { getMedia, getRecordingConsent, WorldApiError, type components } from '@/sdk/world';
import { uploadRecording } from './upload';
import { recordingKey, useRecorder, type Question } from './useRecorder';

function Preview({ file }: { file: File }) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    const address = URL.createObjectURL(file);
    setUrl(address);
    return () => URL.revokeObjectURL(address);
  }, [file]);
  return <audio className="w-full" controls src={url || undefined} aria-label="Listen back" />;
}

function QuestionPhoto({ legacyId, mediaId }: { legacyId: string; mediaId: string }) {
  const photo = useQuery({
    queryKey: ['recording-photo', legacyId, mediaId],
    queryFn: () => getMedia(worldClient, legacyId, mediaId),
    retry: false,
  });
  const [broken, setBroken] = useState(false);
  if (photo.isPending) return null;
  if (photo.isError || broken) {
    return (
      <p className="text-sm text-muted-foreground">
        We couldn’t show the photo, but you can still tell its story.
      </p>
    );
  }
  return (
    <img
      src={photo.data.content_path}
      alt={photo.data.caption || 'Photo'}
      className="mx-auto max-h-80 w-auto max-w-full rounded-md border bg-neutral-50 object-contain"
      onError={() => setBroken(true)}
    />
  );
}

export default function RecordingPage({ legacyId }: { legacyId: string }) {
  const { user } = useAuth();
  if (!user) return null;
  return (
    <RecordingForm key={recordingKey(user.id, legacyId)} legacyId={legacyId} userId={user.id} />
  );
}

function RecordingForm({ legacyId, userId }: { legacyId: string; userId: string }) {
  const location = useLocation();
  const navigate = useNavigate();
  const uploadOnly = location.search.includes('upload');
  const options = useQuery({
    queryKey: ['recording-consent', legacyId],
    queryFn: () => getRecordingConsent(worldClient, legacyId),
  });
  const config = options.data;
  const recorder = useRecorder(recordingKey(userId, legacyId), config?.max_audio_seconds ?? 7200);
  const [basis, setBasis] = useState<components['schemas']['Consent']['basis']>();
  const [picked, setPicked] = useState<File>();
  const [progress, setProgress] = useState<number>();
  const [notice, setNotice] = useState('');
  const [person, setPerson] = useState('');
  const [name, setName] = useState('');
  const [media, setMedia] = useState<string>();
  const controller = useRef<AbortController | null>(null);
  const create = useCreateCapture(legacyId);
  const people = usePeople(legacyId);
  const file = recorder.file ?? picked;
  const question: Question | undefined = recorder.saved
    ? recorder.saved.question
    : location.state?.question;
  // A recovered recording brings its photo back with its question: router state
  // is gone after a crash or a closed tab.
  const photoId: string | undefined = recorder.saved
    ? recorder.saved.photoId
    : location.state?.photo?.media_id;
  const busy = progress !== undefined;
  const recovering = recorder.saved && !file;
  const recording = recorder.status === 'recording' || recorder.status === 'paused';
  const limits = config
    ? `Recordings can be up to ${config.max_audio_seconds / 60} minutes and ${config.max_audio_upload_bytes / 1024 ** 2} MB.`
    : '';
  const visible = people.data?.find((p) => (p.person_id ?? p.user_id) === person);

  function choose(input?: File) {
    if (!config || !input) return;
    if (
      !config.allowed_audio_types.includes(input.type.split(';')[0].toLowerCase()) ||
      !input.size ||
      input.size > config.max_audio_upload_bytes
    ) {
      setNotice(`Please choose a WebM, Ogg, M4A, MP4, AAC, MP3, WAV or FLAC audio file. ${limits}`);
      return;
    }
    setNotice('');
    setPicked(input);
  }

  async function keep() {
    if (!file || !config || !basis || controller.current) return;
    const abort = new AbortController();
    controller.current = abort;
    setProgress(0);
    setNotice('');
    try {
      const id =
        media ??
        (
          await uploadRecording({
            client: worldClient,
            legacyId,
            userId,
            file,
            consent: { version: config.version, basis },
            progress: setProgress,
            signal: abort.signal,
          })
        ).id;
      setMedia(id);
      const body = {
        kind: 'recording' as const,
        media_id: id,
        ...(question && { question_id: question.id }),
        teller:
          person === 'new'
            ? { kind: 'new' as const, name: name.trim() }
            : visible
              ? choiceFor(visible, legacyId)
              : null,
      };
      const capture = await (photoId
        ? create.mutateAsync({ ...body, illustrations: [photoId] }).catch((error: unknown) => {
            // The photo may have been removed since the recording began. The
            // recording is the story's source, so keep it without the photo
            // rather than leave it stuck.
            if (error instanceof WorldApiError && error.status === 422) {
              return create.mutateAsync(body);
            }
            throw error;
          })
        : create.mutateAsync(body));
      await recorder.discard().catch(() => undefined);
      navigate(`/legacy/${legacyId}/capture/${capture.id}`, { replace: true });
    } catch {
      setNotice(
        abort.signal.aborted
          ? 'Upload cancelled.'
          : 'We couldn’t keep your recording just now. Please try again.',
      );
    } finally {
      controller.current = null;
      setProgress(undefined);
    }
  }

  return (
    <main className="mx-auto max-w-xl space-y-6 px-5 py-8">
      <Link className="text-sm underline" to={`/legacy/${legacyId}`}>
        Back to the legacy
      </Link>
      <h1 className="font-serif text-3xl font-semibold">
        {uploadOnly ? 'Upload a recording' : 'Record a story'}
      </h1>
      {photoId && <QuestionPhoto legacyId={legacyId} mediaId={photoId} />}
      {question && (
        <blockquote className="border-l-2 border-theme-primary pl-4 font-serif text-xl">
          {question.text}
        </blockquote>
      )}
      {options.isError ? (
        <Button onClick={() => void options.refetch()}>Try again</Button>
      ) : !config ? (
        <p role="status">Getting ready…</p>
      ) : (
        <div className="space-y-5 rounded-xl border bg-white p-5 shadow-sm">
          {recovering && (
            <div className="space-y-3">
              <p>There’s a recording saved on this device.</p>
              <Button onClick={() => void recorder.recover()}>Listen back</Button>
              <Button variant="ghost" onClick={() => void recorder.discard()}>
                Discard
              </Button>
            </div>
          )}
          {!recovering && !recording && (
            <fieldset
              className="space-y-3"
              disabled={busy || Boolean(media) || recorder.status !== 'idle'}
            >
              <legend className="font-medium">Before we keep this recording</legend>
              <p className="text-sm text-muted-foreground">
                Your recording stays with your private draft. Where available, it’s sent for
                transcription. Sharing the story can share the audio and transcript too.
              </p>
              {(['knows', 'deceased'] as const).map((value) => (
                <label className="flex items-start gap-3 text-sm" key={value}>
                  <input
                    className="mt-1"
                    type="radio"
                    name="consent"
                    checked={basis === value}
                    onChange={() => setBasis(value)}
                  />
                  {config[value]}
                </label>
              ))}
            </fieldset>
          )}
          {!recovering && !file && !recording && recorder.status === 'idle' && (
            <>
              <p className="text-sm">{limits}</p>
              <div className="flex flex-wrap gap-3">
                {!uploadOnly && (
                  <Button
                    disabled={!basis}
                    onClick={() =>
                      basis &&
                      void recorder.start({
                        consent: { version: config.version, basis },
                        question,
                        photoId,
                      })
                    }
                  >
                    <Mic />
                    Start recording
                  </Button>
                )}
                <label className="relative inline-flex min-h-11 items-center gap-2 rounded-md border px-4 text-sm focus-within:ring-2">
                  <Upload size={16} />
                  Upload a recording
                  <input
                    className="absolute inset-0 w-full cursor-pointer opacity-0"
                    type="file"
                    disabled={!basis}
                    aria-label="Upload a recording"
                    accept={config.allowed_audio_types.join(',')}
                    onChange={(e) => choose(e.target.files?.[0])}
                  />
                </label>
              </div>
            </>
          )}
          {recorder.status === 'asking' && (
            <p role="status">Allow microphone access to start recording.</p>
          )}
          {recorder.status === 'saving' && <p role="status">Getting your recording ready…</p>}
          {recording && (
            <div className="space-y-4">
              <p>Please keep this page open while recording.</p>
              <p className="text-center text-4xl tabular-nums">
                {Math.floor(recorder.elapsed / 60)}:{String(recorder.elapsed % 60).padStart(2, '0')}
              </p>
              <meter
                className="w-full"
                aria-label="Microphone level"
                max={128}
                value={recorder.level}
              />
              <div className="flex justify-center gap-3">
                {recorder.status === 'paused' ? (
                  <Button onClick={recorder.resume}>Resume</Button>
                ) : (
                  <Button onClick={recorder.pause}>Pause</Button>
                )}
                <Button variant="outline" onClick={recorder.stop}>
                  Stop
                </Button>
              </div>
            </div>
          )}
          {file && (
            <>
              <Preview file={file} />
              <label className="block text-sm">
                Who told this story?
                <select
                  disabled={busy}
                  className="mt-1 w-full rounded-md border p-3"
                  value={person}
                  onChange={(e) => setPerson(e.target.value)}
                >
                  <option value="">Me</option>
                  {people.data?.map((p) => (
                    <option key={p.person_id ?? p.user_id} value={p.person_id ?? p.user_id ?? ''}>
                      {p.name}
                    </option>
                  ))}
                  <option value="new">Someone else</option>
                </select>
              </label>
              {person === 'new' && (
                <input
                  className="w-full rounded-md border p-3"
                  aria-label="Teller’s name"
                  placeholder="Their name"
                  maxLength={200}
                  value={name}
                  disabled={busy}
                  onChange={(e) => setName(e.target.value)}
                />
              )}
              {busy ? (
                <div role="status">
                  <p>Uploading your recording · {Math.round(progress * 100)}%</p>
                  <progress className="w-full" max={1} value={progress} />
                  {!create.isPending && (
                    <Button variant="ghost" onClick={() => controller.current?.abort()}>
                      Cancel
                    </Button>
                  )}
                </div>
              ) : (
                <div className="flex gap-3">
                  <Button
                    disabled={!basis || (person === 'new' && !name.trim())}
                    onClick={() => void keep()}
                  >
                    Keep
                  </Button>
                  {!media && (
                    <Button
                      variant="outline"
                      onClick={() => {
                        setPicked(undefined);
                        void recorder.discard();
                      }}
                    >
                      Discard
                    </Button>
                  )}
                </div>
              )}
            </>
          )}
          {recorder.note && <p role="status">{recorder.note}</p>}
          {notice && <p role="alert">{notice}</p>}
        </div>
      )}
    </main>
  );
}
