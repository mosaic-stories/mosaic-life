// A stand-in for XMLHttpRequest so a test can hold a transfer open, report
// progress, refuse it or drop the connection. jsdom's own XHR sends no upload
// progress, and a test cannot pause it.
type Handler = ((this: unknown, event: unknown) => void) | null;

export class FakeXhr {
  static instances: FakeXhr[] = [];
  /** Decides what happens when a transfer starts. Default: succeed at once. */
  static onSend: (xhr: FakeXhr) => void = (xhr) => xhr.succeed();

  method = '';
  url = '';
  headers: Record<string, string> = {};
  withCredentials = true;
  body: unknown = null;
  status = 0;
  statusText = '';
  aborted = false;
  settled = false;
  upload: { onprogress: ((event: { loaded: number; total: number; lengthComputable: boolean }) => void) | null } =
    { onprogress: null };
  onload: Handler = null;
  onerror: Handler = null;
  ontimeout: Handler = null;
  onabort: Handler = null;
  onloadend: Handler = null;

  static install(): void {
    FakeXhr.instances = [];
    FakeXhr.onSend = (xhr) => xhr.succeed();
    vi.stubGlobal('XMLHttpRequest', FakeXhr);
  }

  static uninstall(): void {
    vi.unstubAllGlobals();
    FakeXhr.instances = [];
  }

  /** Transfers that have started and not yet finished. */
  static get inFlight(): FakeXhr[] {
    return FakeXhr.instances.filter((x) => !x.settled);
  }

  open(method: string, url: string): void {
    this.method = method;
    this.url = url;
  }

  setRequestHeader(name: string, value: string): void {
    this.headers[name] = value;
  }

  send(body: unknown): void {
    this.body = body;
    FakeXhr.instances.push(this);
    FakeXhr.onSend(this);
  }

  abort(): void {
    if (this.settled) return;
    this.aborted = true;
    this.settled = true;
    this.onabort?.call(this, {});
    this.onloadend?.call(this, {});
  }

  progress(loaded: number, total: number): void {
    this.upload.onprogress?.({ loaded, total, lengthComputable: true });
  }

  /** The storage answered with this status. */
  respond(status: number, statusText = ''): void {
    if (this.settled) return;
    this.settled = true;
    this.status = status;
    this.statusText = statusText;
    this.onload?.call(this, {});
    this.onloadend?.call(this, {});
  }

  succeed(): void {
    this.respond(200, 'OK');
  }

  /** The connection dropped. */
  fail(): void {
    if (this.settled) return;
    this.settled = true;
    this.onerror?.call(this, {});
    this.onloadend?.call(this, {});
  }
}
